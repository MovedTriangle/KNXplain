"""Certain and possible activation of objects and parameter references from the dynamic part of a program."""
from xml.etree import ElementTree

import pytest

from configuration.activation_xml import (
    MD, MODULE, assign, block, choose, extra_object_ref, instance, module_definition, module_ref, obj, oid,
    otherwise, parameter, reference, rid, rr, selectors, static_of, when, with_modules,
)
from configuration.conftest import APP, application_xml, make_app
from knxplain.configuration.parameter_context import activation, contexts
from knxplain.configuration.object_activation import (
    certain_numbers, object_activation, object_activation_and_placed, object_number_states, parameter_activation,
    program_contexts, relevant_nodes,
)
from knxplain.products.application import Application, _local_name

SELECTORS = selectors(1, 2, 3)


def program(dynamic, objects=(1, 2), static=SELECTORS, **parts):
    return make_app(objects=objects, static=static, dynamic=dynamic, **parts)


def module_objects(app_objects=(), dynamic='', definition_dynamic='', local=''):
    """An application with the module MD (an object of number 5, instance of MODULE) and the main selectors."""
    static = (f'{local}<ComObjects><ComObject Id="{MD}_O-5" Number="5" ObjectSize="1 Bit"/></ComObjects>'
              f'<ComObjectRefs><ComObjectRef Id="{MD}_O-5_R-1" RefId="{MD}_O-5"/></ComObjectRefs>')
    return with_modules(module_definition(static, definition_dynamic), objects=app_objects, static=SELECTORS,
                        dynamic=dynamic)


MODULE_OBJECT = instance(MODULE, 'O-5_R-1')
MODULE_OBJECT_REF = f'<ComObjectRefRef RefId="{MD}_O-5_R-1"/>'


class TestProgramContexts:
    """The parameter scopes are built once per application."""

    def test_scopes_are_built_once_per_application(self):
        app = make_app()

        assert program_contexts(app) is program_contexts(app)

    def test_other_application_gets_its_own_scopes(self):
        assert program_contexts(make_app()) is not program_contexts(make_app())

    def test_scopes_describe_the_application(self):
        app = program('')

        assert [f['id'] for f in program_contexts(app)[0]['fields']] == [rid(1), rid(2), rid(3)]


class TestObjectActivation:
    """True (placed under every remaining branch), None (possibly placed) or False per object reference."""

    def test_application_without_objects_has_no_activation(self):
        assert object_activation(make_app(), {}) == {}

    def test_object_placed_outside_a_choose_is_active_and_others_are_not(self):
        result = object_activation(program(obj(1)), {})

        assert result == {oid(1): True, oid(2): False}

    def test_object_below_other_elements_is_found(self):
        assert object_activation(program(block(block(obj(2), n=2))), {}) == {oid(1): False, oid(2): True}

    def test_object_in_one_branch_of_an_undecided_choose_is_possible(self):
        result = object_activation(program(choose(1, when(1, obj(1)), otherwise(obj(2)))), {})

        assert result == {oid(1): None, oid(2): None}

    def test_object_in_every_branch_including_default_is_certain(self):
        dynamic = choose(1, when(0, obj(1)), when(1, obj(1)), otherwise(obj(1)))

        assert object_activation(program(dynamic), {})[oid(1)] is True

    def test_choose_without_default_branch_has_an_implicit_empty_branch(self):
        dynamic = choose(1, when(0, obj(1)), when(1, obj(1)))

        assert object_activation(program(dynamic), {})[oid(1)] is None

    def test_choose_without_any_branch_places_nothing_but_keeps_the_rest(self):
        assert object_activation(program(choose(1) + obj(2)), {}) == {oid(1): False, oid(2): True}

    def test_known_value_selects_one_branch(self):
        dynamic = choose(1, when(0, obj(1)), when(1, obj(2)), otherwise())

        assert object_activation(program(dynamic), {rid(1): '1'}) == {oid(1): False, oid(2): True}

    def test_known_value_without_matching_branch_falls_back_to_default(self):
        dynamic = choose(1, when(0, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {rid(1): '7'}) == {oid(1): False, oid(2): True}

    def test_known_value_without_matching_branch_and_default_places_nothing(self):
        assert object_activation(program(choose(1, when(0, obj(1)))), {rid(1): '7'}) == {oid(1): False, oid(2): False}

    def test_capital_choose_is_no_choose_as_in_the_knx_schema(self):
        dynamic = choose(1, when(1, obj(1)), otherwise(obj(2)), tag='Choose')

        assert object_activation(program(dynamic), {rid(1): '1'}) == {oid(1): True, oid(2): True}
        assert object_activation(program(dynamic), {}) == {oid(1): True, oid(2): True}

    def test_nested_choose_needs_every_selector(self):
        dynamic = choose(1, when(1, choose(2, when(1, obj(1)), otherwise(obj(1)))), otherwise(obj(1)))

        assert object_activation(program(dynamic), {})[oid(1)] is True
        assert object_activation(program(choose(1, when(1, choose(2, when(1, obj(1)))))), {})[oid(1)] is None

    def test_fixed_selector_decides_without_a_known_value(self):
        static = static_of(['None', 'E'], [parameter(1, 'None', value='x')], [reference(1)])
        dynamic = choose(1, when('x', obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic, static=static), {}) == {oid(1): True, oid(2): False}

    def test_known_value_wins_over_a_fixed_selector(self):
        static = static_of(['None', 'E'], [parameter(1, 'None', value='x')], [reference(1)])
        dynamic = choose(1, when('x', obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic, static=static), {rid(1): 'y'}) == {oid(1): False, oid(2): True}

    def test_selector_with_memory_is_not_fixed(self):
        static = static_of(['None', 'E'], [parameter(1, 'None', value='x', inner='<Memory CodeSegment="s"/>')],
                           [reference(1)])
        dynamic = choose(1, when('x', obj(1)), otherwise())

        assert object_activation(program(dynamic, static=static), {})[oid(1)] is None

    def test_object_activation_ignores_object_references_the_program_never_places(self):
        assert object_activation(program(choose(1, when(1, obj(1)))), {})[oid(2)] is False


class TestAssign:
    """Assign changes the selector values for the following siblings, not for the caller."""

    def test_assigned_literal_decides_the_following_choose(self):
        dynamic = assign(1, value='1') + choose(1, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {}) == {oid(1): True, oid(2): False}

    def test_assign_wins_over_a_known_value(self):
        dynamic = assign(1, value='1') + choose(1, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {rid(1): '0'}) == {oid(1): True, oid(2): False}

    def test_assign_copies_the_value_of_its_source(self):
        dynamic = assign(1, source=2) + choose(1, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {rid(2): '1'}) == {oid(1): True, oid(2): False}

    def test_assign_from_an_unknown_source_makes_the_target_unknown(self):
        dynamic = assign(1, source=2) + choose(1, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {rid(1): '1'}) == {oid(1): None, oid(2): None}

    def test_assign_without_value_makes_the_target_unknown(self):
        dynamic = assign(1) + choose(1, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {rid(1): '1'}) == {oid(1): None, oid(2): None}

    def test_several_assigns_in_a_row_build_on_each_other(self):
        dynamic = assign(1, value='1') + assign(2, source=1) + choose(2, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {}) == {oid(1): True, oid(2): False}

    def test_assign_does_not_change_the_given_known_values(self):
        known = {rid(1): '0'}

        object_activation(program(assign(1, value='1') + obj(1)), known)

        assert known == {rid(1): '0'}

    def test_assign_in_a_choose_branch_stays_in_that_branch(self):
        dynamic = (choose(3, when(0, assign(1, value='1')), otherwise()) +
                   choose(1, when(1, obj(1)), otherwise(obj(2))))

        result = object_activation(program(dynamic), {rid(3): '0'})

        assert result == {oid(1): None, oid(2): None}

    def test_assign_in_an_undecided_branch_acts_in_that_branch(self):
        dynamic = choose(3, when(0, assign(1, value='1'), choose(1, when(1, obj(1)), otherwise())), otherwise())

        assert object_activation(program(dynamic), {})[oid(1)] is None
        assert certain_numbers(program(dynamic), {}) == set()

    def test_assign_in_a_nested_block_also_holds_after_the_block(self):
        dynamic = block(assign(1, value='1')) + choose(1, when(1, obj(1)), otherwise(obj(2)))

        assert object_activation(program(dynamic), {}) == {oid(1): True, oid(2): False}

    def test_parameter_activation_agrees_with_the_parameter_walk_for_a_nested_assign(self):
        dynamic = block(assign(1, value='1')) + choose(1, when(1, rr(2)), otherwise())
        app = program(dynamic)
        states = activation(app, contexts(app), {})

        assert parameter_activation(app, {}).get(rid(2)) is True
        assert states[rid(2)]['active'] is True


class TestModules:
    """Module instances are walked where the Module element stands, with their own references."""

    def test_module_object_is_active_where_the_module_is_placed(self):
        app = module_objects(dynamic=module_ref(), definition_dynamic=MODULE_OBJECT_REF)

        assert object_activation(app, {})[MODULE_OBJECT] is True

    def test_module_object_the_module_never_places_is_inactive(self):
        app = module_objects(dynamic=module_ref())

        assert object_activation(app, {})[MODULE_OBJECT] is False

    def test_module_in_an_unselected_branch_places_no_object(self):
        app = module_objects(dynamic=choose(1, when(1, module_ref()), otherwise()),
                             definition_dynamic=MODULE_OBJECT_REF)

        assert object_activation(app, {rid(1): '0'})[MODULE_OBJECT] is False
        assert object_activation(app, {rid(1): '1'})[MODULE_OBJECT] is True
        assert object_activation(app, {})[MODULE_OBJECT] is None

    def test_module_object_depends_on_the_instance_selector(self):
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        inner = (f'<choose ParamRefId="{MD}_R-1"><when test="1">{MODULE_OBJECT_REF}</when>'
                 f'<when default="true"/></choose>')
        app = module_objects(dynamic=module_ref(), definition_dynamic=inner, local=local)

        assert object_activation(app, {instance(MODULE, 'R-1'): '1'})[MODULE_OBJECT] is True
        assert object_activation(app, {instance(MODULE, 'R-1'): '0'})[MODULE_OBJECT] is False
        assert object_activation(app, {})[MODULE_OBJECT] is None

    def test_module_walk_sees_the_values_assigned_before_the_module(self):
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        inner = (f'<choose ParamRefId="{MD}_R-1"><when test="1">{MODULE_OBJECT_REF}</when>'
                 f'<when default="true"/></choose>')
        caller = f'<Assign TargetParamRefRef="{instance(MODULE, "R-1")}" Value="1"/>'
        app = module_objects(dynamic=caller + module_ref(), definition_dynamic=inner, local=local)

        assert object_activation(app, {})[MODULE_OBJECT] is True

    def test_assign_inside_a_module_does_not_reach_the_caller(self):
        selector = instance(MODULE, 'R-1')
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        caller = (module_ref() + f'<choose ParamRefId="{selector}"><when test="1">{obj(1)}</when>'
                  f'<when default="true"/></choose>')
        assignment = f'<Assign TargetParamRefRef="{MD}_R-1" Value="1"/>'
        app = module_objects(app_objects=(1,), dynamic=caller, definition_dynamic=assignment, local=local)

        assert object_activation(app, {})[oid(1)] is None

    def test_parameter_references_of_modules_are_activated_too(self):
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        app = module_objects(dynamic=module_ref(), definition_dynamic=f'<ParameterRefRef RefId="{MD}_R-1"/>',
                             local=local)

        assert parameter_activation(app, {}) == {instance(MODULE, 'R-1'): True}


class TestParameterActivation:
    """Parameter reference -> True (placed under every remaining branch) or None (possibly placed); absent: inactive."""

    def test_placed_parameters_are_certain_and_unplaced_ones_are_absent(self):
        assert parameter_activation(program(rr(1) + block(rr(2))), {}) == {rid(1): True, rid(2): True}

    def test_parameter_in_one_branch_is_possible(self):
        dynamic = choose(1, when(1, rr(2)), otherwise(rr(3)))

        assert parameter_activation(program(dynamic), {}) == {rid(2): None, rid(3): None}

    def test_parameter_in_every_branch_is_certain(self):
        dynamic = choose(1, when(1, rr(2)), otherwise(rr(2)))

        assert parameter_activation(program(dynamic), {}) == {rid(2): True}

    def test_known_selector_value_decides(self):
        dynamic = choose(1, when(1, rr(2)), otherwise(rr(3)))

        assert parameter_activation(program(dynamic), {rid(1): '1'}) == {rid(2): True}

    def test_placed_references_that_are_no_parameters_are_left_out(self):
        assert parameter_activation(program(obj(1) + f'<ParameterRefRef RefId="unknown"/>'), {}) == {}


class TestObjectActivationAndPlaced:
    """The object states and every reference placed for certain, from one walk."""

    def test_certain_set_holds_objects_and_parameters_placed_under_every_branch(self):
        dynamic = rr(1) + obj(1) + choose(1, when(1, obj(2)), otherwise())

        refs, certain = object_activation_and_placed(program(dynamic), {})

        assert refs == {oid(1): True, oid(2): None}
        assert certain == {rid(1), oid(1)}

    def test_branch_decided_by_a_known_value_places_for_certain(self):
        dynamic = choose(1, when(1, rr(2), obj(2)), otherwise())

        _, certain = object_activation_and_placed(program(dynamic), {rid(1): '1'})

        assert certain == {rid(2), oid(2)}

    def test_relevant_nodes_restrict_the_walk_to_what_was_asked(self):
        app = program(block(obj(1), n=1) + block(obj(2), n=2))

        refs, certain = object_activation_and_placed(app, {}, relevant_nodes(app, set(), {1}))

        assert refs == {oid(1): True, oid(2): False}
        assert certain == {oid(1)}

    def test_empty_relevant_set_decides_nothing(self):
        refs, certain = object_activation_and_placed(program(obj(1) + rr(1)), {}, frozenset())

        assert refs == {oid(1): False, oid(2): False}
        assert certain == set()

    @pytest.mark.parametrize('known', [{}, {rid(1): '1'}, {rid(1): '0', rid(2): '1'}])
    def test_restricted_walk_gives_the_same_answer_for_the_asked_references(self, known):
        dynamic = (assign(3, source=1) + choose(3, when(1, obj(1)), otherwise(block(obj(2), rr(2)))) +
                   choose(2, when(1, block(obj(2), n=4)), otherwise()) + block(rr(1), n=5))
        app = program(dynamic)
        full, full_certain = object_activation_and_placed(app, known)

        restricted, certain = object_activation_and_placed(app, known, relevant_nodes(app, {rid(2)}, {1}))

        assert restricted[oid(1)] == full[oid(1)]
        assert (rid(2) in certain) == (rid(2) in full_certain)


class TestCertainNumbers:
    """Object numbers placed under every remaining branch, even through different references."""

    def test_number_through_different_references_in_each_branch_is_certain(self):
        app = program(choose(1, when(1, obj(1, 1)), otherwise(obj(1, 2))), refs=extra_object_ref(1, 2))

        assert certain_numbers(app, {}) == {1}
        assert object_activation(app, {})[oid(1, 1)] is None
        assert object_activation(app, {})[oid(1, 2)] is None

    def test_number_missing_in_one_branch_is_not_certain(self):
        assert certain_numbers(program(choose(1, when(1, obj(1)), otherwise())), {}) == set()

    def test_number_without_default_branch_is_not_certain(self):
        assert certain_numbers(program(choose(1, when(1, obj(1)), when(0, obj(1)))), {}) == set()

    def test_numbers_of_decided_and_unconditional_objects_are_certain(self):
        dynamic = obj(1) + choose(1, when(1, obj(2)), otherwise())

        assert certain_numbers(program(dynamic), {rid(1): '1'}) == {1, 2}
        assert certain_numbers(program(dynamic), {rid(1): '0'}) == {1}

    def test_reference_to_an_unknown_object_adds_no_number(self):
        app = program(f'<ComObjectRefRef RefId="{APP}_O-9_R-1"/>' + obj(1))

        assert certain_numbers(app, {}) == {1}

    def test_object_without_number_adds_no_number(self):
        xml = application_xml(objects=[1, 2], static=SELECTORS, dynamic=obj(1) + obj(2)).replace(' Number="2"', '')
        app = Application(ElementTree.fromstring(xml))

        assert certain_numbers(app, {}) == {1}

    def test_module_objects_count_with_their_shifted_number(self):
        app = module_objects(dynamic=module_ref(), definition_dynamic=MODULE_OBJECT_REF)

        assert certain_numbers(app, {}) == {5}


class TestObjectNumberStates:
    """One state per object number: active beats possible beats inactive."""

    @staticmethod
    def two_references(first, second):
        """Object 1 with two references in the given states ('T' placed, 'N' possible, 'F' not placed)."""
        placement = {'T': lambda n: obj(1, n), 'N': lambda n: choose(1, when(1, obj(1, n)), otherwise()),
                     'F': lambda n: ''}
        return program(placement[first](1) + placement[second](2), objects=(1,), refs=extra_object_ref(1, 2))

    @pytest.mark.parametrize(('first', 'second', 'expected'), [
        ('T', 'T', True), ('T', 'N', True), ('T', 'F', True),
        ('N', 'T', True), ('N', 'N', None), ('N', 'F', None),
        ('F', 'T', True), ('F', 'N', None), ('F', 'F', False),
    ])
    def test_states_of_two_references_to_one_number(self, first, second, expected):
        assert object_number_states(self.two_references(first, second), {}) == {1: expected}

    def test_numbers_are_independent(self):
        app = program(obj(1) + choose(1, when(1, obj(2)), otherwise()))

        assert object_number_states(app, {}) == {1: True, 2: None}

    def test_objects_without_number_are_left_out(self):
        xml = application_xml(objects=[1, 2], static=SELECTORS, dynamic=obj(1) + obj(2)).replace(' Number="1"', '')

        assert object_number_states(Application(ElementTree.fromstring(xml)), {}) == {2: True}

    def test_known_values_are_applied(self):
        app = program(choose(1, when(1, obj(1)), otherwise(obj(2))))

        assert object_number_states(app, {rid(1): '1'}) == {1: True, 2: False}


def labelled(app, nodes):
    """(tag, id) of every program element in `nodes`, to tell the elements of a walk apart."""
    return {(_local_name(e.tag), e.get('Id') or e.get('RefId') or e.get('ParamRefId') or e.get('TargetParamRefRef')
             or e.get('test') or 'default')
            for e in app.program.iter() if id(e) in nodes}


class TestRelevantNodes:
    """The program elements a restricted walk has to visit."""

    def test_application_without_dynamic_content_keeps_nothing(self):
        assert relevant_nodes(program(''), {rid(1)}, {1}) == frozenset()

    def test_element_holding_an_asked_parameter_reference_is_kept_with_its_parents(self):
        app = program(block(rr(1), n=1) + block(rr(2), n=2))

        kept = relevant_nodes(app, {rid(1)}, set())

        assert isinstance(kept, frozenset)
        assert labelled(app, kept) == {('ParameterBlock', f'{APP}_PB-1'), ('ParameterRefRef', rid(1))}

    def test_element_holding_an_object_of_an_asked_number_is_kept(self):
        app = program(block(obj(1), n=1) + block(obj(2), n=2))

        kept = relevant_nodes(app, set(), {2})

        assert labelled(app, kept) == {('ParameterBlock', f'{APP}_PB-2'), ('ComObjectRefRef', oid(2))}

    def test_number_is_taken_from_the_object_the_reference_points_to(self):
        app = program(obj(1, 1) + obj(1, 2) + obj(2), refs=extra_object_ref(1, 2))

        kept = relevant_nodes(app, set(), {1})

        assert labelled(app, kept) == {('ComObjectRefRef', oid(1, 1)), ('ComObjectRefRef', oid(1, 2))}

    def test_reference_to_an_unknown_object_is_never_relevant(self):
        app = program(f'<ComObjectRefRef RefId="unknown"/>')

        assert relevant_nodes(app, {rid(1)}, {1}) == frozenset()

    def test_nothing_asked_keeps_nothing(self):
        assert relevant_nodes(program(block(rr(1), obj(1)) + choose(1, when(1, obj(2)))), set(), set()) == frozenset()

    def test_choose_branch_with_asked_reference_is_kept_and_the_other_branch_is_not(self):
        app = program(choose(1, when(0, rr(2)), when(1, rr(3))))

        kept = relevant_nodes(app, {rid(3)}, set())

        assert labelled(app, kept) == {('choose', rid(1)), ('when', '1'), ('ParameterRefRef', rid(3))}

    def test_assign_is_always_kept_with_its_parents(self):
        app = program(block(assign(1, value='1'), n=1) + block(rr(2), n=2) + assign(2, value='0'))

        kept = relevant_nodes(app, set(), set())

        assert labelled(app, kept) == {('ParameterBlock', f'{APP}_PB-1'), ('Assign', rid(1)), ('Assign', rid(2))}

    def test_assign_below_a_choose_keeps_the_choose_and_the_branch(self):
        app = program(choose(1, when(0, assign(2, value='1')), when(1, rr(3))))

        kept = relevant_nodes(app, set(), set())

        assert labelled(app, kept) == {('choose', rid(1)), ('when', '0'), ('Assign', rid(2))}

    def test_module_with_an_asked_reference_is_kept_with_the_definition_elements(self):
        inner = f'<ParameterRefRef RefId="{MD}_R-1"/>' + f'<ParameterRefRef RefId="{MD}_R-2"/>'
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        app = module_objects(dynamic=module_ref(), definition_dynamic=inner, local=local)

        kept = relevant_nodes(app, {instance(MODULE, 'R-1')}, set())

        assert labelled(app, kept) == {('Module', MODULE), ('ParameterRefRef', f'{MD}_R-1')}

    def test_module_without_anything_asked_is_not_kept(self):
        app = module_objects(dynamic=module_ref(), definition_dynamic=MODULE_OBJECT_REF)

        assert relevant_nodes(app, {rid(1)}, {1}) == frozenset()

    def test_module_with_an_asked_object_number_is_kept(self):
        app = module_objects(dynamic=module_ref(), definition_dynamic=MODULE_OBJECT_REF)

        kept = relevant_nodes(app, set(), {5})

        assert labelled(app, kept) == {('Module', MODULE), ('ComObjectRefRef', f'{MD}_O-5_R-1')}

    def test_module_with_an_assign_is_kept(self):
        app = module_objects(dynamic=module_ref(), definition_dynamic=f'<Assign TargetParamRefRef="x" Value="1"/>')

        kept = relevant_nodes(app, set(), set())

        assert labelled(app, kept) == {('Module', MODULE), ('Assign', 'x')}

    def test_definition_elements_count_when_they_count_for_one_instance(self):
        second = f'{MODULE}2'
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E"/></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>')
        app = module_objects(dynamic=module_ref() + module_ref(instance=second),
                             definition_dynamic=f'<ParameterRefRef RefId="{MD}_R-1"/>', local=local)

        kept = relevant_nodes(app, {instance(second, 'R-1')}, set())

        assert labelled(app, kept) == {('Module', second), ('ParameterRefRef', f'{MD}_R-1')}

    def test_module_inside_a_choose_branch_keeps_the_path_to_it(self):
        app = module_objects(dynamic=choose(1, when(1, module_ref()), otherwise()),
                             definition_dynamic=MODULE_OBJECT_REF)

        kept = relevant_nodes(app, set(), {5})

        assert labelled(app, kept) == {('choose', rid(1)), ('when', '1'), ('Module', MODULE),
                                       ('ComObjectRefRef', f'{MD}_O-5_R-1')}
