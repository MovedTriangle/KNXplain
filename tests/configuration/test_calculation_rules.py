"""ParameterCalculation rules of a product: reading them, notes for logic knxplain does not run, result typing."""
from xml.etree import ElementTree

import pytest

from configuration.conftest import APP, NS, application_xml, make_app, translated
from knxplain.configuration.calculation_rules import (CalculationRule, calculation_rules, formula_text, script_notes,
                                                      static_rules, typed_value)
from knxplain.products.application import Application

MODULE_DEFINITION = f'{APP}_MD-1'
FIRST_MODULE = f'{APP}_MD-1_M-1'
SECOND_MODULE = f'{APP}_MD-1_M-2'


def static_of(*calculations):
    """A Static element that holds the given ParameterCalculation XML snippets."""
    return ElementTree.fromstring(
        f'<Static xmlns="{NS}"><ParameterCalculations>{"".join(calculations)}</ParameterCalculations></Static>')


def calculation(rule_id='C-1', language=None, left='', right='', lr=None, rl=None, attributes=''):
    """ParameterCalculation XML; `lr` and `rl` are child elements, `attributes` adds raw attributes."""
    language = f' Language="{language}"' if language else ''
    parts = f'<LParameters>{left}</LParameters><RParameters>{right}</RParameters>'
    parts += f'<LRTransformation>{lr}</LRTransformation>' if lr is not None else ''
    parts += f'<RLTransformation>{rl}</RLTransformation>' if rl is not None else ''
    return f'<ParameterCalculation Id="{rule_id}"{language}{attributes}>{parts}</ParameterCalculation>'


def ref(ref_id, alias=None):
    return f'<ParameterRefRef RefId="{ref_id}"' + (f' AliasName="{alias}"/>' if alias else '/>')


class TestFormulaText:
    @pytest.mark.parametrize('text', [None, '', ' ', '\n\t ', '// nothing', '//Not implemented', '// a\n// b',
                                      '/* nothing */', '/* a\nb */ // c', '  // x\n  /* y */  '])
    def test_text_without_code_is_missing(self, text):
        assert formula_text(text) is None

    def test_code_is_stripped(self):
        assert formula_text('  \n a = x + 1;\n ') == 'a = x + 1;'

    @pytest.mark.parametrize('text', ['a = 1; // done', '// first\na = 1;', '/* c */ a = 1;', 'a = 1; /* c */'])
    def test_code_next_to_a_comment_counts_as_a_formula(self, text):
        assert formula_text(text) == text.strip()

    def test_the_comment_markers_inside_code_do_not_hide_the_following_line(self):
        assert formula_text('a = 1; // c\nb = 2;') == 'a = 1; // c\nb = 2;'


class TestStaticRules:
    def test_reads_id_sides_and_both_directions(self):
        static = static_of(calculation('C-1', left=ref('R-1', 'x') + ref('R-2', 'y'), right=ref('R-3', 'z'),
                                       lr='z = x + y;', rl='x = z; y = 0;'))

        assert static_rules(static) == [CalculationRule('C-1', (('x', 'R-1'), ('y', 'R-2')), (('z', 'R-3'),),
                                                        'z = x + y;', 'x = z; y = 0;')]

    def test_keeps_the_order_of_the_rules(self):
        static = static_of(calculation('C-1'), calculation('C-2'), calculation('C-3'))

        assert [rule.id for rule in static_rules(static)] == ['C-1', 'C-2', 'C-3']

    @pytest.mark.parametrize(('language', 'kept'), [(None, True), ('JavaScript', True), ('Lua', False),
                                                    ('Python', False), ('javascript', False)])
    def test_keeps_only_javascript_rules(self, language, kept):
        static = static_of(calculation('C-1', language=language, lr='a = 1;'))

        assert (len(static_rules(static)) == 1) is kept

    def test_a_skipped_language_does_not_hide_the_following_rule(self):
        static = static_of(calculation('C-1', language='Lua'), calculation('C-2'))

        assert [rule.id for rule in static_rules(static)] == ['C-2']

    def test_a_rule_without_a_container_has_empty_sides(self):
        static = static_of('<ParameterCalculation Id="C-1"/>')

        assert static_rules(static) == [CalculationRule('C-1', (), (), None, None)]

    def test_a_reference_without_an_alias_has_no_name(self):
        static = static_of(calculation(left=ref('R-1'), right=ref('R-2')))

        rule = static_rules(static)[0]
        assert (rule.left, rule.right) == (((None, 'R-1'),), ((None, 'R-2'),))

    def test_a_direction_may_be_given_as_attribute(self):
        static = static_of(calculation(attributes=' LRTransformation="a = 1;" RLTransformation="b = 2;"'))

        rule = static_rules(static)[0]
        assert (rule.lr, rule.rl) == ('a = 1;', 'b = 2;')

    def test_a_child_element_wins_over_an_attribute(self):
        static = static_of(calculation(lr='a = 1;', attributes=' LRTransformation="a = 9;"'))

        assert static_rules(static)[0].lr == 'a = 1;'

    def test_the_directions_are_independent(self):
        static = static_of(calculation(lr='a = 1;', attributes=' RLTransformation="b = 2;"'))

        rule = static_rules(static)[0]
        assert (rule.lr, rule.rl) == ('a = 1;', 'b = 2;')

    @pytest.mark.parametrize('code', ['', '   ', '//Not implemented', '/* todo */'])
    def test_a_direction_without_code_is_missing(self, code):
        static = static_of(calculation(lr=code, rl=code))

        rule = static_rules(static)[0]
        assert (rule.lr, rule.rl) == (None, None)

    def test_an_attribute_without_code_is_missing(self):
        static = static_of(calculation(attributes=' LRTransformation="//Not implemented"'))

        assert static_rules(static)[0].lr is None

    def test_a_missing_direction_is_none(self):
        assert static_rules(static_of(calculation()))[0].rl is None

    def test_the_transform_maps_the_rule_id_and_the_references_but_not_the_alias(self):
        static = static_of(calculation('C-1', left=ref('R-1', 'x'), right=ref('R-2', 'y')))

        rule = static_rules(static, lambda key: f'<{key}>')[0]

        assert (rule.id, rule.left, rule.right) == ('<C-1>', (('x', '<R-1>'),), (('y', '<R-2>'),))

    def test_without_calculations_there_are_no_rules(self):
        assert static_rules(ElementTree.fromstring(f'<Static xmlns="{NS}"/>')) == []

    def test_without_a_static_there_are_no_rules(self):
        assert static_rules(None) == []

    def test_a_rule_is_immutable(self):
        rule = static_rules(static_of(calculation()))[0]

        with pytest.raises(AttributeError):
            rule.lr = 'a = 1;'


def app_with(static='', dynamic='', module_definitions=''):
    xml = application_xml(static=static, dynamic=dynamic)
    return Application(ElementTree.fromstring(xml.replace('</ApplicationProgram>',
                                                          f'{module_definitions}</ApplicationProgram>')))


def calculations(*snippets):
    return f'<ParameterCalculations>{"".join(snippets)}</ParameterCalculations>'


def module_definition(*snippets):
    return (f'<ModuleDefs><ModuleDef Id="{MODULE_DEFINITION}" Name="Channel"><Static>{calculations(*snippets)}'
            f'</Static><Dynamic/></ModuleDef></ModuleDefs>')


def modules(*ids):
    return ''.join(f'<Module Id="{module}" RefId="{MODULE_DEFINITION}" Name="Channel"/>' for module in ids)


class TestCalculationRules:
    def test_a_product_without_calculations_has_no_rules(self):
        assert calculation_rules(make_app()) == []

    def test_reads_the_rules_of_the_application(self):
        app = app_with(static=calculations(calculation(f'{APP}_PC-1', left=ref(f'{APP}_R-1', 'x'), lr='a = x;')))

        assert calculation_rules(app) == [CalculationRule(f'{APP}_PC-1', (('x', f'{APP}_R-1'),), (), 'a = x;', None)]

    def test_skips_rules_in_other_languages(self):
        app = app_with(static=calculations(calculation('C-1', language='Lua'), calculation('C-2')))

        assert [rule.id for rule in calculation_rules(app)] == ['C-2']

    def test_a_module_instance_gets_its_own_ids(self):
        rule_id, reference = f'{MODULE_DEFINITION}_PC-1', f'{MODULE_DEFINITION}_P-1_R-1'
        app = app_with(dynamic=modules(FIRST_MODULE), module_definitions=module_definition(
            calculation(rule_id, left=ref(reference, 'x'), right=ref(reference, 'y'), lr='y = x;')))

        [rule] = calculation_rules(app)

        assert rule.id == app.instance_id(MODULE_DEFINITION, FIRST_MODULE, rule_id)
        assert rule.left == (('x', app.instance_id(MODULE_DEFINITION, FIRST_MODULE, reference)),)
        assert rule.right == (('y', app.instance_id(MODULE_DEFINITION, FIRST_MODULE, reference)),)

    def test_every_module_instance_has_the_rule_once(self):
        rule_id = f'{MODULE_DEFINITION}_PC-1'
        app = app_with(dynamic=modules(FIRST_MODULE, SECOND_MODULE),
                       module_definitions=module_definition(calculation(rule_id, lr='a = 1;')))

        ids = [rule.id for rule in calculation_rules(app)]

        assert ids == [app.instance_id(MODULE_DEFINITION, FIRST_MODULE, rule_id),
                       app.instance_id(MODULE_DEFINITION, SECOND_MODULE, rule_id)]
        assert len(set(ids)) == 2

    def test_application_rules_come_before_module_rules_with_unchanged_ids(self):
        rule_id = f'{MODULE_DEFINITION}_PC-1'
        app = app_with(static=calculations(calculation(f'{APP}_PC-1')), dynamic=modules(FIRST_MODULE),
                       module_definitions=module_definition(calculation(rule_id)))

        ids = [rule.id for rule in calculation_rules(app)]

        assert ids == [f'{APP}_PC-1', app.instance_id(MODULE_DEFINITION, FIRST_MODULE, rule_id)]

    def test_a_module_definition_without_an_instance_has_no_rules(self):
        app = app_with(module_definitions=module_definition(calculation(f'{MODULE_DEFINITION}_PC-1')))

        assert calculation_rules(app) == []

    def test_module_rules_in_other_languages_are_skipped(self):
        app = app_with(dynamic=modules(FIRST_MODULE), module_definitions=module_definition(
            calculation(f'{MODULE_DEFINITION}_PC-1', language='Lua')))

        assert calculation_rules(app) == []


def notes_of(static='', dynamic=''):
    return script_notes(app_with(static=static, dynamic=dynamic))


class TestScriptNotes:
    def test_a_product_with_only_javascript_has_no_notes(self):
        static = calculations(calculation('C-1', lr='a = 1;'), calculation('C-2', language='JavaScript'))

        notes = notes_of(static=static)

        assert notes == []

    def test_a_product_without_logic_has_no_notes(self):
        assert script_notes(make_app()) == []

    def test_a_formula_in_another_language_is_noted_with_its_language(self):
        [note] = notes_of(static=calculations(calculation('C-1', language='Lua')))

        assert translated(note)
        assert note.values == {'count': 1, 'languages': 'Lua'}

    def test_one_and_several_formulas_use_different_texts(self):
        [one] = notes_of(static=calculations(calculation('C-1', language='Lua')))
        [many] = notes_of(static=calculations(calculation('C-1', language='Lua'), calculation('C-2', language='Lua')))

        assert translated(one) and translated(many)
        assert one.source != many.source
        assert many.values['count'] == 2

    def test_javascript_formulas_do_not_appear_in_the_list_of_languages(self):
        static = calculations(calculation('C-1', language='JavaScript'), calculation('C-2'),
                              calculation('C-3', language='Lua'))

        [note] = notes_of(static=static)

        assert note.values == {'count': 1, 'languages': 'Lua'}

    def test_an_element_that_is_no_formula_never_counts_as_one(self):
        script = '<Scripts><Script Language="Basic">a();</Script></Scripts>'
        static = calculations(calculation('C-1', language='Lua')) + script

        notes = notes_of(static=static)

        assert notes[0].values == {'count': 1, 'languages': 'Lua'}

    def test_the_languages_are_sorted_and_listed_once(self):
        static = calculations(*(calculation(f'C-{number}', language=language)
                                for number, language in enumerate(['Python', 'Lua', 'Python', 'Lua', 'Basic'])))

        [note] = notes_of(static=static)

        assert note.values == {'count': 5, 'languages': 'Basic, Lua, Python'}

    def test_a_script_with_content_is_noted(self):
        [note] = notes_of(static='<Scripts><Script>doSomething();</Script></Scripts>')

        assert translated(note)

    @pytest.mark.parametrize('content', ['', '  \n\t '])
    def test_an_empty_script_is_not_noted(self, content):
        assert notes_of(static=f'<Scripts><Script>{content}</Script></Scripts>') == []

    def test_several_scripts_make_one_note(self):
        static = '<Scripts><Script>a();</Script><Script>b();</Script></Scripts>'

        assert len(notes_of(static=static)) == 1

    def test_a_script_is_found_anywhere_in_the_program(self):
        assert len(notes_of(dynamic='<Channel Id="CH"><Script>a();</Script></Channel>')) == 1

    @pytest.mark.parametrize('attribute', ['EventHandler', 'EventHandlerOnline'])
    def test_a_button_with_an_event_handler_is_noted(self, attribute):
        [note] = notes_of(dynamic=f'<Button Id="B-1" {attribute}="Handler"/>')

        assert translated(note)
        assert note.values == {'count': 1}

    @pytest.mark.parametrize('attributes', ['', 'EventHandler=""', 'EventHandlerOnline=""', 'Text="Press"'])
    def test_a_button_without_an_event_handler_is_not_noted(self, attributes):
        assert notes_of(dynamic=f'<Button Id="B-1" {attributes}/>') == []

    def test_only_buttons_with_a_handler_are_counted(self):
        dynamic = ('<Button Id="B-1" EventHandler="a"/><Button Id="B-2"/><Button Id="B-3" EventHandlerOnline="b"/>'
                   '<Button Id="B-4" EventHandler="c" EventHandlerOnline="d"/>')

        [note] = notes_of(dynamic=dynamic)

        assert note.values == {'count': 3}

    def test_one_and_several_buttons_use_different_texts(self):
        [one] = notes_of(dynamic='<Button Id="B-1" EventHandler="a"/>')
        [many] = notes_of(dynamic='<Button Id="B-1" EventHandler="a"/><Button Id="B-2" EventHandler="b"/>')

        assert translated(one) and translated(many)
        assert one.source != many.source

    def test_every_kind_of_logic_has_its_own_note_in_a_fixed_order(self):
        static = calculations(calculation('C-1', language='Lua')) + '<Scripts><Script>a();</Script></Scripts>'

        notes = notes_of(static=static, dynamic='<Button Id="B-1" EventHandler="a"/>')

        assert len(notes) == 3
        assert all(translated(note) for note in notes)
        assert 'languages' in notes[0].values
        assert notes[1].values == {}
        assert notes[2].values == {'count': 1}


def info(kind, low=None, high=None, options=()):
    """The type information of a parameter as `_type_info` gives it."""
    result = {'kind': kind}
    if low is not None:
        result.update(min=low, max=high)
    if kind == 'enum':
        result['options'] = [{'value': value, 'text': f'Option {value}'} for value in options]
    return result


class TestTypedValueRejectsNonNumbers:
    @pytest.mark.parametrize('value', [True, False, None, '5', b'5', [5], float('nan'), float('inf'), -float('inf')])
    @pytest.mark.parametrize('kind', ['float', 'integer', 'duration', 'enum'])
    def test_is_not_a_value(self, kind, value):
        assert typed_value(info(kind, '0', '10', ('0', '1', '5')), value) is None


class TestTypedFloat:
    @pytest.mark.parametrize(('number', 'expected'), [
        (21, '21'), (21.0, '21'), (21.5, '21.5'), (2.50, '2.5'), (0, '0'), (-20, '-20'), (40, '40'),
        (0.1 + 0.2, '0.30000000000000004'), (1e-7, '0.0000001'), (-0.5, '-0.5'),
    ])
    def test_gives_the_plain_decimal_text(self, number, expected):
        assert typed_value(info('float', '-20', '40'), number) == expected

    @pytest.mark.parametrize('number', [-20.01, -21, 40.01, 41, 1e22, -1e22])
    def test_outside_the_range_is_no_value(self, number):
        assert typed_value(info('float', '-20', '40'), number) is None

    def test_the_range_limits_are_inclusive(self):
        limits = info('float', '-0.5', '0.25')

        assert typed_value(limits, -0.5) == '-0.5'
        assert typed_value(limits, 0.25) == '0.25'
        assert typed_value(limits, -0.51) is None
        assert typed_value(limits, 0.26) is None

    def test_a_large_whole_number_is_written_without_an_exponent(self):
        assert typed_value(info('float', '0', '1000'), 100) == '100'
        assert typed_value(info('float', '0', '1000'), 1000) == '1000'

    @pytest.mark.parametrize('limits', [(None, None), ('x', '1'), ('0', 'y'), ('', '1')])
    def test_unusable_limits_give_no_value(self, limits):
        description = {'kind': 'float'}
        if limits[0] is not None:
            description.update(min=limits[0], max=limits[1])

        assert typed_value(description, 1) is None

    def test_a_whole_float_is_accepted_like_an_integer(self):
        assert typed_value(info('float', '0', '10'), 3.0) == '3'


class TestTypedEnum:
    OPTIONS = ('0', '1', '5')

    @pytest.mark.parametrize(('number', 'expected'), [(0, '0'), (1, '1'), (5, '5'), (5.0, '5'), (1.0, '1')])
    def test_a_listed_option_is_a_value(self, number, expected):
        assert typed_value(info('enum', options=self.OPTIONS), number) == expected

    @pytest.mark.parametrize('number', [2, 4, 6, -1, 0.5, 1.5, 5.000001, 1e300])
    def test_anything_else_is_no_value(self, number):
        assert typed_value(info('enum', options=self.OPTIONS), number) is None

    def test_negative_options_work(self):
        assert typed_value(info('enum', options=('-1', '2')), -1) == '-1'

    def test_an_enum_without_options_has_no_value(self):
        assert typed_value({'kind': 'enum'}, 1) is None
        assert typed_value(info('enum', options=()), 1) is None


class TestTypedInteger:
    @pytest.mark.parametrize('kind', ['integer', 'duration'])
    @pytest.mark.parametrize(('number', 'expected'), [(1, '1'), (50, '50'), (100, '100'), (50.0, '50')])
    def test_a_whole_number_in_range_is_a_value(self, kind, number, expected):
        assert typed_value(info(kind, '1', '100'), number) == expected

    @pytest.mark.parametrize('kind', ['integer', 'duration'])
    @pytest.mark.parametrize('number', [0, 101, -1, 1e300, 50.5, 0.99, 100.01])
    def test_outside_the_range_or_fractional_is_no_value(self, kind, number):
        assert typed_value(info(kind, '1', '100'), number) is None

    def test_negative_ranges_work(self):
        description = info('integer', '-128', '127')

        assert typed_value(description, -128) == '-128'
        assert typed_value(description, 127) == '127'
        assert typed_value(description, -129) is None
        assert typed_value(description, 128) is None


class TestTypedOtherKinds:
    @pytest.mark.parametrize('kind', ['unsupported', 'text', 'color', '', None])
    def test_a_kind_without_formula_values_has_no_value(self, kind):
        assert typed_value({'kind': kind, 'min': '0', 'max': '10'}, 5) is None

    def test_information_without_a_kind_has_no_value(self):
        assert typed_value({}, 5) is None
