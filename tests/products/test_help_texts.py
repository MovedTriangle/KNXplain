"""The info texts of a product near a parameter (plan Lücken, Task 5c): the separators with UIHint Information or Error in the same
parameter block (or channel) as the parameter. Most product databases carry none; then the answer is empty, not invented."""
from cross_cutting import test_parameter_memory
from cross_cutting.test_configuration import A, ENABLE, LIMIT, XML

from knxplain.products.help_texts import info_texts

NOTE = '<ParameterSeparator Id="S1" Text="Hinweis: Die Verzögerung gilt nur im Automatikbetrieb." UIHint="Information"/>'
LINE = '<ParameterSeparator Id="S2" Text="" UIHint="HorizontalRuler"/>'


def app_with(dynamic: str, tmp_path, monkeypatch):
    monkeypatch.setattr(test_parameter_memory, "XML", XML.replace('<Channel Text="Kanal A">', '<Channel Text="Kanal A">' + dynamic))
    _, app, _ = test_parameter_memory.fixture(tmp_path)
    return app


def test_an_info_text_of_the_channel_helps_its_parameters(tmp_path, monkeypatch):
    app = app_with(NOTE + LINE, tmp_path, monkeypatch)
    assert info_texts(app, ENABLE) == ["Hinweis: Die Verzögerung gilt nur im Automatikbetrieb."]
    assert info_texts(app, LIMIT) == ["Hinweis: Die Verzögerung gilt nur im Automatikbetrieb."]  # also inside a choose of the channel


def test_a_parameter_block_keeps_its_texts_to_itself(tmp_path, monkeypatch):
    block = f'<ParameterBlock Id="B1" Text="Zeiten">{NOTE}</ParameterBlock>'
    app = app_with(block, tmp_path, monkeypatch)
    assert info_texts(app, ENABLE) == []  # the note lies in another block than the parameter


def test_the_german_text_of_a_parameter_comes_from_the_translations(tmp_path, monkeypatch):
    from knxplain.products.help_texts import localized_text
    languages = (f'<Languages><Language Identifier="de-DE"><TranslationUnit RefId="{A}">'
                 f'<TranslationElement RefId="P2"><Translation AttributeName="Text" Text="Verzögerungszeit"/></TranslationElement>'
                 f'</TranslationUnit></Language></Languages>')
    monkeypatch.setattr(test_parameter_memory, "XML", XML.replace("</ApplicationProgram>", "</ApplicationProgram>" + languages))
    _, app, _ = test_parameter_memory.fixture(tmp_path)
    assert localized_text(app, LIMIT, "de-DE") == "Verzögerungszeit"  # the ParameterRef LIMIT points to the Parameter P2
    assert localized_text(app, ENABLE, "de-DE") is None
    assert localized_text(app, LIMIT, "fr-FR") is None


def test_without_info_texts_the_answer_is_empty(tmp_path, monkeypatch):
    app = app_with(LINE, tmp_path, monkeypatch)
    assert info_texts(app, ENABLE) == [] and info_texts(app, "unknown") == []
