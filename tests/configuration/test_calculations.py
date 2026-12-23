"""Parameter changes carried into dependent parameters through the product formulas."""
from xml.sax.saxutils import escape

import pytest

from configuration.conftest import APP, make_app, refused
from knxplain.configuration.calculations import MAX_RULES, SOURCE, calculate_parameters

TYPES = (f'<ParameterTypes>'
         f'<ParameterType Id="{APP}_PT-N"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" '
         f'maxInclusive="100"/></ParameterType>'
         f'<ParameterType Id="{APP}_PT-E"><TypeRestriction Base="Value" SizeInBit="8">'
         f'<Enumeration Text="Off" Value="0" Id="{APP}_PT-E_EN-0"/>'
         f'<Enumeration Text="On" Value="1" Id="{APP}_PT-E_EN-1"/></TypeRestriction></ParameterType>'
         f'<ParameterType Id="{APP}_PT-T"><TypeText SizeInBit="80"/></ParameterType>'
         f'</ParameterTypes>')
KINDS = {'N': 'PT-N', 'E': 'PT-E', 'T': 'PT-T'}


def ref(number):
    """The id of the parameter reference of parameter `number`."""
    return f'{APP}_P-{number}_R-{number}'


def side(name, numbers):
    refs = ''.join(f'<ParameterRefRef RefId="{ref(n)}" AliasName="{alias}"/>' for alias, n in numbers)
    return f'<{name}>{refs}</{name}>'


def calculation(rule_id, left, right, *, lr=None, rl=None):
    """A ParameterCalculation; left and right are (alias, parameter number) pairs."""
    formulas = ''.join(f'<{tag}>{escape(text)}</{tag}>' for tag, text in
                       (('LRTransformation', lr), ('RLTransformation', rl)) if text is not None)
    return (f'<ParameterCalculation Id="{APP}_PC-{rule_id}">{side("LParameters", left)}'
            f'{side("RParameters", right)}{formulas}</ParameterCalculation>')


def application(*calculations, kinds='NNNNNN'):
    """An application with one parameter per letter of `kinds` (N number 0..100, E enum 0/1, T text)."""
    parameters = ''.join(f'<Parameter Id="{APP}_P-{n}" Name="P{n}" ParameterType="{APP}_{KINDS[kind]}" '
                         f'Text="Parameter {n}" Value="0"/>' for n, kind in enumerate(kinds, start=1))
    refs = ''.join(f'<ParameterRef Id="{ref(n)}" RefId="{APP}_P-{n}"/>' for n in range(1, len(kinds) + 1))
    static = (f'{TYPES}<Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs>'
              f'<ParameterCalculations>{"".join(calculations)}</ParameterCalculations>')
    return make_app(static=static)


def doubling(**formulas):
    """P1 (a) and P2 (b): b = a * 2 in lr, a = b + 1 in rl, unless other formulas are given."""
    return calculation('r1', [('a', 1)], [('b', 2)], **formulas)


def both():
    return application(doubling(lr='b = a * 2;', rl='a = b + 1;'))


def rule_id(number):
    return f'{APP}_PC-{number}'


class TestNothingRequested:
    @pytest.mark.parametrize('requested', [dict, lambda: None])
    def test_without_an_explicit_change_nothing_is_calculated(self, requested):
        assert calculate_parameters(both(), {ref(1): '1'}, requested()) == ({}, [])


class TestDirection:
    def test_a_change_on_the_left_runs_the_lr_formula(self):
        derived, records = calculate_parameters(both(), {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}
        assert [r['direction'] for r in records] == ['lr']

    def test_a_change_on_the_right_runs_the_rl_formula(self):
        derived, records = calculate_parameters(both(), {ref(1): '1', ref(2): '2'}, {ref(2): '5'})

        assert derived == {ref(1): '6'}
        assert [r['direction'] for r in records] == ['rl']

    def test_a_rule_the_change_does_not_reach_does_not_run(self):
        app = application(doubling(lr='b = a * 2;', rl='a = b + 1;'), kinds='NNNN')

        assert calculate_parameters(app, {}, {ref(3): '5'}) == ({}, [])

    def test_a_missing_rl_formula_falls_back_to_the_lr_formula(self):
        app = application(doubling(lr='b = a * 2;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5', ref(2): '10'})

        assert derived == {ref(2): '10'}
        assert records[0]['direction'] == 'lr'

    def test_a_missing_lr_formula_falls_back_to_the_rl_formula_for_an_impacted_input(self):
        app = application(calculation('r1', [('a', 1)], [('b', 2)], rl='a = b + 1;'),
                          calculation('r2', [('a', 3)], [('b', 2)], lr='b = a * 2;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '1'}, {ref(3): '5'})

        assert derived == {ref(2): '10', ref(1): '11'}
        assert [(r['id'], r['direction']) for r in records] == [(rule_id('r2'), 'lr'), (rule_id('r1'), 'rl')]

    def test_a_rule_without_any_formula_is_ignored(self):
        app = application(doubling(), kinds='NN')

        assert calculate_parameters(app, {}, {ref(1): '5'}) == ({}, [])

    @pytest.mark.parametrize('left, right', [((), (('b', 2),)), ((('a', 1),), ())])
    def test_a_rule_with_an_empty_side_is_ignored(self, left, right):
        app = application(calculation('r1', left, right, lr='b = a;', rl='a = b;'))

        assert calculate_parameters(app, {}, {ref(1): '5', ref(2): '5'}) == ({}, [])


class TestRecords:
    def test_a_record_names_the_rule_the_direction_the_inputs_and_the_values(self):
        _, records = calculate_parameters(both(), {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert records == [{'id': rule_id('r1'), 'direction': 'lr', 'inputs': [ref(1)],
                            'values': {ref(2): '10'}, 'source': SOURCE}]
        assert SOURCE == 'product_script'

    def test_a_record_lists_every_input_of_the_direction_in_order(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2)], lr='b = a + c;'))

        _, records = calculate_parameters(app, {ref(1): '1', ref(3): '4'}, {ref(1): '5'})

        assert records[0]['inputs'] == [ref(1), ref(3)]

    def test_a_calculation_without_a_new_value_still_leaves_a_record(self):
        app = application(doubling(lr='b = 7;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '7'}, {ref(1): '5'})

        assert derived == {}
        assert [(r['id'], r['values']) for r in records] == [(rule_id('r1'), {})]


class TestChains:
    def test_a_derived_value_feeds_the_next_rule(self):
        app = application(calculation('r1', [('a', 1)], [('b', 2)], lr='b = a * 2;'),
                          calculation('r2', [('a', 2)], [('b', 3)], lr='b = a + 1;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '3'}, {ref(1): '5'})

        assert derived == {ref(2): '10', ref(3): '11'}
        assert [r['id'] for r in records] == [rule_id('r1'), rule_id('r2')]

    def test_a_rule_runs_after_the_rule_that_produces_its_input(self):
        app = application(calculation('r2', [('a', 2)], [('b', 3)], lr='b = a + 1;'),
                          calculation('r1', [('a', 1)], [('b', 2)], lr='b = a * 2;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '3'}, {ref(1): '5'})

        assert derived == {ref(2): '10', ref(3): '11'}
        assert [r['id'] for r in records] == [rule_id('r1'), rule_id('r2')]

    def test_an_unmoved_value_of_the_first_rule_does_not_move_the_second_one(self):
        app = application(calculation('r1', [('a', 1)], [('b', 2)], lr='b = 4;'),
                          calculation('r2', [('a', 2)], [('b', 3)], lr='b = a + 1;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '4', ref(3): '5'}, {ref(1): '5'})

        assert derived == {}


class TestOutputsTheChangeDoesNotMove:
    def test_an_output_that_does_not_read_the_changed_input_keeps_the_device_value(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2), ('d', 4)],
                                      lr='b = a * 2; d = c + 1;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '4', ref(4): '9'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}

    def test_an_output_whose_value_does_not_change_is_not_written(self):
        app = application(doubling(lr='b = a * 0 + 4;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '4'}, {ref(1): '5'})

        assert derived == {}
        assert records[0]['values'] == {}

    def test_an_output_is_written_when_the_old_input_is_not_known(self):
        app = application(doubling(lr='b = a * 0 + 4;'))

        derived, _ = calculate_parameters(app, {ref(2): '4'}, {ref(1): '5'})

        assert derived == {ref(2): '4'}

    def test_an_output_is_written_when_the_old_input_is_no_number(self):
        app = application(doubling(lr='b = a * 0 + 4;'))

        derived, _ = calculate_parameters(app, {ref(1): 'x', ref(2): '4'}, {ref(1): '5'})

        assert derived == {ref(2): '4'}

    def test_an_output_is_written_when_it_changes_by_the_new_input(self):
        app = application(doubling(lr='b = a * 2;'))

        derived, _ = calculate_parameters(app, {ref(1): '4', ref(2): '8'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}

    def test_a_value_the_change_moves_back_to_its_old_result_is_not_written(self):
        app = application(doubling(lr='b = a * 2;'))

        derived, _ = calculate_parameters(app, {ref(1): '5', ref(2): '10'}, {ref(1): '5'})

        assert derived == {}

    def test_a_formula_without_a_readable_text_decides_by_the_old_and_new_result(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2), ('d', 4)],
                                      lr='b = [a][0] * 2; d = [c][0] + 1;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '4', ref(4): '5'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}


class TestUnknownInputs:
    def test_an_output_that_depends_on_an_unknown_input_blocks(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2)], lr='b = a + c;'))

        with pytest.raises(ValueError, match='Missing explicit'):
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

    def test_the_same_formula_runs_when_the_other_input_is_known(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2)], lr='b = a + c;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '4'}, {ref(1): '5'})

        assert derived == {ref(2): '9'}

    def test_a_changed_input_without_a_number_blocks(self):
        with pytest.raises(ValueError, match='Missing explicit'):
            calculate_parameters(both(), {ref(1): '1', ref(2): '2'}, {ref(1): 'abc'})

    def test_an_unknown_input_the_output_does_not_depend_on_with_a_finite_domain_does_not_block(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2)], lr='b = a + c * 0;'), kinds='NNE')

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert derived == {ref(2): '5'}

    def test_an_unknown_input_without_a_finite_domain_makes_the_value_unproven(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2)], lr='b = a + c * 0;'), kinds='NNT')

        with refused():
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

    def test_an_unknown_input_of_an_unmoved_output_is_ignored(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2), ('d', 4)],
                                      lr='b = a * 2; d = c + 1;'), kinds='NNTN')

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(4): '9'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}

    def test_an_interaction_of_two_unknown_inputs_is_found_by_their_combinations(self):
        app = application(calculation('r1', [('a', 1), ('c', 3), ('d', 4)], [('b', 2)], lr='b = a + c * d;'),
                          kinds='NNEE')

        with refused() as caught:
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert caught.value.args[0].values == {'rule': rule_id('r1'), 'inputs': f'{ref(3)}, {ref(4)}'}

    def test_two_unknown_inputs_without_an_interaction_do_not_block(self):
        app = application(calculation('r1', [('a', 1), ('c', 3), ('d', 4)], [('b', 2)], lr='b = a + c * d * 0;'),
                          kinds='NNEE')

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert derived == {ref(2): '5'}


class TestOutputOrder:
    def test_an_output_the_change_does_not_move_does_not_stop_the_outputs_after_it(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('d', 4), ('b', 2)], lr='d = c + 1; b = a * 2;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(3): '4', ref(4): '9'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}

    def test_an_output_with_an_unchanged_value_does_not_stop_the_outputs_after_it(self):
        app = application(calculation('r1', [('a', 1)], [('d', 4), ('b', 2)], lr='d = a * 0 + 4; b = a * 2;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2', ref(4): '4'}, {ref(1): '5'})

        assert derived == {ref(2): '10'}

    def test_an_output_the_formula_never_assigns_keeps_the_device_value(self):
        app = application(doubling(lr='c = a;'))

        derived, records = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert derived == {}
        assert [r['values'] for r in records] == [{}]


class TestParametersTheProductDoesNotDescribe:
    def test_a_calculated_value_for_an_unknown_parameter_is_refused(self):
        app = application(calculation('r1', [('a', 1)], [('b', 9)], lr='b = a * 2;'))

        with refused() as caught:
            calculate_parameters(app, {ref(1): '1'}, {ref(1): '5'})

        assert caught.value.args[0].values == {'parameter': ref(9)}


class TestUnknownInputsOfUnmovedOutputs:
    def test_an_explicit_value_beside_an_unprovable_unmoved_output_is_no_conflict(self):
        app = application(calculation('r1', [('a', 1), ('c', 3)], [('b', 2), ('d', 4)],
                                      lr='b = c + 1; d = a * 2;'))

        derived, _ = calculate_parameters(app, {ref(1): '1'}, {ref(1): '5', ref(2): '50'})

        assert derived == {ref(4): '10'}

    def test_the_unknown_input_that_the_output_reads_is_named(self):
        app = application(calculation('r1', [('a', 1), ('c', 3), ('d', 4)], [('b', 2)], lr='b = a + d;'),
                          kinds='NNEE')

        with pytest.raises(ValueError) as caught:
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert ref(4) in str(caught.value)
        assert ref(3) not in str(caught.value)


class TestConflicts:
    def test_an_explicit_value_that_equals_the_calculated_one_is_accepted(self):
        app = application(doubling(lr='b = a * 2;'))

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5', ref(2): '10'})

        assert derived == {ref(2): '10'}

    def test_an_explicit_value_that_differs_from_the_calculated_one_is_refused(self):
        app = application(doubling(lr='b = a * 2;'))

        with pytest.raises(ValueError, match='conflict'):
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5', ref(2): '11'})

    def test_two_explicit_values_that_both_formulas_contradict_are_refused(self):
        with pytest.raises(ValueError, match='conflict'):
            calculate_parameters(both(), {ref(1): '1', ref(2): '2'}, {ref(1): '5', ref(2): '10'})

    def test_an_explicit_value_that_differs_from_an_unmoved_output_is_refused(self):
        app = application(doubling(lr='b = a * 0 + 4;'))

        with pytest.raises(ValueError, match='conflict'):
            calculate_parameters(app, {ref(1): '5', ref(2): '4'}, {ref(1): '5', ref(2): '9'})

    def test_a_cycle_of_rules_is_refused(self):
        app = application(calculation('r1', [('a', 1)], [('b', 2)], lr='b = a + 1;'),
                          calculation('r2', [('a', 2)], [('b', 1)], lr='b = a + 1;'))

        with pytest.raises(ValueError, match='cycle'):
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

    def test_two_rules_that_write_one_parameter_are_refused(self):
        app = application(calculation('r1', [('a', 1)], [('b', 3)], lr='b = a;'),
                          calculation('r2', [('a', 2)], [('b', 3)], lr='b = a;'))

        with pytest.raises(ValueError, match='Conflicting'):
            calculate_parameters(app, {}, {ref(1): '5', ref(2): '6'})

    def test_two_rules_with_the_same_identity_are_refused(self):
        app = application(calculation('r1', [('a', 1)], [('b', 2)], lr='b = a;'),
                          calculation('r1', [('a', 3)], [('b', 4)], lr='b = a;'))

        with pytest.raises(ValueError, match='Duplicate'):
            calculate_parameters(app, {}, {ref(1): '5'})


class TestBudget:
    @staticmethod
    def many(count):
        return application(*(calculation(f'x{i}', [('a', 1)], [('b', 2)], lr='b = a;') for i in range(count)),
                           kinds='NNNN')

    def test_the_largest_graph_within_the_budget_runs(self):
        assert calculate_parameters(self.many(MAX_RULES), {}, {ref(3): '5'}) == ({}, [])

    def test_a_graph_over_the_budget_is_refused(self):
        with pytest.raises(ValueError, match='budget'):
            calculate_parameters(self.many(MAX_RULES + 1), {}, {ref(3): '5'})

    def test_rules_without_a_formula_do_not_count_against_the_budget(self):
        app = application(*(calculation(f'x{i}', [('a', 1)], [('b', 2)]) for i in range(MAX_RULES + 1)))

        assert calculate_parameters(app, {}, {ref(3): '5'}) == ({}, [])


class TestResults:
    def test_a_formula_that_throws_is_refused_with_a_translated_text(self):
        app = application(doubling(lr='b = a.x.y;'))

        with refused() as caught:
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert caught.value.args[0].values == {'rule': rule_id('r1')}

    def test_a_formula_that_gives_no_finite_number_is_refused_with_a_translated_text(self):
        app = application(doubling(lr='b = 10 / (a - 5);'))

        with refused():
            calculate_parameters(app, {ref(1): '6', ref(2): '10'}, {ref(1): '5'})

    @pytest.mark.parametrize('formula', ['b = a * 100;', 'b = a / 4;', 'b = 0 - a;'])
    def test_a_value_that_does_not_fit_the_parameter_type_is_refused_with_a_translated_text(self, formula):
        app = application(doubling(lr=formula))

        with refused() as caught:
            calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '5'})

        assert caught.value.args[0].values == {'parameter': ref(2)}

    def test_a_value_that_does_not_fit_an_enum_is_refused_with_a_translated_text(self):
        app = application(doubling(lr='b = a;'), kinds='NE')

        with refused():
            calculate_parameters(app, {ref(1): '1', ref(2): '0'}, {ref(1): '5'})

    def test_a_value_that_fits_an_enum_is_derived(self):
        app = application(doubling(lr='b = a - 4;'), kinds='NE')

        derived, _ = calculate_parameters(app, {ref(1): '1', ref(2): '0'}, {ref(1): '5'})

        assert derived == {ref(2): '1'}

    def test_a_value_at_the_ends_of_the_range_is_accepted(self):
        app = application(doubling(lr='b = a;'))

        low, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '0'})
        high, _ = calculate_parameters(app, {ref(1): '1', ref(2): '2'}, {ref(1): '100'})

        assert (low, high) == ({ref(2): '0'}, {ref(2): '100'})
