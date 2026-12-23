"""Explicit download options: which load selectors a caller may fix and how they are described."""
import pytest

from configuration.activation_xml import APP, choose, memory, otherwise, parameter, reference, rid, rr, static_of, when
from configuration.conftest import refused
from downloads.plan_products import plan_app, procedure
from knxplain.downloads.policy import describe_selector_policy, selector_fields, validate_selector_policy

BOUNDED = 'Download options must be a bounded mapping.'
INVALID = 'Invalid download option or memory-bound parameter.'
NOT_ACTIVE = 'The download option is not provably active.'
ENUM, FIXED, MEMORY, INTEGER, UNCHOSEN, NESTED = 1, 2, 3, 4, 5, 6


def product(chosen=(ENUM, FIXED, MEMORY, INTEGER), tag='choose', attribute='ParamRefId', dynamic=None, texts=None):
    """Selector parameters 1 to 6: an enumeration, a TypeNone, a memory backed one, an integer, an enumeration that
    no load procedure chooses on and an enumeration inside a `choose` of the main dynamic."""
    texts = texts or {}
    static = static_of(
        ['E', 'None', 'R12'],
        [parameter(ENUM, 'E', **texts.get('parameter', {})), parameter(FIXED, 'None'),
         parameter(MEMORY, 'E', inner=memory(0)), parameter(INTEGER, 'R12'), parameter(UNCHOSEN, 'E'),
         parameter(NESTED, 'E')],
        [reference(n) if n not in texts.get('reference', {}) else
         f'<ParameterRef Id="{rid(n)}" RefId="{APP}_P-{n}" Text="{texts["reference"][n]}"/>' for n in range(1, 7)])
    branches = ''.join(f'<{tag} {attribute}="{rid(n)}">{when("0")}{otherwise()}</{tag}>' for n in chosen)
    inside = choose(ENUM, when('0', rr(NESTED)))
    visible = dynamic if dynamic is not None else rr(ENUM) + rr(FIXED) + rr(MEMORY) + rr(INTEGER) + rr(UNCHOSEN)
    return plan_app(procedure(branches), static=static, dynamic=visible + inside)


class TestSelectorFields:
    def test_only_enumerations_without_memory_that_a_choose_uses_are_selectors(self):
        fields = selector_fields(product())

        assert set(fields) == {rid(ENUM)}
        assert [o['value'] for o in fields[rid(ENUM)]['info']['options']] == ['0', '1', '2']

    def test_a_product_without_a_choose_has_no_selector(self):
        assert selector_fields(product(chosen=())) == {}

    def test_a_product_without_load_procedures_has_no_selector(self):
        app = plan_app(static=static_of(['E'], [parameter(ENUM)], [reference(ENUM)]), dynamic=rr(ENUM))

        assert selector_fields(app) == {}

    def test_a_capital_choose_counts_as_a_choose_of_the_load_procedure(self):
        assert set(selector_fields(product(tag='Choose'))) == {rid(ENUM)}

    def test_a_choose_may_name_its_parameter_reference_by_the_old_attribute(self):
        assert set(selector_fields(product(attribute='RefId'))) == {rid(ENUM)}

    def test_each_selector_the_load_procedure_chooses_on_is_listed(self):
        app = product(chosen=(ENUM, UNCHOSEN))

        assert set(selector_fields(app)) == {rid(ENUM), rid(UNCHOSEN)}

    def test_the_scopes_of_the_caller_are_used_instead_of_the_product(self):
        assert selector_fields(product(), []) == {}

    def test_the_scopes_of_the_product_are_the_default(self):
        from knxplain.configuration.parameter_context import contexts
        app = product()

        assert selector_fields(app, contexts(app)).keys() == selector_fields(app).keys()


class TestValidateSelectorPolicy:
    def test_an_empty_policy_returns_a_copy_of_the_known_values(self):
        known = {rid(ENUM): '1'}

        values, states = validate_selector_policy(product(), {}, known)

        assert (values, states) == ({rid(ENUM): '1'}, {})
        assert values is not known

    def test_the_policy_value_is_added_to_the_known_values_and_wins_over_them(self):
        known = {rid(ENUM): '1', 'other': '7'}

        values, states = validate_selector_policy(product(), {rid(ENUM): '2'}, known)

        assert values == {rid(ENUM): '2', 'other': '7'}
        assert states[rid(ENUM)]['active'] is True
        assert known == {rid(ENUM): '1', 'other': '7'}

    def test_the_policy_of_a_selector_that_is_active_passes(self):
        values, _ = validate_selector_policy(product(chosen=(ENUM, UNCHOSEN)), {rid(ENUM): '0', rid(UNCHOSEN): '1'}, {})

        assert values == {rid(ENUM): '0', rid(UNCHOSEN): '1'}

    @pytest.mark.parametrize('policy', [list, lambda: None, lambda: 'x', lambda: ((rid(ENUM), '0'),), set])
    def test_a_policy_that_is_no_mapping_is_refused(self, policy):
        with refused() as caught:
            validate_selector_policy(product(), policy(), {})

        assert caught.value.args[0].source == BOUNDED

    def test_a_policy_of_64_entries_is_still_a_mapping_within_the_bound(self):
        with refused() as caught:
            validate_selector_policy(product(), {f'k{i}': '0' for i in range(64)}, {})

        assert caught.value.args[0].source == INVALID

    def test_a_policy_of_65_entries_is_refused_as_too_big(self):
        with refused() as caught:
            validate_selector_policy(product(), {f'k{i}': '0' for i in range(65)}, {})

        assert caught.value.args[0].source == BOUNDED

    @pytest.mark.parametrize('key', [rid(FIXED), rid(MEMORY), rid(INTEGER), rid(UNCHOSEN), 'unknown'])
    def test_a_parameter_that_is_no_selector_is_refused(self, key):
        with refused() as caught:
            validate_selector_policy(product(), {key: '0'}, {})

        assert caught.value.args[0].source == INVALID

    @pytest.mark.parametrize('value', ['3', '', 'a', 0, 1, None, True, b'0'])
    def test_a_value_that_is_no_option_of_the_selector_is_refused(self, value):
        with refused() as caught:
            validate_selector_policy(product(), {rid(ENUM): value}, {})

        assert caught.value.args[0].source == INVALID

    def test_a_valid_selector_next_to_an_invalid_one_is_refused(self):
        with refused() as caught:
            validate_selector_policy(product(), {rid(ENUM): '0', rid(FIXED): '0'}, {})

        assert caught.value.args[0].source == INVALID

    def test_a_selector_the_dynamic_part_never_shows_is_refused_as_not_active(self):
        app = product(chosen=(ENUM, UNCHOSEN), dynamic=rr(ENUM))

        with refused() as caught:
            validate_selector_policy(app, {rid(UNCHOSEN): '0'}, {})

        assert caught.value.args[0].source == NOT_ACTIVE

    def test_one_active_and_one_inactive_selector_are_refused_as_not_active(self):
        app = product(chosen=(ENUM, UNCHOSEN), dynamic=rr(ENUM))

        with refused() as caught:
            validate_selector_policy(app, {rid(ENUM): '0', rid(UNCHOSEN): '0'}, {})

        assert caught.value.args[0].source == NOT_ACTIVE

    def test_a_selector_that_depends_on_an_unknown_value_is_not_provably_active(self):
        app = product(chosen=(ENUM, NESTED))

        with refused() as caught:
            validate_selector_policy(app, {rid(NESTED): '0'}, {})

        assert caught.value.args[0].source == NOT_ACTIVE

    def test_a_selector_that_depends_on_a_known_value_is_active(self):
        app = product(chosen=(ENUM, NESTED))

        values, states = validate_selector_policy(app, {rid(NESTED): '0'}, {rid(ENUM): '0'})

        assert values == {rid(NESTED): '0', rid(ENUM): '0'}
        assert states[rid(NESTED)]['active'] is True

    def test_a_selector_in_a_branch_that_the_known_value_does_not_select_is_refused(self):
        app = product(chosen=(ENUM, NESTED))

        with refused() as caught:
            validate_selector_policy(app, {rid(NESTED): '0'}, {rid(ENUM): '1'})

        assert caught.value.args[0].source == NOT_ACTIVE


class TestDescribeSelectorPolicy:
    def test_every_selector_is_described_with_its_options_and_the_policy_value(self):
        described = describe_selector_policy(product(chosen=(ENUM, UNCHOSEN)), {rid(ENUM): '1'}, {})

        assert [d['id'] for d in described] == [rid(ENUM), rid(UNCHOSEN)]
        first, second = described
        assert first['value'] == '1'
        assert second['value'] is None
        assert [o['value'] for o in first['options']] == ['0', '1', '2']
        assert first['source'] == 'explicit_download_policy'
        assert first['device_value_reconstructed'] is False
        assert second['device_value_reconstructed'] is False

    def test_a_selector_without_a_policy_value_is_listed_for_the_user_to_choose(self):
        described = describe_selector_policy(product(), {}, {})

        assert [(d['id'], d['value']) for d in described] == [(rid(ENUM), None)]

    def test_the_text_of_the_reference_comes_first(self):
        texts = {'reference': {ENUM: 'Reference text'}, 'parameter': {'Text': 'Parameter text', 'Name': 'Name'}}

        assert describe_selector_policy(product(texts=texts), {}, {})[0]['text'] == 'Reference text'

    def test_the_text_of_the_parameter_comes_second(self):
        texts = {'parameter': {'Text': 'Parameter text', 'Name': 'Name'}}

        assert describe_selector_policy(product(texts=texts), {}, {})[0]['text'] == 'Parameter text'

    def test_the_name_of_the_parameter_comes_third(self):
        texts = {'parameter': {'Name': 'Name'}}

        assert describe_selector_policy(product(texts=texts), {}, {})[0]['text'] == 'Name'

    def test_the_id_is_the_last_resort_for_the_text(self):
        assert describe_selector_policy(product(), {}, {})[0]['text'] == rid(ENUM)

    def test_an_invalid_policy_is_refused_before_anything_is_described(self):
        with refused() as caught:
            describe_selector_policy(product(), {rid(FIXED): '0'}, {})

        assert caught.value.args[0].source == INVALID

    def test_a_policy_that_is_not_active_is_refused(self):
        app = product(chosen=(ENUM, UNCHOSEN), dynamic=rr(ENUM))

        with refused() as caught:
            describe_selector_policy(app, {rid(UNCHOSEN): '0'}, {})

        assert caught.value.args[0].source == NOT_ACTIVE

    def test_the_known_values_take_part_in_the_check(self):
        app = product(chosen=(ENUM, NESTED))

        described = describe_selector_policy(app, {rid(NESTED): '0'}, {rid(ENUM): '0'})

        assert {d['id'] for d in described} == {rid(ENUM), rid(NESTED)}
