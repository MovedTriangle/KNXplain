"""Storage-free parameter values derived from read values through the product formulas."""
import pytest

from configuration.conftest import translated
from knxplain.configuration import derivation, script_engine
from knxplain.configuration.calculation_rules import CalculationRule
from knxplain.configuration.derivation import MAX_ROUNDS, derive, number, variations

INTEGER = {'kind': 'integer', 'min': '0', 'max': '100'}
BINARY = {'kind': 'enum', 'options': [{'value': '0'}, {'value': '1'}]}
TEXT = {'kind': 'text'}


@pytest.fixture(autouse=True)
def no_tight_formula_deadline(monkeypatch):
    """A busy machine can miss the 50 ms limit of one formula. The limit itself is tested in test_script_engine.py."""
    monkeypatch.setattr(script_engine, 'TIMEOUT_SECONDS', script_engine.BATCH_TIMEOUT_SECONDS)


def enum(count):
    return {'kind': 'enum', 'options': [{'value': str(i)} for i in range(count)]}


def rule(rule_id, left, right, *, lr=None, rl=None):
    """A calculation rule; left and right are (alias, parameter id) pairs."""
    return CalculationRule(rule_id, tuple(left), tuple(right), lr, rl)


def row(key, value=None, status='unknown', **flags):
    return {'id': key, 'value': value, 'status': status, 'reason': 'no value', 'source': 'device', **flags}


def decoded(key, value):
    return row(key, value, 'decoded')


def run(rules, rows, infos=None):
    """The rows after derive(), by id."""
    derive(rules, rows, {key: INTEGER for key in ('L', 'R', 'M', 'N')} if infos is None else infos)
    return {r['id']: r for r in rows}


class TestNumber:
    @pytest.mark.parametrize('text, expected', [
        ('5', 5), ('-5', -5), ('0', 0), ('+5', 5), ('1.5', 1.5), ('-0.25', -0.25), ('1e3', 1000.0),
        (str(2 ** 53), 2 ** 53), (str(-2 ** 53), -2 ** 53),
    ])
    def test_a_valid_text_gives_its_number(self, text, expected):
        assert number(text) == expected

    @pytest.mark.parametrize('text', [
        None, '', 'abc', '1,5', 'inf', '-inf', 'nan', '1e999', str(2 ** 53 + 1), str(-2 ** 53 - 1),
        str(2 ** 64),
    ])
    def test_a_text_without_an_exact_number_gives_none(self, text):
        assert number(text) is None

    def test_an_integer_text_stays_an_integer(self):
        assert type(number('7')) is int
        assert type(number('7.0')) is float


class TestVariations:
    def test_an_enum_runs_through_all_its_options_one_input_at_a_time(self):
        first, changes, labels, complete = variations({'k': 9}, [('a', 'A'), ('b', 'B')],
                                                      {'A': enum(3), 'B': enum(2)})

        assert first == {'k': 9, 'a': 0, 'b': 0}
        assert changes == [{}, {'a': 1}, {'a': 2}, {'b': 1}]
        assert labels == [None, 'a', 'a', 'b']
        assert complete is True

    def test_without_unknown_inputs_only_the_base_runs(self):
        first, changes, labels, complete = variations({'k': 9}, [], {})

        assert (first, changes, labels, complete) == ({'k': 9}, [{}], [None], True)

    def test_samples_replace_the_domain_when_whole_domains_are_off(self):
        first, changes, labels, complete = variations({}, [('a', 'A')], {'A': enum(5)}, whole_domains=False)

        assert [first['a']] + [change['a'] for change in changes[1:]] == [0, 1, 2, 3, 4]
        assert labels[0] is None and set(labels[1:]) == {'a'}
        assert complete is False

    @pytest.mark.parametrize('kind, low, high, expected', [
        ('integer', '0', '10', (0, 10, 5)),
        ('integer', '1', '4', (1, 4, 2)),
        ('integer', '5', '9', (5, 9, 7)),
        ('integer', '-4', '0', (-4, 0, -2)),
        ('integer', '-10', '30', (-10, 30, 10, 0)),
        ('duration', '0', '7', (0, 7, 3)),
        ('float', '0', '1', (0, 1, 0.5)),
        ('float', '1', '2', (1, 2, 1.5)),
        ('float', '-1', '2', (-1, 2, 0.5, 0)),
        ('integer', '3', '2', (0, 1)),
        ('integer', '4', '4', (4,)),
        ('text', '0', '10', (0, 1)),
        ('unsupported', '0', '10', (0, 1)),
    ])
    def test_a_range_is_sampled_at_its_ends_middle_and_zero(self, kind, low, high, expected):
        info = {'kind': kind, 'min': low, 'max': high}

        first, changes, _, _ = variations({}, [('a', 'A')], {'A': info}, whole_domains=False)

        assert tuple([first['a']] + [change['a'] for change in changes[1:]]) == expected

    @pytest.mark.parametrize('info', [
        lambda: {'kind': 'integer', 'min': '0'}, lambda: {'kind': 'integer', 'max': '9'},
        lambda: {'kind': 'integer', 'min': 'x', 'max': '9'}, lambda: {'kind': 'integer', 'min': '0', 'max': 'x'},
        lambda: {'kind': 'enum', 'options': []}, lambda: {'kind': 'enum'},
        lambda: {'kind': 'enum', 'options': [{'value': 'x'}]}, dict, lambda: None,
    ])
    def test_an_input_without_a_usable_domain_gets_the_default_samples(self, info):
        infos = {} if info() is None else {'A': info()}

        first, changes, _, complete = variations({}, [('a', 'A')], infos)

        assert [first['a'], changes[1]['a']] == [0, 1] and len(changes) == 2
        assert complete is False

    def test_an_enum_is_sampled_with_at_most_sixteen_options(self):
        first, changes, _, _ = variations({}, [('a', 'A')], {'A': enum(20)}, whole_domains=False)

        assert [first['a']] + [change['a'] for change in changes[1:]] == list(range(16))

    def test_options_without_a_number_are_left_out(self):
        info = {'kind': 'enum', 'options': [{'value': 'x'}, {'value': '4'}, {}, {'value': '7'}]}

        first, changes, _, complete = variations({}, [('a', 'A')], {'A': info})

        assert [first['a']] + [change['a'] for change in changes[1:]] == [4, 7]
        assert complete is True

    def test_a_range_runs_through_all_its_values(self):
        info = {'kind': 'integer', 'min': '-2', 'max': '1'}

        first, changes, _, complete = variations({}, [('a', 'A')], {'A': info})

        assert [first['a']] + [change['a'] for change in changes[1:]] == [-2, -1, 0, 1]
        assert complete is True

    @pytest.mark.parametrize('kind, low, high, whole', [
        ('integer', '5000', '5003', True), ('integer', '4', '4', True),
        ('integer', '0', '4095', True), ('integer', '0', '4096', False), ('duration', '0', '4095', True),
        ('duration', '0', '4096', False), ('integer', '0.5', '3', False), ('integer', '0', '3.5', False),
        ('float', '0', '3', False),
    ])
    def test_a_range_is_a_whole_domain_only_for_whole_numbers_within_4096_values(self, kind, low, high, whole):
        info = {'kind': kind, 'min': low, 'max': high}

        _, _, _, complete = variations({}, [('a', 'A')], {'A': info})

        assert complete is whole

    @pytest.mark.parametrize('count, whole', [(1, True), (2, True), (4096, True), (4097, False)])
    def test_an_enum_is_a_whole_domain_up_to_4096_options(self, count, whole):
        _, _, _, complete = variations({}, [('a', 'A')], {'A': enum(count)})

        assert complete is whole

    @pytest.mark.parametrize('last, whole', [(3, True), (4, False)])
    def test_the_sets_of_all_inputs_together_stay_within_the_bound(self, last, whole):
        big = {'kind': 'integer', 'min': '0', 'max': '4095'}
        unknown = [(name, name.upper()) for name in 'abcd'] + [('e', 'E')]
        infos = {**{name.upper(): big for name in 'abcd'}, 'E': enum(last)}

        _, changes, _, complete = variations({}, unknown, infos)

        assert complete is whole
        assert len(changes) == 1 + 4 * 4095 + (last - 1)

    def test_an_input_past_the_bound_falls_back_to_samples_while_the_others_keep_their_domain(self):
        big = {'kind': 'integer', 'min': '0', 'max': '4095'}
        unknown = [(name, name.upper()) for name in 'abcd'] + [('e', 'E')]
        infos = {**{name.upper(): big for name in 'abcd'}, 'E': {'kind': 'integer', 'min': '0', 'max': '3'}}

        first, changes, labels, _ = variations({}, unknown, infos)

        assert labels.count('a') == 4095
        assert labels.count('e') == 2
        assert first['e'] == 0


class TestForwardDerivation:
    def test_the_left_side_is_calculated_from_the_right_side_by_the_rl_formula(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), decoded('R', '5')])

        assert rows['L']['value'] == '10'
        assert rows['L']['status'] == 'decoded'
        assert rows['L']['source'] == 'parameter_calculation'
        assert rows['L']['derivation'] == 'rl'
        assert rows['L']['calculations'] == ['r1']
        assert rows['L']['variation'] == 'complete'
        assert rows['L']['reason'] is None

    def test_the_right_side_is_calculated_from_the_left_side_by_the_lr_formula(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a + 1;')]

        rows = run(rules, [decoded('L', '5'), row('R')])

        assert (rows['R']['value'], rows['R']['derivation']) == ('6', 'lr')

    def test_a_decimal_result_is_stored_in_the_format_of_a_float_parameter(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b / 4;')]
        infos = {'L': {'kind': 'float', 'min': '0', 'max': '100'}, 'R': INTEGER}

        rows = run(rules, [row('L'), decoded('R', '3')], infos)

        assert rows['L']['value'] == '0.75'

    def test_a_result_outside_the_type_leaves_the_value_unknown(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), decoded('R', '60')])

        assert rows['L']['value'] is None
        assert rows['L']['status'] == 'unknown'
        assert rows['L']['reason'] == 'no value'

    def test_a_row_without_type_information_gets_no_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), decoded('R', '5')], {'R': INTEGER})

        assert rows['L']['value'] is None

    def test_a_formula_that_throws_leaves_the_value_unknown(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b.x.y;')]

        rows = run(rules, [row('L'), decoded('R', '5')])

        assert rows['L']['value'] is None

    def test_a_rule_without_a_read_input_derives_nothing(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), row('R')])

        assert rows['L']['value'] is None and rows['R']['value'] is None

    def test_a_rule_whose_outputs_are_all_known_is_not_used(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]
        rows = [decoded('L', '7'), decoded('R', '5')]

        run(rules, rows)

        assert rows == [decoded('L', '7'), decoded('R', '5')]

    def test_an_input_the_formula_does_not_read_does_not_block_the_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')])

        assert (rows['L']['value'], rows['L']['variation']) == ('10', 'complete')

    def test_an_output_that_varies_with_an_unknown_input_gets_no_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b + c;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')])

        assert rows['L']['value'] is None

    def test_an_output_that_stays_constant_over_an_unknown_input_gets_its_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b + c * 0;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')], {'L': INTEGER, 'R': INTEGER, 'M': BINARY})

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'complete')

    def test_a_formula_that_throws_for_one_value_of_the_unknown_input_gets_no_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b + [c][3].x * 0;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')], {'L': INTEGER, 'R': INTEGER, 'M': BINARY})

        assert rows['L']['value'] is None

    def test_one_formula_can_give_several_outputs_of_which_only_the_constant_ones_count(self):
        rules = [rule('r1', [('a', 'L'), ('x', 'N')], [('b', 'R'), ('c', 'M')], rl='a = b * 2; x = b + c;')]
        infos = {'L': INTEGER, 'N': INTEGER, 'R': INTEGER, 'M': BINARY}

        rows = run(rules, [row('L'), row('N'), decoded('R', '5'), row('M')], infos)

        assert rows['L']['value'] == '10'
        assert rows['N']['value'] is None


class TestForwardEdges:
    def test_an_output_that_varies_with_an_unrelated_unknown_input_does_not_make_another_one_sampled(self):
        rules = [rule('r1', [('a', 'L'), ('x', 'N')], [('b', 'R'), ('c', 'M'), ('t', 'T')],
                      rl='a = b + c * 0; x = t;')]
        infos = {'L': INTEGER, 'N': INTEGER, 'R': INTEGER, 'M': BINARY, 'T': TEXT}

        rows = run(rules, [row('L'), row('N'), decoded('R', '5'), row('M'), row('T')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'complete')
        assert rows['N']['value'] is None

    def test_an_output_that_the_formula_never_assigns_gets_no_value_and_does_not_hurt_the_others(self):
        rules = [rule('r1', [('a', 'L'), ('x', 'N')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), row('N'), decoded('R', '5')])

        assert (rows['L']['value'], rows['N']['value']) == ('10', None)

    @pytest.mark.parametrize('info', [lambda: None, lambda: enum(1),
                                      lambda: {'kind': 'integer', 'min': '4', 'max': '4'}])
    def test_an_unrelated_unknown_input_may_lack_a_sample_range(self, info):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b * 2;')]
        infos = {'L': INTEGER, 'R': INTEGER} if info() is None else {'L': INTEGER, 'R': INTEGER, 'M': info()}

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('10', 'complete')

    def test_a_rule_none_of_whose_inputs_is_known_derives_nothing_even_from_a_constant_formula(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = 7;')]

        rows = run(rules, [row('L'), row('R')])

        assert rows['L']['value'] is None

    def test_a_parameter_name_that_is_no_variable_name_derives_nothing(self):
        rules = [rule('r1', [('a b', 'L')], [('b', 'R')], rl='a b = b * 2;')]

        rows = run(rules, [row('L'), decoded('R', '5')])

        assert rows['L']['value'] is None


class TestFallbackToTheOppositeFormula:
    def test_a_formula_with_an_invalid_result_is_replaced_by_the_inverted_opposite_one(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b + 100;', lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10')])

        assert (rows['L']['value'], rows['L']['derivation']) == ('5', 'inversion')

    def test_the_forward_formula_wins_over_the_inversion(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b + 1;', lr='b = a - 1;')]

        rows = run(rules, [row('L'), decoded('R', '10')])

        assert (rows['L']['value'], rows['L']['derivation']) == ('11', 'rl')


class TestInversion:
    def test_the_only_formula_is_inverted_by_trying_all_candidates(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10')])

        assert rows['L']['value'] == '5'
        assert rows['L']['derivation'] == 'inversion'
        assert rows['L']['calculations'] == ['r1']
        assert rows['L']['variation'] == 'complete'

    def test_the_right_side_is_found_by_inverting_the_rl_formula(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b + 3;')]

        rows = run(rules, [decoded('L', '10'), row('R')])

        assert (rows['R']['value'], rows['R']['derivation']) == ('7', 'inversion')

    def test_an_enum_is_inverted_over_its_options(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a * 10;')]
        infos = {'L': enum(5), 'R': INTEGER}

        rows = run(rules, [row('L'), decoded('R', '30')], infos)

        assert rows['L']['value'] == '3'

    def test_several_matching_candidates_give_no_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a % 2;')]

        rows = run(rules, [row('L'), decoded('R', '0')])

        assert rows['L']['value'] is None

    def test_no_matching_candidate_gives_no_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '7')])

        assert rows['L']['value'] is None

    def test_an_input_the_formula_ignores_cannot_be_found(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = 4;')]

        rows = run(rules, [row('L'), decoded('R', '4')])

        assert rows['L']['value'] is None

    def test_an_input_without_a_finite_domain_cannot_be_found(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10')], {'L': TEXT, 'R': INTEGER})

        assert rows['L']['value'] is None

    def test_a_candidate_that_makes_the_formula_throw_does_not_count(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a == 4 ? a.x.y : a;')]

        rows = run(rules, [row('L'), decoded('R', '4')])

        assert rows['L']['value'] is None

    def test_a_missing_input_that_shares_an_output_with_another_unknown_one_is_not_inverted(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a + c;')]
        infos = {'L': INTEGER, 'M': BINARY, 'R': INTEGER}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10')], infos)

        assert rows['L']['value'] is None

    def test_another_unknown_input_that_the_outputs_do_not_read_does_not_stop_the_inversion(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2;')]
        infos = {'L': INTEGER, 'M': BINARY, 'R': INTEGER}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'complete')

    def test_an_unknown_input_that_the_formula_reads_without_an_effect_leaves_the_value_sampled(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2 + c * 0;')]
        infos = {'L': INTEGER, 'M': BINARY, 'R': INTEGER}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'sampled')

    def test_an_unknown_input_that_no_output_reads_does_not_make_the_inversion_sampled(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2;')]
        infos = {'L': INTEGER, 'M': TEXT, 'R': INTEGER}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'complete')

    def test_an_unknown_input_that_only_another_read_output_reads_does_not_make_the_inversion_sampled(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R'), ('d', 'D')], lr='b = a * 2; d = c + 1;')]
        infos = {'L': INTEGER, 'M': TEXT, 'R': INTEGER, 'D': INTEGER}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10'), decoded('D', '4')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'complete')

    @pytest.mark.parametrize('info', [lambda: None, lambda: enum(1)])
    def test_an_unrelated_unknown_input_may_lack_a_sample_range_in_an_inversion(self, info):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2;')]
        infos = {'L': INTEGER, 'R': INTEGER} if info() is None else {'L': INTEGER, 'R': INTEGER, 'M': info()}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10')], infos)

        assert rows['L']['value'] == '5'

    def test_an_unknown_input_with_one_possible_value_does_not_stop_the_inversion(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2 + c;')]
        infos = {'L': INTEGER, 'M': enum(1), 'R': INTEGER}

        rows = run(rules, [row('L'), row('M', memory_backed=True), decoded('R', '10')], infos)

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'sampled')

    def test_a_read_value_that_the_formula_does_not_calculate_does_not_stop_the_inversion(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('d', 'D')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10'), decoded('D', '4')])

        assert rows['L']['value'] == '5'

    def test_every_missing_input_that_the_formula_reaches_is_found(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R'), ('d', 'D')], lr='b = a * 2; d = c + 1;')]

        infos = {key: INTEGER for key in 'LMRD'}

        rows = run(rules, [row('L'), row('M'), decoded('R', '10'), decoded('D', '4')], infos)

        assert (rows['L']['value'], rows['M']['value']) == ('5', '3')

    def test_a_missing_input_that_the_formula_does_not_read_does_not_stop_the_other_one(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), row('M'), decoded('R', '10')])

        assert (rows['L']['value'], rows['M']['value']) == ('5', None)

    def test_a_missing_input_without_type_information_cannot_be_found(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10')], {'R': INTEGER})

        assert rows['L']['value'] is None

    def test_a_read_value_without_type_information_cannot_confirm_a_candidate(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10')], {'L': INTEGER})

        assert rows['L']['value'] is None

    def test_a_known_input_next_to_the_missing_one_is_used_as_a_fixed_value(self):
        rules = [rule('r1', [('a', 'L'), ('c', 'M')], [('b', 'R')], lr='b = a * 2 + c;')]

        rows = run(rules, [row('L'), decoded('M', '4'), decoded('R', '10')])

        assert rows['L']['value'] == '3'

    def test_several_read_outputs_must_all_match_the_candidate(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], lr='b = a * 2; c = a + 1;')]

        right = run(rules, [row('L'), decoded('R', '10'), decoded('M', '6')])
        wrong = run(rules, [row('L'), decoded('R', '10'), decoded('M', '7')])

        assert right['L']['value'] == '5'
        assert wrong['L']['value'] is None

    def test_a_formula_the_text_analysis_cannot_read_is_still_inverted(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = [a][0] * 2;')]

        rows = run(rules, [row('L'), decoded('R', '10')])

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'sampled')

    def test_the_inverted_value_of_a_non_integer_candidate_result_is_compared_by_number(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], lr='b = a / 2;')]
        infos = {'L': INTEGER, 'R': {'kind': 'float', 'min': '0', 'max': '100'}}

        rows = run(rules, [row('L'), decoded('R', '2.5')], infos)

        assert rows['L']['value'] == '5'


class TestTargets:
    @pytest.mark.parametrize('flag', ['memory_backed', 'fixed_selector', 'evidence_conflict'])
    def test_a_row_with_this_flag_is_never_filled(self, flag):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L', **{flag: True}), decoded('R', '5')])

        assert rows['L']['value'] is None
        assert rows['L']['status'] == 'unknown'
        assert rows['L']['reason'] == 'no value'

    @pytest.mark.parametrize('flag', ['memory_backed', 'fixed_selector', 'evidence_conflict'])
    def test_a_row_with_this_flag_set_to_false_is_filled(self, flag):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L', **{flag: False}), decoded('R', '5')])

        assert rows['L']['value'] == '10'

    def test_a_decoded_row_is_never_replaced(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]
        original = decoded('L', '7')
        original['source'] = 'device'

        rows = run(rules, [dict(original), decoded('R', '5')])

        assert rows['L'] == original

    def test_a_decoded_row_is_no_conflict_even_when_the_rules_disagree_with_it(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;'),
                 rule('r2', [('a', 'L')], [('b', 'M')], rl='a = b * 3;')]

        rows = run(rules, [decoded('L', '1'), decoded('R', '5'), decoded('M', '5')])

        assert rows['L']['value'] == '1' and rows['L']['reason'] == 'no value'

    def test_rows_that_no_rule_names_stay_as_they_are(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b * 2;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('N')])

        assert rows['N'] == row('N')

    def test_without_rules_nothing_changes(self):
        rows = [row('L'), decoded('R', '5')]

        run([], rows)

        assert rows == [row('L'), decoded('R', '5')]


class TestConflicts:
    def test_two_rules_with_different_results_leave_the_value_unknown_with_a_translated_reason(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b;'),
                 rule('r2', [('a', 'L')], [('b', 'M')], rl='a = b;')]

        rows = run(rules, [row('L'), decoded('R', '1'), decoded('M', '2')])

        assert rows['L']['value'] is None
        assert rows['L']['status'] == 'unknown'
        assert translated(rows['L']['reason'])

    def test_a_conflict_also_clears_the_values_that_depend_on_it(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b;'),
                 rule('r2', [('a', 'L')], [('b', 'M')], rl='a = b;'),
                 rule('r3', [('a', 'N')], [('b', 'L')], rl='a = b + 1;')]

        rows = run(rules, [row('L'), row('N'), decoded('R', '1'), decoded('M', '2')])

        assert rows['L']['value'] is None
        assert rows['N']['value'] is None
        assert rows['N']['reason'] == 'no value'

    def test_a_conflict_does_not_stop_the_derivation_of_the_values_after_it(self):
        rules = [rule('r1', [('a', 'L')], [('x', 'X')], lr='x = a;'),
                 rule('r2', [('a', 'M')], [('x', 'X')], lr='x = a + 1;'),
                 rule('r3', [('a', 'L')], [('y', 'Y')], lr='y = a;')]

        infos = {key: INTEGER for key in 'LMXY'}

        rows = run(rules, [decoded('L', '5'), decoded('M', '5'), row('X'), row('Y')], infos)

        assert rows['X']['value'] is None and translated(rows['X']['reason'])
        assert (rows['Y']['value'], rows['Y']['derivation']) == ('5', 'lr')

    def test_two_rules_with_the_same_result_confirm_each_other(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b;'),
                 rule('r2', [('a', 'L')], [('b', 'M')], rl='a = b;')]

        rows = run(rules, [row('L'), decoded('R', '4'), decoded('M', '4')])

        assert rows['L']['value'] == '4'
        assert rows['L']['calculations'] == ['r1', 'r2']

    def test_two_results_that_differ_only_in_notation_are_still_one_value(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b;'),
                 rule('r2', [('a', 'L')], [('b', 'M')], rl='a = b + 0.5 - 0.5;')]

        rows = run(rules, [row('L'), decoded('R', '4'), decoded('M', '4')])

        assert rows['L']['value'] == '4'

    @pytest.mark.parametrize('first, second, expected', [
        ('rl', 'inversion', 'rl'), ('inversion', 'rl', 'rl'), ('lr', 'inversion', 'lr'),
        ('inversion', 'lr', 'lr'), ('rl', 'lr', 'rl'), ('lr', 'rl', 'rl'),
    ])
    def test_the_best_way_of_derivation_is_the_evidence_when_rules_agree(self, first, second, expected):
        ways = {
            'rl': rule('ra', [('a', 'L')], [('b', 'R')], rl='a = b + 1;'),
            'lr': rule('rb', [('a', 'M')], [('b', 'L')], lr='b = a - 1;'),
            'inversion': rule('rc', [('a', 'L')], [('b', 'N')], lr='b = a * 2;'),
        }
        # All three ways point at L = 5: R + 1, M - 1 and the inversion of N = L * 2.
        values = {'R': '4', 'M': '6', 'N': '10'}
        chosen = [ways[first], ways[second]]
        used = {key for c in chosen for _, key in c.left + c.right} - {'L'}
        rows = [row('L')] + [decoded(key, values[key]) for key in values if key in used]

        derived = run(chosen, rows, {'L': INTEGER, 'R': INTEGER, 'M': INTEGER, 'N': INTEGER})

        assert derived['L']['value'] == '5'
        assert derived['L']['derivation'] == expected


class TestChains:
    def test_a_derived_value_feeds_the_next_rule(self):
        rules = [rule('r1', [('m', 'M')], [('r', 'R')], rl='m = r + 1;'),
                 rule('r2', [('l', 'L')], [('m', 'M')], rl='l = m * 2;')]

        rows = run(rules, [row('L'), row('M'), decoded('R', '3')])

        assert (rows['M']['value'], rows['M']['derivation']) == ('4', 'rl')
        assert 'r1' in rows['M']['calculations']
        assert (rows['L']['value'], rows['L']['calculations']) == ('8', ['r2'])

    def test_the_order_of_the_rules_does_not_matter(self):
        rules = [rule('r2', [('l', 'L')], [('m', 'M')], rl='l = m * 2;'),
                 rule('r1', [('m', 'M')], [('r', 'R')], rl='m = r + 1;')]

        rows = run(rules, [row('L'), row('M'), decoded('R', '3')])

        assert rows['L']['value'] == '8'

    def test_a_chain_of_63_rules_settles(self):
        keys = [f'K{i}' for i in range(MAX_ROUNDS)]
        rules = [rule(f'r{i}', [('a', keys[i])], [('b', keys[i - 1])], rl='a = b;') for i in range(1, MAX_ROUNDS)]
        rows = [decoded(keys[0], '7')] + [row(key) for key in keys[1:]]

        derived = run(rules, rows, {key: INTEGER for key in keys})

        assert derived[keys[-1]]['value'] == '7'

    def test_a_chain_that_needs_more_than_the_round_limit_gives_no_evidence_at_all(self):
        keys = [f'K{i}' for i in range(MAX_ROUNDS + 1)]
        rules = [rule(f'r{i}', [('a', keys[i])], [('b', keys[i - 1])], rl='a = b;') for i in range(1, MAX_ROUNDS + 1)]
        rows = [decoded(keys[0], '7')] + [row(key) for key in keys[1:]]

        derived = run(rules, rows, {key: INTEGER for key in keys})

        assert all(derived[key]['value'] is None for key in keys[1:])
        assert derived[keys[1]]['status'] == 'unknown'

    def test_a_cycle_of_rules_does_not_invent_values(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b + 1;'),
                 rule('r2', [('a', 'R')], [('b', 'L')], rl='a = b + 1;')]

        rows = run(rules, [row('L'), row('R')])

        assert rows['L']['value'] is None and rows['R']['value'] is None


class TestEvidenceThatShiftsWhileTheChainSettles:
    def test_a_value_that_changes_once_an_input_becomes_known_is_recomputed_in_its_dependants(self):
        """K is 0 while X is unknown (the samples miss X = 7) and 1 once X is derived two rounds later."""
        big = {'kind': 'integer', 'min': '0', 'max': '5000'}
        rules = [rule('rw', [('p', 'P')], [('y', 'Y')], lr='y = p;'),
                 rule('rx', [('y', 'Y')], [('x', 'X')], lr='x = y;'),
                 rule('rk', [('x', 'X'), ('p', 'P')], [('k', 'K')], lr='k = p * 0 + (x == 7 ? 1 : 0);'),
                 rule('rz', [('k', 'K')], [('z', 'Z')], lr='z = k;')]
        rows = [decoded('P', '7'), row('Y'), row('X'), row('K'), row('Z')]

        derived = run(rules, rows, {'P': INTEGER, 'Y': INTEGER, 'X': big, 'K': big, 'Z': big})

        assert [derived[key]['value'] for key in 'XKZ'] == ['7', '1', '1']


class TestVariationFlag:
    def test_an_unknown_input_with_a_finite_domain_gives_a_complete_variation(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b + c * 0;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')], {'L': INTEGER, 'R': INTEGER, 'M': enum(3)})

        assert rows['L']['variation'] == 'complete'

    @pytest.mark.parametrize('info', [lambda: dict(TEXT), lambda: {'kind': 'integer', 'min': '0', 'max': '5000'}, dict])
    def test_an_unknown_input_without_a_finite_domain_gives_a_sampled_variation(self, info):
        rules = [rule('r1', [('a', 'L')], [('b', 'R'), ('c', 'M')], rl='a = b + c * 0;')]

        rows = run(rules, [row('L'), decoded('R', '5'), row('M')], {'L': INTEGER, 'R': INTEGER, 'M': info()})

        assert (rows['L']['value'], rows['L']['variation']) == ('5', 'sampled')

    def test_a_value_derived_from_a_sampled_one_stays_sampled(self):
        rules = [rule('r1', [('m', 'M')], [('r', 'R'), ('c', 'N')], rl='m = r + c * 0;'),
                 rule('r2', [('l', 'L')], [('m', 'M')], rl='l = m * 2;')]
        infos = {'L': INTEGER, 'M': INTEGER, 'R': INTEGER, 'N': TEXT}

        rows = run(rules, [row('L'), row('M'), decoded('R', '3'), row('N')], infos)

        assert (rows['M']['variation'], rows['L']['variation']) == ('sampled', 'sampled')
        assert rows['L']['value'] == '6'

    def test_a_value_derived_from_a_complete_one_stays_complete(self):
        rules = [rule('r1', [('m', 'M')], [('r', 'R'), ('c', 'N')], rl='m = r + c * 0;'),
                 rule('r2', [('l', 'L')], [('m', 'M')], rl='l = m * 2;')]
        infos = {'L': INTEGER, 'M': INTEGER, 'R': INTEGER, 'N': BINARY}

        rows = run(rules, [row('L'), row('M'), decoded('R', '3'), row('N')], infos)

        assert (rows['M']['variation'], rows['L']['variation']) == ('complete', 'complete')

    def test_a_sampled_confirmation_does_not_spoil_a_complete_one(self):
        rules = [rule('r1', [('a', 'L')], [('b', 'R')], rl='a = b;'),
                 rule('r2', [('a', 'L')], [('b', 'M'), ('c', 'N')], rl='a = b + c * 0;')]
        infos = {'L': INTEGER, 'R': INTEGER, 'M': INTEGER, 'N': TEXT}

        rows = run(rules, [row('L'), decoded('R', '4'), decoded('M', '4'), row('N')], infos)

        assert rows['L']['variation'] == 'complete'


class TestVariationFlagOfLateEvidence:
    @staticmethod
    def product():
        """K is complete while I is unknown. Once I is derived from a sampled value, K and Z lose that proof."""
        rules = [rule('rq', [('p', 'P')], [('q', 'Q')], lr='q = p;'),
                 rule('ri', [('q', 'Q'), ('w', 'W')], [('i', 'I')], lr='i = q + w * 0;'),
                 rule('rk', [('p', 'P'), ('i', 'I')], [('k', 'K')], lr='k = p + i * 0;'),
                 rule('rz', [('k', 'K')], [('z', 'Z')], lr='z = k * 0 + 5;')]
        rows = [decoded('P', '5'), row('Q'), row('I'), row('K'), row('Z'), row('W', memory_backed=True)]
        infos = {key: INTEGER for key in 'PQIKZ'}

        return run(rules, rows, {**infos, 'W': TEXT})

    def test_a_value_that_depends_on_a_later_sampled_input_is_sampled(self):
        rows = self.product()

        assert [(rows[key]['value'], rows[key]['variation']) for key in 'QIK'] == [
            ('5', 'complete'), ('5', 'sampled'), ('5', 'sampled')]

    def test_a_value_derived_from_it_in_between_is_sampled_too(self):
        assert self.product()['Z']['variation'] == 'sampled'


class TestInteractionOfUnknownInputs:
    @staticmethod
    def product(infos):
        rules = [rule('r1', [('a', 'L')], [('d', 'R'), ('b', 'M'), ('c', 'N')], rl='a = d + b * c;')]
        return run(rules, [row('L'), decoded('R', '1'), row('M'), row('N')], {'L': INTEGER, 'R': INTEGER, **infos})

    def test_an_interaction_of_two_finite_inputs_is_found_by_their_combinations(self):
        rows = self.product({'M': BINARY, 'N': BINARY})

        assert rows['L']['value'] is None

    def test_two_inputs_without_type_information_stay_unseen_and_the_value_sampled(self):
        rows = self.product({})

        assert (rows['L']['value'], rows['L']['variation']) == ('1', 'sampled')

    def test_an_interaction_of_two_sampled_inputs_stays_unseen_and_the_value_sampled(self):
        rows = self.product({'M': TEXT, 'N': TEXT})

        assert (rows['L']['value'], rows['L']['variation']) == ('1', 'sampled')

    def test_two_finite_inputs_that_never_interact_give_a_complete_value(self):
        rules = [rule('r1', [('a', 'L')], [('d', 'R'), ('b', 'M'), ('c', 'N')], rl='a = d + b * c * 0;')]

        rows = run(rules, [row('L'), decoded('R', '1'), row('M'), row('N')],
                   {'L': INTEGER, 'R': INTEGER, 'M': BINARY, 'N': BINARY})

        assert (rows['L']['value'], rows['L']['variation']) == ('1', 'complete')

    def test_a_formula_without_a_readable_text_with_two_unknown_inputs_stays_sampled(self):
        rules = [rule('r1', [('a', 'L')], [('d', 'R'), ('b', 'M'), ('c', 'N')], rl='a = d + [b][0] * [c][0] * 0;')]

        rows = run(rules, [row('L'), decoded('R', '1'), row('M'), row('N')],
                   {'L': INTEGER, 'R': INTEGER, 'M': BINARY, 'N': BINARY})

        assert (rows['L']['value'], rows['L']['variation']) == ('1', 'sampled')

    def test_a_formula_without_a_readable_text_with_one_unknown_input_is_complete(self):
        rules = [rule('r1', [('a', 'L')], [('d', 'R'), ('b', 'M')], rl='a = d + [b][0] * 0;')]

        rows = run(rules, [row('L'), decoded('R', '1'), row('M')],
                   {'L': INTEGER, 'R': INTEGER, 'M': BINARY})

        assert (rows['L']['value'], rows['L']['variation']) == ('1', 'complete')

    def test_an_interaction_run_that_throws_for_a_combination_gives_no_value(self):
        rules = [rule('r1', [('a', 'L')], [('d', 'R'), ('b', 'M'), ('c', 'N')],
                      rl='if (b == 1 && c == 1) { a = missing; } else { a = d; }')]

        rows = run(rules, [row('L'), decoded('R', '1'), row('M'), row('N')],
                   {'L': INTEGER, 'R': INTEGER, 'M': BINARY, 'N': BINARY})

        assert rows['L']['value'] is None


class TestInteractionsDirectly:
    def test_a_two_input_output_that_varies_only_in_the_combination_is_refused(self):
        varied = [('b', 'M'), ('c', 'N')]
        base = {'d': 1, 'b': 0, 'c': 0}

        proof = derivation._interactions('a = d + b * c;', base, varied, ['a'], {'M': BINARY, 'N': BINARY}, True)

        assert proof == {'a': None}

    def test_an_output_reading_no_varied_input_needs_no_variation(self):
        proof = derivation._interactions('a = d;', {'d': 1, 'b': 0}, [('b', 'M')], ['a'], {'M': TEXT}, False)

        assert proof == {'a': True}

    def test_an_output_reading_one_sampled_input_is_only_sampled(self):
        proof = derivation._interactions('a = b * 0;', {'b': 0}, [('b', 'M')], ['a'], {'M': TEXT}, False)

        assert proof == {'a': False}

    def test_an_output_reading_one_input_with_a_complete_variation_is_proven(self):
        proof = derivation._interactions('a = b * 0;', {'b': 0}, [('b', 'M')], ['a'], {'M': BINARY}, True)

        assert proof == {'a': True}

    def test_an_output_reading_one_finite_input_is_not_proven_while_another_varied_input_is_only_sampled(self):
        varied = [('b', 'M'), ('c', 'N')]
        infos = {'M': BINARY, 'N': TEXT}

        proof = derivation._interactions('a = b * 0; x = c * 0;', {'b': 0, 'c': 0}, varied, ['a', 'x'], infos, False)

        assert proof == {'a': False, 'x': False}

    def test_a_group_that_cannot_be_combined_does_not_stop_the_next_group(self):
        varied = [('b', 'M'), ('c', 'N'), ('d', 'O'), ('e', 'P')]
        infos = {'M': BINARY, 'N': TEXT, 'O': BINARY, 'P': BINARY}
        base = {'b': 0, 'c': 0, 'd': 0, 'e': 0}

        proof = derivation._interactions('a = b * c * 0; x = d * e * 0;', base, varied, ['a', 'x'], infos, False)

        assert proof == {'a': False, 'x': True}

    @pytest.mark.parametrize(('sizes', 'expected'), [((128, 128), True), ((5, 3277), False)])
    def test_the_combinations_of_two_inputs_may_fill_the_variation_bound_but_not_exceed_it(self, sizes, expected):
        varied = [('b', 'M'), ('c', 'N')]
        infos = {key: {'kind': 'integer', 'min': '0', 'max': str(size - 1)} for key, size in zip('MN', sizes)}

        proof = derivation._interactions('a = b * c * 0;', {'b': 0, 'c': 0}, varied, ['a'], infos, True)

        assert proof == {'a': expected}
