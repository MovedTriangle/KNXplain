"""The messages of the product files, manuals and parameter checks follow the language of KNXplain. A text of the product file
(a parameter name, an option) never changes: only the sentence around it does."""
from xml.etree import ElementTree

import pytest

from knxplain.i18n import set_language
from knxplain.products.application import Application
from knxplain.products.database import ProductDatabaseError, add_product_file, product_file_path
from knxplain.products.manual_store import ManualStore
from knxplain.products.manuals import ManualError, index_manual
from knxplain.products.parameters import describe_parameters, validate_parameters
from products.test_product_upload import knxprod


A = "M-0001_A-0001-10-AAAA"
ENABLE, LIMIT = A + "_P-1_R-1", A + "_P-2_R-2"
XML = f'''<KNX><ApplicationProgram Id="{A}" Name="Test" ApplicationNumber="1" ApplicationVersion="16" MaskVersion="MV-0705">
<Static><ParameterTypes>
 <ParameterType Id="BOOL"><TypeRestriction Base="Value" SizeInBit="1"><Enumeration Value="0" Text="Aus"/><Enumeration Value="1" Text="Ein"/></TypeRestriction></ParameterType>
 <ParameterType Id="NUMBER"><TypeNumber Type="signedInt" SizeInBit="8" minInclusive="-2" maxInclusive="10"/></ParameterType>
</ParameterTypes><Parameters>
 <Parameter Id="P1" Name="Mode" Text="Betriebsart" ParameterType="BOOL" Value="0"/>
 <Parameter Id="P2" Name="Delay" Text="Verzögerung" ParameterType="NUMBER" Value="5"/>
</Parameters><ParameterRefs><ParameterRef Id="{ENABLE}" RefId="P1"/><ParameterRef Id="{LIMIT}" RefId="P2"/></ParameterRefs></Static>
<Dynamic><Channel Text="Kanal A"><ParameterRefRef RefId="{ENABLE}"/>
 <choose ParamRefId="{ENABLE}"><when test="1"><ParameterRefRef RefId="{LIMIT}"/></when></choose>
</Channel></Dynamic></ApplicationProgram></KNX>'''


def refused(tmp_path, language: str) -> str:
    set_language(language)
    with pytest.raises(ProductDatabaseError) as error:
        add_product_file(tmp_path / "product-data", "../a.knxprod", knxprod("0001-01-ABCD"))
    return str(error.value)


def test_a_refused_product_file_speaks_the_language(tmp_path):
    assert refused(tmp_path, "en") == "Invalid file name."
    assert refused(tmp_path, "de") == "Ungültiger Dateiname."


@pytest.mark.parametrize("language,applications,message", [
    ("en", ["0001-01-ABCD"], "a.knxprod added (1 application)."),
    ("en", ["0001-01-ABCD", "0002-01-ABCD"], "a.knxprod added (2 applications)."),
    ("de", ["0001-01-ABCD"], "a.knxprod hinzugefügt (1 Applikation)."),
    ("de", ["0001-01-ABCD", "0002-01-ABCD"], "a.knxprod hinzugefügt (2 Applikationen).")])
def test_the_count_of_applications_follows_the_language_and_the_number(tmp_path, language, applications, message):
    set_language(language)
    assert add_product_file(tmp_path / "product-data", "a.knxprod", knxprod(*applications))["message"] == message


@pytest.mark.parametrize("language,product,manual", [
    ("en", "This product database does not exist.", "This manual does not exist."),
    ("de", "Diese Produktdatenbank gibt es nicht.", "Dieses Handbuch gibt es nicht.")])
def test_a_missing_product_file_and_manual_speak_the_language(tmp_path, language, product, manual):
    set_language(language)
    with pytest.raises(ProductDatabaseError) as missing_product:
        product_file_path(tmp_path, "a.knxprod")
    with pytest.raises(ManualError) as missing_manual:
        ManualStore(tmp_path).get("0" * 64)
    assert (str(missing_product.value), str(missing_manual.value)) == (product, manual)


@pytest.mark.parametrize("language,text", [("en", "The file is not a readable PDF."),
                                           ("de", "Die Datei ist kein lesbares PDF.")])
def test_an_unreadable_manual_speaks_the_language(language, text):
    set_language(language)
    with pytest.raises(ManualError, match=text):
        index_manual(b"no pdf", "a.pdf")


def checked(values: dict) -> str:
    with pytest.raises(ValueError) as error:
        validate_parameters(Application(ElementTree.fromstring(XML)), values)
    return str(error.value)


def test_a_refused_choice_names_the_parameter_text_of_the_product_file_unchanged():
    set_language("en")
    assert checked({ENABLE: "2"}) == "Betriebsart: invalid choice."
    assert checked({ENABLE: "1", LIMIT: "11"}) == "Verzögerung: a whole number from -2 to 10 is expected."
    assert checked({LIMIT: "5"}) == "Verzögerung: this parameter cannot be edited in the chosen configuration."
    set_language("de")
    assert checked({ENABLE: "2"}) == "Betriebsart: ungültige Auswahl."
    assert checked({ENABLE: "1", LIMIT: "11"}) == "Verzögerung: erwartet wird eine ganze Zahl von -2 bis 10."


def test_the_group_of_a_parameter_without_a_channel_follows_the_language_and_keeps_its_id():
    labels = {}
    for language in ("en", "de"):
        set_language(language)
        row = {r["id"]: r for r in describe_parameters(Application(ElementTree.fromstring(XML)))}[LIMIT]
        labels[language] = (row["group_ids"], row["group_labels"])
    assert labels == {"en": (["general"], ["General"]), "de": (["general"], ["Allgemein"])}
