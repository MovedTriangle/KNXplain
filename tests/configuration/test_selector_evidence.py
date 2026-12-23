"""Storage-free selectors: which have no device effect, which the device proves, and how proofs enter the rows."""
import pytest

from configuration.activation_xml import (
    MD, MODULE, assign, block, choose, instance, memory, module_definition, module_ref, obj, otherwise, parameter,
    reference, rid, rr, static_of, type_xml, when, with_modules,
)
from configuration.conftest import APP, make_app, translated
from knxplain.configuration.activation_resolution import Activation
from knxplain.configuration.selector_evidence import (
    conflict_reason, enter_evidence, merge_proven, read_values, selectors_from_objects,
    selectors_without_device_effect,
)


def refs(*numbers):
    return frozenset(rid(n) for n in numbers)


def selector_app(plain=(), stored=(), dynamic='', calculations='', load='', **parts):
    """Enum parameters without memory (`plain`) and with memory (`stored`, one byte each), the dynamic part, the
    ParameterCalculations and the LoadProcedures."""
    parameters = [parameter(n) for n in plain] + [parameter(n, inner=memory(offset)) for offset, n in enumerate(stored)]
    references = [reference(n) for n in (*plain, *stored)]
    static = static_of(['E'], parameters, references) + calculations + load
    return make_app(objects=[1], static=static, dynamic=dynamic, **parts)


def rule(left, right, lr=None, rl=None, name='C-1'):
    """A ParameterCalculation; `left` and `right` map an alias to a parameter number."""
    def side(tag, aliases):
        return f'<{tag}>' + ''.join(f'<ParameterRefRef RefId="{rid(n)}" AliasName="{a}"/>'
                                    for a, n in aliases.items()) + f'</{tag}>'
    formulas = ''.join(f'<{tag}>{text}</{tag}>' for tag, text in (('LRTransformation', lr), ('RLTransformation', rl))
                       if text is not None)
    return (f'<ParameterCalculation Id="{APP}_{name}">{side("LParameters", left)}{side("RParameters", right)}'
            f'{formulas}</ParameterCalculation>')


def calculations(*rules):
    return f'<ParameterCalculations>{"".join(rules)}</ParameterCalculations>'


def downloads(number):
    """A LoadProcedures element that chooses on the parameter reference `number`."""
    return f'<LoadProcedures><choose ParamRefId="{rid(number)}"><when test="0"/></choose></LoadProcedures>'


UNREADABLE = 'b = a[0];'


def in_module(number, branches):
    """A choose on parameter `number` of the module definition."""
    return f'<choose ParamRefId="{MD}_R-{number}">{branches}</choose>'


def in_module_ref(number):
    return f'<ParameterRefRef RefId="{MD}_R-{number}"/>'


def module_app(dynamic):
    """An application with one module instance whose definition holds two enum parameters and `dynamic`."""
    parameters = ''.join(f'<Parameter Id="{MD}_P-{n}" ParameterType="{APP}_PT-E"/>' for n in (1, 2))
    references = ''.join(f'<ParameterRef Id="{MD}_R-{n}" RefId="{MD}_P-{n}"/>' for n in (1, 2))
    definition = module_definition(static=f'<Parameters>{parameters}</Parameters><ParameterRefs>{references}'
                                          f'</ParameterRefs>', dynamic=dynamic)
    return with_modules(definition, static=type_xml('E'), dynamic=module_ref())


class TestBranchesWithoutDeviceEffect:
    """A selector that only controls the user interface: none of its branches reaches device data."""

    def test_branches_with_only_user_interface_content_have_no_effect(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2))))

        result = selectors_without_device_effect(app)

        assert isinstance(result, frozenset)
        assert result == refs(1)

    def test_app_without_choose_has_no_selectors(self):
        app = selector_app(plain=(1,), dynamic=rr(1))

        assert selectors_without_device_effect(app) == frozenset()

    def test_branch_deep_in_the_choose_counts(self):
        app = selector_app(plain=(1,), dynamic=choose(1, when('1', block(block(obj(1))))))

        assert selectors_without_device_effect(app) == frozenset()

    @pytest.mark.parametrize('build', [
        pytest.param(lambda: selector_app(plain=(1,), dynamic=choose(1, when('1', obj(1)))), id='group object'),
        pytest.param(lambda: selector_app(plain=(1, 2), dynamic=choose(1, when('1', assign(2, value='1')))),
                     id='assign'),
        pytest.param(lambda: selector_app(plain=(1,), stored=(2,), dynamic=choose(1, when('1', rr(2)))),
                     id='memory parameter'),
        pytest.param(lambda: selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2))), load=downloads(2)),
                     id='download selector'),
        pytest.param(lambda: with_modules(module_definition(), static=static_of(['E'], [parameter(1)],
                                                                                [reference(1)]),
                                          dynamic=choose(1, when('1', module_ref()))), id='module'),
    ])
    def test_branch_that_reaches_device_data_gives_an_effect(self, build):
        app = build()

        assert selectors_without_device_effect(app) == frozenset()

    def test_download_selector_branch_has_no_effect_without_load_procedure(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2))))

        assert selectors_without_device_effect(app) == refs(1)

    def test_assign_outside_a_branch_gives_no_effect_to_the_selector(self):
        app = selector_app(plain=(1, 2), dynamic=assign(2, value='1') + choose(1, when('1', rr(2))))

        assert selectors_without_device_effect(app) == refs(1)

    def test_every_choose_of_a_selector_counts_whatever_its_order(self):
        reaching, harmless = choose(1, when('1', obj(1))), choose(1, when('1', rr(2)))
        for dynamic in (reaching + harmless, harmless + reaching):
            app = selector_app(plain=(1, 2), dynamic=dynamic)

            assert selectors_without_device_effect(app) == frozenset()

    def test_reference_without_declaration_reaches_nothing(self):
        app = selector_app(plain=(1,), dynamic=choose(1, when('1', f'<ParameterRefRef RefId="{APP}_R-99"/>')))

        assert selectors_without_device_effect(app) == refs(1)

    def test_selector_with_default_branch_and_user_interface_content(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2)), otherwise(rr(2))))

        assert selectors_without_device_effect(app) == refs(1)

    def test_selector_with_memory_is_never_reported(self):
        app = selector_app(stored=(1,), plain=(2,), dynamic=choose(1, when('1', rr(2))))

        assert selectors_without_device_effect(app) == frozenset()

    def test_choose_on_unknown_reference_is_not_reported(self):
        app = selector_app(plain=(1,), dynamic=f'<choose ParamRefId="{APP}_R-99"><when test="1"/></choose>')

        assert selectors_without_device_effect(app) == frozenset()

    def test_choose_without_selector_reference_is_ignored(self):
        app = selector_app(plain=(1,), dynamic='<choose><when test="1"><ComObjectRefRef RefId="x"/></when></choose>')

        assert selectors_without_device_effect(app) == frozenset()

    def test_only_choose_elements_make_a_selector(self):
        capitalised = f'<Choose ParamRefId="{rid(1)}"><when test="1">{rr(2)}</when></Choose>'
        app = selector_app(plain=(1, 2), dynamic=capitalised)

        assert selectors_without_device_effect(app) == frozenset()

    def test_module_without_dynamic_part_has_no_selectors(self):
        definition = (f'<ModuleDef Id="{APP}_MD-1" Name="m"><Arguments/><Static>'
                      f'{static_of(["E"], [parameter(1)], [reference(1)])}</Static></ModuleDef>')
        app = with_modules(definition, static=static_of(['E'], [parameter(2)], [reference(2)]),
                           dynamic=choose(2, when('1', rr(2))) + module_ref())

        assert selectors_without_device_effect(app) == refs(2)


class TestSelectorsThroughFormulas:
    """A formula passes the value of its inputs on to its outputs, so the inputs reach what the outputs reach."""

    def feeding(self, lr='b = a;', **parts):
        """Parameter 1 feeds parameter 2 (a harmless selector) by a formula."""
        return selector_app(plain=(1, 2), dynamic=choose(2, when('1', rr(1))),
                            calculations=calculations(rule({'a': 1}, {'b': 2}, lr=lr)), **parts)

    def test_input_of_a_harmless_selector_has_no_effect_either(self):
        app = self.feeding()

        assert selectors_without_device_effect(app) == refs(1, 2)

    def test_input_reaches_the_group_object_of_its_output(self):
        app = selector_app(plain=(1, 2), dynamic=choose(2, when('1', obj(1))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr='b = a;')))

        assert selectors_without_device_effect(app) == frozenset()

    def test_right_to_left_formula_feeds_the_left_side(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, rl='a = b;')))

        assert selectors_without_device_effect(app) == refs(1, 2)

    def test_formula_without_left_to_right_code_still_counts_its_other_direction(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', obj(1))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr='// not implemented', rl='a = b;')))

        assert selectors_without_device_effect(app) == frozenset()

    def test_input_feeding_a_memory_parameter_has_an_effect(self):
        app = selector_app(plain=(1, 2), stored=(3,), dynamic=choose(2, when('1', rr(1))),
                           calculations=calculations(rule({'a': 1}, {'b': 2, 'c': 3}, lr='b = a; c = a;')))

        assert selectors_without_device_effect(app) == refs(2)

    def test_chain_of_formulas_reaches_the_memory_at_its_end(self):
        app = selector_app(plain=(1, 2), stored=(3,), dynamic=choose(2, when('1', rr(1))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr='b = a;', name='C-1'),
                                                     rule({'a': 2}, {'b': 3}, lr='b = a;', name='C-2')))

        assert selectors_without_device_effect(app) == frozenset()

    def test_chain_of_formulas_without_device_data_is_harmless(self):
        app = selector_app(plain=(1, 2, 3), dynamic=choose(2, when('1', rr(1))) + choose(3, when('1', rr(1))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr='b = a;', name='C-1'),
                                                     rule({'a': 2}, {'b': 3}, lr='b = a;', name='C-2')))

        assert selectors_without_device_effect(app) == refs(1, 2, 3)

    def test_formulas_that_feed_each_other_end_without_endless_loop(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2))) + choose(2, when('1', rr(1))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr='b = a;', rl='a = b;')))

        assert selectors_without_device_effect(app) == refs(1, 2)

    def test_cycle_still_finds_the_device_data_behind_it(self):
        app = selector_app(plain=(1, 2), stored=(3,), dynamic=choose(1, when('1', rr(2))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr='b = a;', rl='a = b;', name='C-1'),
                                                     rule({'a': 2}, {'b': 3}, lr='b = a;', name='C-2')))

        assert selectors_without_device_effect(app) == frozenset()

    def test_output_without_declaration_reaches_nothing(self):
        undeclared = f'<ParameterRefRef RefId="{APP}_R-99" AliasName="c"/>'
        calculation = rule({'a': 1}, {'b': 2}, lr='b = a; c = a;').replace('</RParameters>',
                                                                           f'{undeclared}</RParameters>')
        app = selector_app(plain=(1, 2), dynamic=choose(2, when('1', rr(1))), calculations=calculations(calculation))

        assert selectors_without_device_effect(app) == refs(1, 2)

    def test_output_that_the_formula_does_not_assign_depends_on_nothing(self):
        app = self.feeding(lr='c = a;')

        assert selectors_without_device_effect(app) == refs(2)

    def test_output_with_the_alias_of_an_input_keeps_its_own_value(self):
        app = selector_app(plain=(1, 2), dynamic=choose(2, when('1', rr(1))),
                           calculations=calculations(rule({'a': 1}, {'a': 2}, lr='c = 1;')))

        assert selectors_without_device_effect(app) == refs(1, 2)

    def test_formula_text_that_knxplain_cannot_read_makes_its_input_effective(self):
        app = self.feeding(lr=UNREADABLE)

        assert selectors_without_device_effect(app) == refs(2)

    def test_unreadable_formula_of_the_right_to_left_direction_counts_too(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(3))) + choose(2, when('1', rr(3))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, rl=UNREADABLE)))

        assert selectors_without_device_effect(app) == refs(1)

    def test_both_directions_unreadable_make_both_sides_effective(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(3))) + choose(2, when('1', rr(3))),
                           calculations=calculations(rule({'a': 1}, {'b': 2}, lr=UNREADABLE, rl=UNREADABLE)))

        assert selectors_without_device_effect(app) == frozenset()

    def test_unreadable_formulas_of_several_rules_all_count(self):
        app = selector_app(plain=(1, 2, 3), dynamic=choose(1, when('1', rr(3))) + choose(2, when('1', rr(3))),
                           calculations=calculations(rule({'a': 1}, {'b': 3}, lr=UNREADABLE, name='C-1'),
                                                     rule({'a': 2}, {'b': 3}, lr=UNREADABLE, name='C-2')))

        assert selectors_without_device_effect(app) == frozenset()


class TestSelectorsCopiedByAssign:
    """The value of a selector that an Assign copies into another parameter flows on."""

    def test_selector_used_as_source_of_an_assign_has_an_effect(self):
        app = selector_app(plain=(1, 2), dynamic=choose(1, when('1', rr(2))) + assign(2, source=1))

        assert selectors_without_device_effect(app) == frozenset()

    def test_assign_source_and_unreadable_formula_both_count(self):
        app = selector_app(plain=(1, 2, 3), dynamic=(choose(1, when('1', rr(3))) + choose(2, when('1', rr(3)))
                                                     + assign(3, source=1)),
                           calculations=calculations(rule({'a': 2}, {'b': 3}, lr=UNREADABLE)))

        assert selectors_without_device_effect(app) == frozenset()

    def test_assign_source_inside_a_module_counts(self):
        app = module_app(f'{in_module(1, "<when test=\'1\'>" + in_module_ref(2) + "</when>")}'
                         f'<Assign TargetParamRefRef="{MD}_R-2" SourceParamRefRef="{MD}_R-1"/>')

        assert selectors_without_device_effect(app) == frozenset()

    def test_assign_with_a_value_inside_a_module_leaves_the_selector_harmless(self):
        app = module_app(f'{in_module(1, "<when test=\'1\'>" + in_module_ref(2) + "</when>")}'
                         f'<Assign TargetParamRefRef="{MD}_R-2" Value="1"/>')

        assert selectors_without_device_effect(app) == frozenset({instance(MODULE, 'R-1')})


class FakeResolver:
    """resolve_activation with canned results: one for the proof by objects, one for the joint proof."""

    def __init__(self, by_objects, joint=None):
        self.by_objects, self.joint, self.calls, self.reads = by_objects, joint, [], []

    def __call__(self, app, values, links, sizes, inactive):
        self.calls.append({'values': values, 'links': links, 'sizes': sizes, 'inactive': inactive})
        return self.joint if inactive and self.joint is not None else self.by_objects


def outcome(assigned=None, defaulted=(), conflicts=None):
    return Activation({}, {}, {}, conflicts or {}, assigned or {}, frozenset(), frozenset(defaulted))


@pytest.fixture
def resolver(monkeypatch):
    """Install a FakeResolver: `resolver(by_objects, joint)`; captured_object_sizes gives `sizes`."""
    def install(by_objects, joint=None, sizes=None):
        fake = FakeResolver(by_objects, joint)
        monkeypatch.setattr('knxplain.configuration.selector_evidence.resolve_activation', fake)
        monkeypatch.setattr('knxplain.configuration.tables.captured_object_sizes',
                            lambda app, snapshot: fake.reads.append((app, snapshot)) or sizes)
        return fake
    return install


LINKED = {'tables': {'links': [[1, 7], [2, 8]]}}


class TestSelectorsFromObjects:
    """Selector values that the links and sizes of the objects prove, with the parameters proven inactive."""

    def test_nothing_is_proven_without_links_and_inactive_parameters(self, resolver):
        fake = resolver(outcome({'s': '1'}))

        for snapshot in ({}, {'tables': None}, {'tables': {'links': []}}):
            assert selectors_from_objects(make_app(), snapshot, {}) == {}

        assert fake.calls == []

    def test_links_prove_a_value_by_objects(self, resolver):
        resolver(outcome({'s': '1'}))

        result = selectors_from_objects(make_app(), LINKED, {})

        assert result == {'s': ('1', 'objects')}

    def test_resolver_gets_values_linked_numbers_sizes_and_no_inactive_parameters(self, resolver):
        fake = resolver(outcome({}), sizes={1: 0, 2: 3})
        values = {'k': '1'}

        selectors_from_objects(make_app(), LINKED, values)

        assert fake.calls == [{'values': values, 'links': {1, 2}, 'sizes': {1: 0, 2: 3}, 'inactive': frozenset()}]

    def test_sizes_come_from_the_object_table_of_the_reading(self, resolver):
        fake = resolver(outcome({}), sizes={1: 0})
        app = make_app()

        selectors_from_objects(app, LINKED, {})

        assert fake.reads == [(app, LINKED)]

    def test_links_without_a_readable_object_table_have_no_sizes(self, resolver):
        fake = resolver(outcome({}), sizes=None)

        selectors_from_objects(make_app(), LINKED, {})

        assert fake.calls[0]['sizes'] == {}

    def test_sizes_are_only_read_when_links_exist(self, resolver, monkeypatch):
        fake = resolver(outcome({}), sizes={1: 0})
        monkeypatch.setattr('knxplain.configuration.tables.captured_object_sizes',
                            lambda *args: pytest.fail('sizes read without links'))

        selectors_from_objects(make_app(), {'tables': {}}, {}, inactive={'p'})

        assert fake.calls[0]['sizes'] == {} and fake.calls[0]['links'] == set()

    def test_inactive_parameters_alone_prove_a_value_as_inactive_parameters(self, resolver):
        fake = resolver(outcome(), joint=outcome({'s': '2'}))

        result = selectors_from_objects(make_app(), {}, {}, inactive={'p'})

        assert result == {'s': ('2', 'inactive_parameters')}
        assert [call['inactive'] for call in fake.calls] == [frozenset({'p'})]

    def test_links_and_inactive_parameters_search_jointly(self, resolver):
        fake = resolver(outcome({'a': '1'}), joint=outcome({'a': '1', 'b': '2'}))

        result = selectors_from_objects(make_app(), LINKED, {}, inactive=['p', 'q'])

        assert result == {'a': ('1', 'objects'), 'b': ('2', 'inactive_parameters')}
        assert [call['inactive'] for call in fake.calls] == [frozenset(), frozenset({'p', 'q'})]

    def test_joint_proof_that_contradicts_the_objects_is_dropped(self, resolver):
        resolver(outcome({'a': '1', 'c': '3'}), joint=outcome({'a': '2', 'b': '2', 'c': '3'}))

        result = selectors_from_objects(make_app(), LINKED, {}, inactive={'p'})

        assert result == {'a': ('1', 'objects'), 'c': ('3', 'objects')}

    def test_joint_proof_that_loses_an_object_value_is_dropped(self, resolver):
        resolver(outcome({'a': '1'}), joint=outcome({'b': '2'}))

        result = selectors_from_objects(make_app(), LINKED, {}, inactive={'p'})

        assert result == {'a': ('1', 'objects')}

    def test_joint_proof_with_a_new_conflict_is_dropped(self, resolver):
        resolver(outcome({'a': '1'}, conflicts={5: 'x'}),
                 joint=outcome({'a': '1', 'b': '2'}, conflicts={5: 'x', 6: 'y'}))

        result = selectors_from_objects(make_app(), LINKED, {}, inactive={'p'})

        assert result == {'a': ('1', 'objects')}

    def test_joint_proof_with_only_known_conflicts_is_kept(self, resolver):
        resolver(outcome({'a': '1'}, conflicts={5: 'x', 6: 'y'}),
                 joint=outcome({'a': '1', 'b': '2'}, conflicts={5: 'x'}))

        result = selectors_from_objects(make_app(), LINKED, {}, inactive={'p'})

        assert result == {'a': ('1', 'objects'), 'b': ('2', 'inactive_parameters')}

    def test_known_values_and_defaults_are_never_returned(self, resolver):
        resolver(outcome({'a': '1', 'known': '5', 'default': '0'}, defaulted={'default'}),
                 joint=outcome({'a': '1', 'known': '5', 'default': '0', 'b': '2'}, defaulted={'default'}))

        result = selectors_from_objects(make_app(), LINKED, {'known': '9'}, inactive={'p'})

        assert result == {'a': ('1', 'objects'), 'b': ('2', 'inactive_parameters')}


class TestSelectorsFromObjectsOfAProduct:
    """The real resolver: links of the reading prove the selector that keeps the linked object active."""

    SELECTOR_TYPES = 'E'

    def product(self, dynamic, plain=(1,), **parts):
        parameters = [parameter(n, 'E') for n in plain]
        static = static_of(['E'], parameters, [reference(n) for n in plain])
        return make_app(objects=[1], static=static, dynamic=dynamic, **parts)

    def test_selector_that_alone_enables_the_linked_object_is_proven(self):
        app = self.product(choose(1, when('1', obj(1))))

        result = selectors_from_objects(app, {'tables': {'links': [[1, 0]]}}, {})

        assert result == {rid(1): ('1', 'objects')}

    def test_selector_with_several_values_for_the_object_is_not_proven(self):
        app = self.product(choose(1, when('1', obj(1)), when('2', obj(1))))

        result = selectors_from_objects(app, {'tables': {'links': [[1, 0]]}}, {})

        assert result == {}

    def test_inactive_parameter_narrows_the_selector(self):
        dynamic = choose(1, when('1', obj(1)), when('2', obj(1), rr(2)))
        app = self.product(dynamic, plain=(1, 2))

        by_objects = selectors_from_objects(app, {'tables': {'links': [[1, 0]]}}, {})
        joint = selectors_from_objects(app, {'tables': {'links': [[1, 0]]}}, {}, inactive={rid(2)})
        alone = selectors_from_objects(app, {}, {}, inactive={rid(2)})

        assert by_objects == {}
        assert joint == {rid(1): ('1', 'inactive_parameters')}
        assert alone == {}

    def test_known_selector_is_not_proven_again(self):
        app = self.product(choose(1, when('1', obj(1))))

        result = selectors_from_objects(app, {'tables': {'links': [[1, 0]]}}, {rid(1): '1'})

        assert result == {}

    def test_manufacturer_default_is_no_proof(self):
        app = make_app(objects=[1], dynamic=choose(1, when('1', obj(1))),
                       static=static_of(['E'], [parameter(1), parameter(2, value='0')],
                                        [reference(1), reference(2)]))

        result = selectors_from_objects(app, {'tables': {'links': [[1, 0]]}}, {})

        assert rid(2) not in result and result == {rid(1): ('1', 'objects')}


class TestConflictReason:
    def test_reason_is_a_translated_text(self):
        assert translated(conflict_reason())


def row(**fields):
    return {'id': 's', 'status': 'unknown', 'value': None, 'memory_backed': False, **fields}


class TestMergeProven:
    """Entering proven selector values into the rows."""

    def test_no_proven_values_change_nothing(self):
        rows = {'s': row()}

        conflicts = merge_proven(rows, {})

        assert conflicts == set() and rows['s'] == row()

    def test_proven_value_makes_the_row_decoded_by_activation(self):
        rows = {'s': row(reason='old')}

        conflicts = merge_proven(rows, {'s': 'A'})

        assert conflicts == set()
        assert rows['s'] == row(value='A', status='decoded', reason=None, derivation='activation',
                                variation='complete', source='selector_evidence', calculations=[], evidence='objects')

    def test_evidence_of_the_proof_is_kept_per_key(self):
        rows = {'s': row(), 't': row(id='t')}

        merge_proven(rows, {'s': 'A', 't': 'B'}, {'s': 'inactive_parameters'})

        assert rows['s']['evidence'] == 'inactive_parameters'
        assert rows['t']['evidence'] == 'objects'

    def test_keys_without_a_row_are_skipped(self):
        rows = {'s': row()}

        merge_proven(rows, {'ghost': 'X', 's': 'A'})

        assert rows['s']['value'] == 'A' and 'ghost' not in rows

    def test_read_memory_value_that_disagrees_is_a_conflict_and_stays(self):
        rows = {'m': row(id='m', status='decoded', value='read', memory_backed=True), 's': row()}

        conflicts = merge_proven(rows, {'m': 'other', 's': 'A'})

        assert conflicts == {'m'}
        assert rows['m']['value'] == 'read' and rows['m']['status'] == 'decoded'
        assert rows['s']['value'] == 'A'

    def test_read_memory_value_that_agrees_is_no_conflict(self):
        rows = {'m': row(id='m', status='decoded', value='same', memory_backed=True)}

        conflicts = merge_proven(rows, {'m': 'same'})

        assert conflicts == set() and rows['m']['value'] == 'same' and 'evidence' not in rows['m']

    def test_unread_memory_value_is_no_conflict(self):
        rows = {'m': row(id='m', memory_backed=True)}

        conflicts = merge_proven(rows, {'m': 'A'})

        assert conflicts == set() and rows['m']['status'] == 'unknown'

    @pytest.mark.parametrize('derivation', ['rl', 'lr', 'inversion'])
    def test_formula_value_that_disagrees_becomes_unknown_with_a_reason(self, derivation):
        rows = {'f': row(id='f', status='decoded', value='old', derivation=derivation, variation='complete',
                         source='formula', calculations=['c']), 's': row()}

        conflicts = merge_proven(rows, {'f': 'new', 's': 'A'})

        assert conflicts == {'f'}
        assert rows['f']['value'] is None and rows['f']['status'] == 'unknown'
        assert rows['f']['evidence_conflict'] is True
        assert translated(rows['f']['reason'])
        assert {'derivation', 'variation', 'source', 'calculations'}.isdisjoint(rows['f'])
        assert rows['s']['value'] == 'A'

    def test_formula_value_that_agrees_is_replaced_by_the_proof(self):
        rows = {'f': row(id='f', status='decoded', value='A', derivation='rl')}

        conflicts = merge_proven(rows, {'f': 'A'})

        assert conflicts == set()
        assert rows['f']['derivation'] == 'activation' and rows['f']['evidence'] == 'objects'

    def test_every_other_formula_derivation_is_reset(self):
        rows = {'d': row(id='d', status='decoded', value='x', derivation='lr', variation='complete',
                         source='formula', calculations=['c']),
                'k': row(id='k', status='decoded', value='y', derivation='activation')}

        merge_proven(rows, {})

        assert rows['d'] == row(id='d')
        assert rows['k']['value'] == 'y' and rows['k']['derivation'] == 'activation'


class TestReadValues:
    """The values the device holds: read memory and proven selectors."""

    def test_no_rows_hold_no_values(self):
        assert read_values([]) == {}

    @pytest.mark.parametrize('fields', [
        (('memory_backed', True),),
        (('derivation', 'activation'),),
    ])
    def test_decoded_memory_and_proven_selectors_are_values(self, fields):
        assert read_values([row(id='p', status='decoded', value='v', **dict(fields))]) == {'p': 'v'}

    @pytest.mark.parametrize('fields', [
        (('memory_backed', True), ('status', 'unknown')),
        (('memory_backed', True), ('status', 'invalid')),
        (('derivation', 'activation'), ('status', 'unknown')),
        (('derivation', 'lr'),),
        (),
    ])
    def test_other_rows_are_no_values(self, fields):
        held = {'id': 'p', 'status': 'decoded', 'value': 'v', **dict(fields)}

        assert read_values([row(**held)]) == {}


class TestEnterEvidence:
    """Rounds of proving selectors and deriving the formulas again."""

    def test_proof_without_values_ends_after_one_look(self):
        rows, reads, derived = [row()], [], []

        enter_evidence(rows, lambda read: reads.append(read) or {}, lambda: derived.append(1), rounds=3)

        assert len(reads) == 1 and derived == [] and rows == [row()]

    def test_proof_sees_the_values_read_so_far(self):
        rows = [row(id='m', status='decoded', value='7', memory_backed=True), row(id='s')]
        reads = []

        enter_evidence(rows, lambda read: reads.append(dict(read)) or {}, lambda: None, rounds=1)

        assert reads == [{'m': '7'}]

    def test_proven_value_enters_the_row_and_derives_again(self):
        rows, derived = [row()], []

        def prove(read):
            return {'s': 'A'} if 's' not in read else {}

        enter_evidence(rows, prove, lambda: derived.append(1), rounds=3)

        assert rows[0]['value'] == 'A' and rows[0]['evidence'] == 'objects' and derived == [1]

    def test_proof_may_name_its_evidence(self):
        rows = [row()]

        enter_evidence(rows, lambda read: {} if read else {'s': ('A', 'inactive_parameters')}, lambda: None, rounds=2)

        assert rows[0]['value'] == 'A' and rows[0]['evidence'] == 'inactive_parameters'

    def test_next_round_sees_the_proven_values(self):
        rows = [row(), row(id='t')]
        reads = []

        def prove(read):
            reads.append(dict(read))
            return {'s': 'A'} if not read else {'t': 'B'} if len(read) == 1 else {}

        enter_evidence(rows, prove, lambda: None, rounds=5)

        assert reads == [{}, {'s': 'A'}, {'s': 'A', 't': 'B'}]
        assert [r['value'] for r in rows] == ['A', 'B']

    def test_rounds_are_limited(self):
        rows, reads = [row()], []

        def prove(read):
            reads.append(read)
            return {'s': f'v{len(reads)}'}

        enter_evidence(rows, prove, lambda: None, rounds=2)

        assert len(reads) == 2

    @pytest.mark.parametrize('field', ['memory_backed', 'evidence_conflict'])
    def test_rows_that_must_not_be_proven_stay_untouched(self, field):
        rows, derived = [row(**{field: True})], []

        enter_evidence(rows, lambda read: {'s': 'A'}, lambda: derived.append(1), rounds=2)

        assert rows == [row(**{field: True})] and derived == []

    def test_values_already_read_and_unknown_keys_are_not_proven_again(self):
        rows = [row(status='decoded', value='X', derivation='activation')]
        derived = []

        enter_evidence(rows, lambda read: {'s': 'A', 'ghost': 'B'}, lambda: derived.append(1), rounds=2)

        assert rows[0]['value'] == 'X' and derived == []

    def test_formula_value_that_the_proof_contradicts_stays_unknown_in_later_rounds(self):
        rows = [row(status='decoded', value='old', derivation='rl')]

        enter_evidence(rows, lambda read: {'s': 'A'}, lambda: None, rounds=3)

        assert rows[0]['status'] == 'unknown' and rows[0]['evidence_conflict'] is True
