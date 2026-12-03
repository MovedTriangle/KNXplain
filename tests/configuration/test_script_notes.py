"""German notes for product logic knxplain does not run: other formula languages, scripts, button handlers."""
from xml.etree import ElementTree as E

from knxplain.configuration.calculation_rules import script_notes
from knxplain.products.application import Application

PROGRAM = '''<ApplicationProgram Id="M-0001_A-0005-10-EEEE" MaskVersion="MV-07B0"><Static>{static}</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="PB" Name="pb">{dynamic}</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram>'''


def notes(static='', dynamic=''):
    return script_notes(Application(E.fromstring(PROGRAM.format(static=static, dynamic=dynamic))))


def test_javascript_formulas_an_empty_script_and_plain_buttons_need_no_note():
    calc = '<ParameterCalculations><ParameterCalculation Id="PC" Language="JavaScript"/></ParameterCalculations>'
    assert notes(calc + '<Script/>', '<Button Id="B" Text="b"/>') == []


def test_other_formula_languages_scripts_and_button_handlers_are_named():
    calc = ('<ParameterCalculations><ParameterCalculation Id="PC1" Language="VBScript"/>'
            '<ParameterCalculation Id="PC2" Language="VBScript"/></ParameterCalculations>')
    found = notes(calc + '<Script>function f() {}</Script>', '<Button Id="B" Text="b" EventHandler="f"/>')
    assert found == [
        'Das Produkt enthält 2 Parameterformeln in einer anderen Sprache als JavaScript (VBScript). '
        'knxplain rechnet sie nicht. Ihre Werte bleiben unbekannt.',
        'Das Produkt enthält ein Skript. knxplain führt es nicht aus. Werte, die es setzt, bleiben unbekannt.',
        'Das Produkt enthält 1 Schaltfläche mit Skriptaufruf. knxplain führt sie nicht aus.']


def test_the_notes_come_out_in_english_with_a_count_by_form():
    from knxplain.i18n import set_language
    set_language('en')
    calc = '<ParameterCalculations><ParameterCalculation Id="PC1" Language="VBScript"/></ParameterCalculations>'
    found = notes(calc + '<Script>function f() {}</Script>', '<Button Id="B" Text="b" EventHandler="f"/><Button Id="C" Text="c" EventHandler="f"/>')
    assert found == [
        'The product contains 1 parameter formula in a language other than JavaScript (VBScript). '
        'knxplain does not calculate it. Its values stay unknown.',
        'The product contains a script. knxplain does not run it. Values it sets stay unknown.',
        'The product contains 2 buttons with a script call. knxplain does not run them.']


def test_the_reading_carries_the_notes(tmp_path):
    from cross_cutting.test_parameter_memory import decode, fixture
    _, app, snapshot = fixture(tmp_path)
    E.SubElement(app.program.find('Static'), 'Script').text = 'function f() {}'
    assert decode(app, snapshot)['script_notes'] == [
        'Das Produkt enthält ein Skript. knxplain führt es nicht aus. Werte, die es setzt, bleiben unbekannt.']
