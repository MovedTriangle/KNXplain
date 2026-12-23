"""Object activation from device values, link evidence and manufacturer defaults.

Selectors with a memory location (`mem`) are values the device holds: a test hands them in as decoded values. Selectors
without one (`plain`) can only be inferred from the links or filled from the manufacturer default.
"""
import time
from xml.etree import ElementTree

import pytest

from configuration.activation_xml import (
    MD, MODULE, assign, block, choose, extra_object_ref, instance, memory, module_definition, module_ref, obj, oid,
    otherwise, parameter, reference, rid, rr, static_of, when, with_modules,
)
from configuration.conftest import APP, application_xml, make_app, translated
from knxplain.products.application import Application
from knxplain.configuration.activation_resolution import (
    COMBINATION_LIMIT, CONFLICT, DEFAULT, DEVICE, LINK, REQUEST, Activation, default_notes, requested_activation,
    resolve_activation,
)
from knxplain.configuration.object_size import size_code


def mem(n, kind='E', value=None):
    return n, kind, value, True


def plain(n, kind='E', value=None):
    return n, kind, value, False


def declare(*specs):
    """Static content: parameter n of the given type, with a memory location for `mem` selectors."""
    kinds = sorted({kind for _, kind, _, _ in specs} | {'E'})
    return static_of(kinds, [parameter(n, kind, value, inner=memory(offset=n) if backed else '')
                             for n, kind, value, backed in specs], [reference(n) for n, _, _, _ in specs])


def program(dynamic, *specs, objects=(1, 2), refs='', **parts):
    return make_app(objects=objects, static=declare(*specs), dynamic=dynamic, refs=refs, **parts)


def resolve(dynamic, *specs, known=None, links=None, **options):
    objects = options.pop('objects', (1, 2))
    return resolve_activation(program(dynamic, *specs, objects=objects), known or {}, links, **options)


def names_object(text, number, **values):
    """A refusal text for the user: translated, with the object number (and the other values) filled in."""
    return translated(text) and text.values == {'n': number, **values}


class TestDeviceValues:
    """Step 1: the decoded values decide, nothing else is assumed."""

    def test_unconditional_object_is_active_from_the_device(self):
        result = resolve(obj(1))

        assert result.numbers == {1: True, 2: False}
        assert result.sources == {1: DEVICE, 2: DEVICE}
        assert result.refs == {oid(1): True, oid(2): False}
        assert result.conflicts == {}
        assert result.assigned == {}
        assert result.open_numbers == frozenset()
        assert result.defaulted == frozenset()

    def test_decoded_value_decides_between_branches(self):
        dynamic = choose(1, when(1, obj(1)), otherwise(obj(2)))

        result = resolve(dynamic, mem(1), known={rid(1): '1'})

        assert result.numbers == {1: True, 2: False}
        assert result.sources == {1: DEVICE, 2: DEVICE}
        assert result.assigned == {}

    @pytest.mark.parametrize('links', [None, (), frozenset()])
    def test_object_without_device_evidence_stays_undecided_without_links(self, links):
        result = resolve(choose(1, when(1, obj(1)), otherwise()), mem(1), links=links)

        assert result.numbers == {1: None, 2: False}
        assert result.sources == {2: DEVICE}
        assert result.assigned == {}
        assert result.refs[oid(1)] is None

    def test_object_placed_through_another_reference_in_every_branch_is_active_but_open(self):
        dynamic = choose(1, when(0, obj(1, 1)), otherwise(obj(1, 2)))

        result = resolve_activation(program(dynamic, mem(1), objects=(1,), refs=extra_object_ref(1, 2)), {})

        assert result.numbers == {1: True}
        assert result.open_numbers == frozenset({1})
        assert result.sources == {1: DEVICE}
        assert result.refs == {oid(1, 1): None, oid(1, 2): None}

    def test_object_placed_in_one_branch_only_is_not_open(self):
        result = resolve(choose(1, when(0, obj(1))), mem(1))

        assert result.open_numbers == frozenset()

    def test_known_values_are_not_changed(self):
        known = {rid(1): '1'}

        resolve(choose(1, when(1, obj(1))), mem(1), known=known, links=[1])

        assert known == {rid(1): '1'}


class TestNumberStates:
    """One state per object number from its references: active beats possible beats inactive."""

    @staticmethod
    def two_references(first, second):
        """Object 1 with two references in the given states ('T' placed, 'N' possible, 'F' not placed)."""
        placement = {'T': lambda n: obj(1, n), 'N': lambda n: choose(1, when(1, obj(1, n)), otherwise()),
                     'F': lambda n: ''}
        app = program(placement[first](1) + placement[second](2), mem(1), objects=(1,), refs=extra_object_ref(1, 2))
        return resolve_activation(app, {}).numbers

    @pytest.mark.parametrize(('first', 'second', 'expected'), [
        ('T', 'T', True), ('T', 'N', True), ('T', 'F', True),
        ('N', 'T', True), ('N', 'N', None), ('N', 'F', None),
        ('F', 'T', True), ('F', 'N', None), ('F', 'F', False),
    ])
    def test_states_of_two_references_to_one_number(self, first, second, expected):
        assert self.two_references(first, second) == {1: expected}

    def test_object_without_a_number_is_left_out(self):
        xml = application_xml(objects=[1, 2], static=declare(), dynamic=obj(1) + obj(2)).replace(' Number="1"', '')

        assert resolve_activation(Application(ElementTree.fromstring(xml)), {}).numbers == {2: True}


class TestLinkEvidence:
    """Steps 2, 4: a linked object must stay active, and a selector with one candidate left is fixed."""

    def test_single_candidate_is_fixed_by_the_link(self):
        result = resolve(choose(1, when(1, obj(1)), otherwise()), mem(1), links=[1])

        assert result.assigned == {rid(1): '1'}
        assert result.numbers == {1: True, 2: False}
        assert result.sources == {1: LINK, 2: DEVICE}
        assert result.refs == {oid(1): True, oid(2): False}
        assert result.defaulted == frozenset()
        assert result.conflicts == {}

    def test_several_candidates_fix_nothing(self):
        result = resolve(choose(1, when(0, obj(1)), when(1, obj(1))), mem(1), links=[1])

        assert result.assigned == {}
        assert result.numbers[1] is None
        assert result.conflicts == {}

    def test_other_selectors_of_the_same_object_stay_open(self):
        dynamic = choose(1, when(1, obj(1)), otherwise(choose(2, when(1, obj(1)))))

        result = resolve(dynamic, mem(1), mem(2), links=[1])

        assert result.assigned == {}

    def test_decoded_selector_on_the_way_to_the_object_stays_out_of_the_assignment(self):
        dynamic = choose(1, when(1, choose(2, when(1, obj(1)))))

        result = resolve(dynamic, mem(1), mem(2), known={rid(1): '1'}, links=[1])

        assert result.assigned == {rid(2): '1'}

    def test_branch_the_decoded_value_does_not_select_stays_out_of_the_search(self):
        chain = obj(1)
        for n in range(3, 16):
            chain = choose(n, when(1, chain))
        dynamic = choose(1, when(1, choose(2, when(1, obj(1)))), when(0, chain))
        specs = [mem(1), mem(2)] + [mem(n, 'B') for n in range(3, 16)]

        result = resolve_activation(program(dynamic, *specs, objects=(1,)), {rid(1): '1'}, [1])

        assert result.assigned == {rid(2): '1'}

    def test_link_does_not_override_a_decoded_value(self):
        result = resolve(choose(1, when(1, obj(1))), mem(1), known={rid(1): '1'}, links=[1])

        assert result.assigned == {}
        assert result.sources[1] == DEVICE

    def test_link_of_an_object_the_device_values_already_decide_changes_nothing(self):
        result = resolve(obj(1), mem(1), links=[1])

        assert result.assigned == {}
        assert result.sources[1] == DEVICE

    def test_link_to_an_object_number_the_program_does_not_know_is_ignored(self):
        result = resolve(choose(1, when(1, obj(1))), mem(1), links=[9])

        assert 9 not in result.numbers and 9 not in result.conflicts
        assert result.assigned == {}

    def test_selectors_on_the_way_to_one_object_are_searched_together(self):
        dynamic = choose(1, when(1, choose(2, when(2, obj(1)))))

        result = resolve(dynamic, mem(1), mem(2), links=[1])

        assert result.assigned == {rid(1): '1', rid(2): '2'}
        assert result.numbers[1] is True

    def test_objects_with_separate_selectors_are_fixed_independently(self):
        dynamic = choose(1, when(1, obj(1))) + choose(2, when(2, obj(2)))

        result = resolve(dynamic, mem(1), mem(2), links=[1, 2])

        assert result.assigned == {rid(1): '1', rid(2): '2'}
        assert result.sources == {1: LINK, 2: LINK}

    def test_objects_sharing_a_selector_are_searched_together(self):
        dynamic = choose(1, when(1, obj(1), choose(2, when(1, obj(2)))))

        result = resolve(dynamic, mem(1), mem(2), links=[1, 2])

        assert result.assigned == {rid(1): '1', rid(2): '1'}

    def test_unlinked_object_does_not_constrain_the_selectors(self):
        dynamic = choose(1, when(1, obj(1)), when(2, obj(2)))

        result = resolve(dynamic, mem(1), links=[1])

        assert result.assigned == {rid(1): '1'}
        assert result.numbers == {1: True, 2: False}

    def test_objects_below_other_elements(self):
        dynamic = block(choose(1, when(1, block(obj(1)))))

        result = resolve(dynamic, mem(1), links=[1])

        assert result.assigned == {rid(1): '1'}

    def test_a_capital_choose_is_no_choose_and_proves_no_selector(self):
        dynamic = block(choose(1, when(1, block(obj(1))), tag='Choose'))

        result = resolve(dynamic, mem(1), links=[1])

        assert result.assigned == {}

    def test_link_decides_through_an_object_with_several_references_only_for_the_active_one(self):
        dynamic = choose(1, when(0, obj(1, 1)), when(1, obj(1, 2)))

        result = resolve_activation(program(dynamic, mem(1), objects=(1,), refs=extra_object_ref(1, 2)), {}, [1])

        assert result.assigned == {}
        assert result.numbers == {1: None}

    def test_selector_of_a_type_other_than_enum_and_integer_is_not_searched(self):
        dynamic = choose(1, when('x', obj(1)))

        assert resolve(dynamic, mem(1, 'Text'), links=[1]).assigned == {}

    def test_selector_that_is_no_declared_parameter_is_not_searched(self):
        dynamic = choose(7, when(1, obj(1)), otherwise())

        result = resolve(dynamic, mem(1), links=[1])

        assert result.assigned == {}
        assert result.numbers[1] is None


class TestFixedSelectors:
    """A selector of type None without memory has its reference value as device value."""

    @staticmethod
    def fixed_program(dynamic):
        static = static_of(['None', 'E'], [parameter(1, 'None', value='x'), parameter(2, 'E', inner=memory(2)),
                                            parameter(3, 'E', inner=memory(3))],
                           [reference(1), reference(2), reference(3)])
        return make_app(objects=(1, 2), static=static, dynamic=dynamic)

    def test_fixed_selector_picks_the_branch_without_a_known_value(self):
        dynamic = choose(1, when('x', obj(1), choose(2, when(1, obj(2)))), otherwise(obj(2)))

        result = resolve_activation(self.fixed_program(dynamic), {}, [1, 2])

        assert result.assigned[rid(2)] == '1'
        assert result.numbers == {1: True, 2: True}

    def test_fixed_selector_leaves_the_other_branch_out_of_the_search(self):
        dynamic = choose(1, when('x', choose(2, when(1, obj(1)))), otherwise(choose(3, when(1, obj(1)))))

        result = resolve_activation(self.fixed_program(dynamic), {}, [1])

        assert result.assigned[rid(2)] == '1'
        assert rid(3) not in result.assigned

    def test_fixed_selector_counts_as_its_own_default(self):
        result = resolve_activation(self.fixed_program(choose(1, when('x', obj(1)))), {})

        assert result.assigned == {rid(1): 'x'}
        assert result.defaulted == frozenset({rid(1)})


class TestAssignInTheSearch:
    """The search walks the program like the activation does: Assign changes the values for what follows."""

    def test_assigned_literal_decides_the_object_without_a_search(self):
        dynamic = assign(1, value='1') + choose(1, when(1, obj(1)))

        result = resolve(dynamic, mem(1), links=[1])

        assert result.assigned == {}
        assert result.sources[1] == DEVICE

    def test_selector_that_an_assign_overrides_is_no_part_of_the_search(self):
        dynamic = assign(1, value='1') + choose(1, when(1, choose(2, when(1, obj(1)), when(2, obj(2)))))

        result = resolve(dynamic, plain(1, value='0'), mem(2), links=[1, 2])

        assert result.conflicts.keys() == {1, 2}
        assert result.assigned == {rid(1): '0'}

    def test_selector_that_an_assign_copies_from_a_decoded_source_is_no_part_of_the_search(self):
        dynamic = assign(1, source=2) + choose(1, when(1, choose(3, when(1, obj(1)), when(2, obj(2)))))

        result = resolve(dynamic, plain(1, value='0'), mem(2), mem(3), known={rid(2): '1'}, links=[1, 2])

        assert result.conflicts.keys() == {1, 2}
        assert result.assigned == {rid(1): '0'}

    def test_selector_that_an_assign_copies_from_an_open_source_stays_part_of_the_search(self):
        dynamic = assign(1, source=2) + choose(1, when(1, choose(3, when(1, obj(1)), when(2, obj(2)))))

        result = resolve(dynamic, plain(1, value='0'), mem(2), mem(3), links=[1, 2])

        assert result.conflicts.keys() == {1, 2}
        assert result.assigned == {}

    def test_assign_from_an_open_source_reopens_a_decoded_target_in_the_search(self):
        chain = obj(1)
        for n in range(3, 15):
            chain = choose(n, when(1, chain))
        dynamic = assign(1, source=2) + choose(1, when(1, chain))
        specs = [mem(1), mem(2)] + [mem(n, 'B') for n in range(3, 15)]

        result = resolve_activation(program(dynamic, *specs, objects=(1,)), {rid(1): '1'}, [1])

        assert result.assigned == {}
        assert result.numbers[1] is None

    def test_assign_from_a_decoded_selector_decides(self):
        dynamic = assign(1, source=2) + choose(1, when(1, obj(1)))

        result = resolve(dynamic, mem(1), mem(2), known={rid(2): '1'}, links=[1])

        assert result.assigned == {}
        assert result.numbers[1] is True

    def test_assign_from_an_open_source_leaves_the_target_open(self):
        dynamic = assign(1, source=2) + choose(1, when(1, obj(1)))

        result = resolve(dynamic, mem(1), mem(2), links=[1])

        assert result.assigned == {}
        assert result.numbers[1] is None

    def test_assign_without_value_leaves_the_target_open(self):
        dynamic = assign(1) + choose(1, when(1, obj(1)))

        result = resolve(dynamic, mem(1), links=[1], known={rid(1): '1'})

        assert result.numbers[1] is None

    def test_two_assigns_in_a_row_are_both_applied(self):
        dynamic = assign(1, value='1') + assign(2, source=1) + choose(2, when(1, obj(1)))

        result = resolve(dynamic, mem(1), mem(2), links=[1])

        assert result.assigned == {}
        assert result.numbers[1] is True

    def test_assign_in_a_nested_block_overrides_the_selector_after_the_block(self):
        dynamic = block(assign(1, value='1')) + choose(1, when(1, choose(2, when(1, obj(1)), when(2, obj(2)))))

        result = resolve(dynamic, plain(1, value='0'), mem(2), links=[1, 2])

        assert result.conflicts.keys() == {1, 2}
        assert result.assigned == {rid(1): '0'}

    def test_assign_in_a_nested_block_decides_the_object_without_a_search(self):
        dynamic = block(assign(1, value='1')) + choose(1, when(1, obj(1)))

        result = resolve(dynamic, mem(1), links=[1])

        assert result.assigned == {}
        assert result.sources[1] == DEVICE

    def test_assign_in_a_branch_stays_in_the_branch(self):
        dynamic = choose(2, when(0, assign(1, value='0')), otherwise()) + choose(1, when(1, obj(1)))

        result = resolve(dynamic, mem(1), mem(2), links=[1])

        assert result.assigned == {rid(1): '1'}


class TestModuleObjects:
    """Objects of a module instance are linked by their shifted number and depend on the instance selectors."""

    @staticmethod
    def module_program(dynamic, definition_dynamic):
        local = (f'<Parameters><Parameter Id="{MD}_P-1" ParameterType="{APP}_PT-E">'
                 f'<Memory CodeSegment="s" Offset="40" BitOffset="0"/></Parameter></Parameters>'
                 f'<ParameterRefs><ParameterRef Id="{MD}_R-1" RefId="{MD}_P-1"/></ParameterRefs>'
                 f'<ComObjects><ComObject Id="{MD}_O-5" Number="5" ObjectSize="1 Bit"/></ComObjects>'
                 f'<ComObjectRefs><ComObjectRef Id="{MD}_O-5_R-1" RefId="{MD}_O-5"/></ComObjectRefs>')
        return with_modules(module_definition(local, definition_dynamic), objects=(1,), static=declare(mem(1)),
                            dynamic=dynamic)

    def test_link_fixes_the_selector_of_the_module_instance(self):
        inner = (f'<choose ParamRefId="{MD}_R-1"><when test="1"><ComObjectRefRef RefId="{MD}_O-5_R-1"/></when>'
                 f'</choose>')
        app = self.module_program(module_ref(), inner)

        result = resolve_activation(app, {}, [5])

        assert result.assigned == {instance(MODULE, 'R-1'): '1'}
        assert result.numbers[5] is True
        assert result.sources[5] == LINK

    def test_link_fixes_the_selectors_that_lead_to_the_module_too(self):
        inner = (f'<choose ParamRefId="{MD}_R-1"><when test="1"><ComObjectRefRef RefId="{MD}_O-5_R-1"/></when>'
                 f'</choose>')
        app = self.module_program(choose(1, when(2, module_ref())), inner)

        result = resolve_activation(app, {}, [5])

        assert result.assigned == {rid(1): '2', instance(MODULE, 'R-1'): '1'}

    def test_assigned_value_before_the_module_reaches_the_module(self):
        inner = (f'<choose ParamRefId="{MD}_R-1"><when test="1"><ComObjectRefRef RefId="{MD}_O-5_R-1"/></when>'
                 f'</choose>')
        caller = f'<Assign TargetParamRefRef="{instance(MODULE, "R-1")}" Value="1"/>'
        app = self.module_program(caller + module_ref(), inner)

        result = resolve_activation(app, {}, [5])

        assert result.assigned == {}
        assert result.numbers[5] is True


class TestSizes:
    """A linked object with a captured size code needs an active reference of that size."""

    @staticmethod
    def two_sizes(first, second, *, selector='E'):
        """Object 1 has reference 1 (size `first`) when selector 1 is 0 and reference 2 (`second`) when it is 1."""
        refs = extra_object_ref(1, 2, size=second)
        app = make_app(objects=[(1, first)], static=declare(mem(1, selector)), refs=refs,
                       dynamic=choose(1, when(0, obj(1, 1)), when(1, obj(1, 2))))
        return app

    def test_size_code_picks_the_reference_of_that_size(self):
        app = self.two_sizes('1 Bit', '1 Byte')

        small = resolve_activation(app, {}, [1], {1: size_code('1 Bit')})
        large = resolve_activation(app, {}, [1], {1: size_code('1 Byte')})

        assert small.assigned == {rid(1): '0'}
        assert large.assigned == {rid(1): '1'}
        assert large.sources[1] == LINK
        assert large.refs[oid(1, 2)] is True and large.refs[oid(1, 1)] is False

    def test_without_size_code_both_references_stay_possible(self):
        app = self.two_sizes('1 Bit', '1 Byte')

        assert resolve_activation(app, {}, [1]).assigned == {}
        assert resolve_activation(app, {}, [1], {}).assigned == {}

    def test_size_of_an_unlinked_object_proves_nothing(self):
        app = self.two_sizes('1 Bit', '1 Byte')

        result = resolve_activation(app, {}, [], {1: size_code('1 Byte')})

        assert result.assigned == {}

    def test_size_code_without_a_matching_reference_is_a_conflict(self):
        app = self.two_sizes('1 Bit', '1 Byte')

        result = resolve_activation(app, {}, [1], {1: size_code('4 Bytes')})

        assert result.conflicts.keys() == {1}
        assert names_object(result.conflicts[1], 1)
        assert result.numbers[1] is None
        assert result.sources == {1: CONFLICT}
        assert result.assigned == {}

    @pytest.mark.parametrize(('held', 'expected', 'accepted'), [
        (0, '14 Bytes', False),
        (0, '15 Bytes', True),
        (0, '49 Bytes', True),
        (0, '50 Bytes', False),
        (21, '15 Bytes', True),
    ])
    def test_code_zero_stands_for_objects_of_15_to_49_bytes(self, held, expected, accepted):
        """Decision K1: the ETS writes size code 0 for objects of 15 to 49 bytes."""
        app = self.two_sizes(expected, '2 Bytes')

        result = resolve_activation(app, {}, [1], {1: held})

        if accepted:
            assert result.assigned == {rid(1): '0'}
        else:
            assert result.assigned == {} and result.conflicts.keys() == {1}

    @pytest.mark.parametrize('expected', ['15 Bytes', '49 Bytes'])
    def test_other_codes_do_not_stand_for_long_objects(self, expected):
        app = self.two_sizes(expected, '2 Bytes')

        assert resolve_activation(app, {}, [1], {1: size_code('2 Bytes')}).assigned == {rid(1): '1'}

    def test_second_reference_of_the_held_size_wins_when_the_first_is_not_zero_code(self):
        app = self.two_sizes('15 Bytes', '2 Bytes')

        assert resolve_activation(app, {}, [1], {1: 8}).assigned == {rid(1): '1'}

    def test_size_is_not_checked_when_several_references_of_the_number_are_active(self):
        dynamic = obj(1, 1) + obj(1, 2) + choose(1, when(1, obj(2)))
        app = make_app(objects=[(1, '1 Bit'), 2], static=declare(mem(1)), dynamic=dynamic,
                       refs=extra_object_ref(1, 2, size='1 Byte'))

        result = resolve_activation(app, {}, [1, 2], {1: size_code('4 Bytes')})

        assert result.assigned == {rid(1): '1'}
        assert result.conflicts == {}

    def test_size_of_a_reference_that_is_not_active_is_not_compared(self):
        dynamic = choose(1, when(0, obj(1, 1)), when(1, obj(1, 2)))
        app = make_app(objects=[(1, '1 Bit')], static=declare(mem(1)), dynamic=dynamic,
                       refs=extra_object_ref(1, 2, size='1 Byte'))

        result = resolve_activation(app, {rid(1): '0'}, [1], {1: size_code('1 Bit')})

        assert result.conflicts == {}
        assert result.numbers[1] is True

    def test_size_decides_between_references_that_are_both_active_for_certain(self):
        dynamic = choose(1, when(0, obj(1, 1)), otherwise(obj(1, 2)))
        app = make_app(objects=[(1, '1 Bit')], static=declare(mem(1, 'B')), dynamic=dynamic,
                       refs=extra_object_ref(1, 2, size='1 Byte'))

        open_ = resolve_activation(app, {}, [1])
        decided = resolve_activation(app, {}, [1], {1: size_code('1 Byte')})

        assert open_.assigned == {}
        assert decided.assigned == {rid(1): '1'}
        assert decided.numbers == {1: True}
        assert decided.sources == {1: DEVICE}

    def test_size_of_an_object_with_a_certain_and_an_inactive_reference_does_not_narrow(self):
        dynamic = choose(1, when(0, obj(1, 1)), otherwise(obj(1, 1)))
        app = make_app(objects=[(1, '1 Bit')], static=declare(mem(1, 'B')), dynamic=dynamic,
                       refs=extra_object_ref(1, 2, size='1 Byte'))

        result = resolve_activation(app, {}, [1], {1: size_code('4 Bytes')})

        assert result.conflicts == {}
        assert result.numbers == {1: True}

    def test_size_of_an_object_with_one_certain_reference_does_not_narrow(self):
        dynamic = choose(1, when(0, obj(1)), otherwise(obj(1)))
        app = make_app(objects=[(1, '1 Bit')], static=declare(mem(1, 'B')), dynamic=dynamic)

        result = resolve_activation(app, {}, [1], {1: size_code('4 Bytes')})

        assert result.conflicts == {}
        assert result.numbers == {1: True}


class TestConflicts:
    """Step 5: a decoded value or a missing candidate against a linked object leaves the object unresolved."""

    def test_decoded_value_that_disables_a_linked_object(self):
        result = resolve(choose(1, when(1, obj(1)), otherwise(obj(2))), mem(1), known={rid(1): '0'}, links=[1, 2])

        assert result.conflicts.keys() == {1}
        assert names_object(result.conflicts[1], 1)
        assert result.numbers == {1: None, 2: True}
        assert result.sources == {1: CONFLICT, 2: DEVICE}
        assert result.refs == {oid(1): None, oid(2): True}
        assert result.open_numbers == frozenset()

    def test_unlinked_object_that_the_device_values_disable_is_no_conflict(self):
        result = resolve(choose(1, when(1, obj(1))), mem(1), known={rid(1): '0'}, links=[])

        assert result.conflicts == {}
        assert result.numbers[1] is False

    def test_linked_object_that_the_program_never_places_is_a_conflict(self):
        result = resolve(obj(1), links=[2])

        assert result.conflicts.keys() == {2}
        assert result.numbers == {1: True, 2: None}

    def test_objects_that_need_different_values_of_a_selector_conflict(self):
        dynamic = choose(1, when(1, obj(1)), when(2, obj(2)))

        result = resolve(dynamic, mem(1), links=[1, 2])

        assert result.conflicts.keys() == {1, 2}
        assert all(names_object(text, n) for n, text in result.conflicts.items())
        assert result.numbers == {1: None, 2: None}
        assert result.sources == {1: CONFLICT, 2: CONFLICT}
        assert result.refs == {oid(1): None, oid(2): None}
        assert result.assigned == {}

    def test_conflict_of_one_group_leaves_the_others_fixed(self):
        dynamic = choose(1, when(1, obj(1)), when(2, obj(2))) + choose(2, when(1, obj(3)))

        app = make_app(objects=(1, 2, 3), static=declare(mem(1), mem(2)), dynamic=dynamic)
        result = resolve_activation(app, {}, [1, 2, 3])

        assert result.conflicts.keys() == {1, 2}
        assert result.assigned == {rid(2): '1'}
        assert result.numbers == {1: None, 2: None, 3: True}
        assert result.sources == {1: CONFLICT, 2: CONFLICT, 3: LINK}

    def test_selectors_of_a_conflicting_group_get_no_default(self):
        dynamic = choose(1, when(1, obj(1)), when(2, obj(2)))

        result = resolve(dynamic, plain(1, value='0'), links=[1, 2])

        assert result.assigned == {}
        assert result.defaulted == frozenset()

    def test_conflict_object_is_left_out_of_the_other_searches(self):
        dynamic = choose(1, when(1, obj(1))) + choose(2, when(1, obj(2)))

        result = resolve(dynamic, mem(1), mem(2), known={rid(1): '0'}, links=[1, 2])

        assert result.conflicts.keys() == {1}
        assert result.assigned == {rid(2): '1'}
        assert result.numbers == {1: None, 2: True}

    def test_conflict_text_is_translated_for_each_kind(self):
        decoded = resolve(choose(1, when(1, obj(1))), mem(1), known={rid(1): '0'}, links=[1])
        missing = resolve(choose(1, when(1, obj(1)), when(2, obj(1)), when(0, obj(2))), mem(1), links=[1, 2])

        assert translated(decoded.conflicts[1])
        assert translated(missing.conflicts[1]) and decoded.conflicts[1].source != missing.conflicts[1].source


class TestDefaults:
    """Step 3: manufacturer defaults fill selectors without memory, while they stay consistent."""

    def test_default_of_a_selector_without_memory_decides_the_object(self):
        dynamic = choose(1, when(1, obj(1)), otherwise(obj(2)))

        result = resolve(dynamic, plain(1, value='1'))

        assert result.numbers == {1: True, 2: False}
        assert result.sources == {1: DEFAULT, 2: DEFAULT}
        assert result.assigned == {rid(1): '1'}
        assert result.defaulted == frozenset({rid(1)})
        assert result.refs == {oid(1): True, oid(2): False}

    def test_reference_value_is_the_default_before_the_parameter_value(self):
        static = static_of(['E'], [parameter(1, value='0')], [reference(1, value='1')])
        app = make_app(objects=(1, 2), static=static, dynamic=choose(1, when(1, obj(1)), otherwise(obj(2))))

        assert resolve_activation(app, {}).numbers == {1: True, 2: False}

    def test_selector_with_memory_gets_no_default(self):
        result = resolve(choose(1, when(1, obj(1))), mem(1, value='1'))

        assert result.assigned == {}
        assert result.numbers[1] is None

    def test_selector_without_default_value_stays_open(self):
        result = resolve(choose(1, when(1, obj(1))), plain(1))

        assert result.assigned == {}
        assert result.numbers[1] is None

    def test_decoded_value_wins_over_the_default(self):
        result = resolve(choose(1, when(1, obj(1)), otherwise(obj(2))), plain(1, value='1'), known={rid(1): '0'})

        assert result.numbers == {1: False, 2: True}
        assert result.assigned == {}
        assert result.sources == {1: DEVICE, 2: DEVICE}

    def test_link_evidence_wins_over_the_default(self):
        result = resolve(choose(1, when(1, obj(1)), otherwise()), plain(1, value='0'), links=[1])

        assert result.assigned == {rid(1): '1'}
        assert result.defaulted == frozenset()
        assert result.sources[1] == LINK

    def test_default_is_kept_only_while_a_valid_combination_contains_it(self):
        dynamic = (choose(1, when(1, obj(1)), otherwise(choose(2, when(1, obj(1))))) +
                   choose(3, when(1, obj(2))))

        result = resolve(dynamic, plain(1, value='0'), plain(2, value='2'), plain(3, value='1'), links=[1])

        assert result.assigned == {rid(1): '0', rid(3): '1'}
        assert result.defaulted == frozenset({rid(1), rid(3)})
        assert result.numbers[1] is None
        assert result.numbers[2] is True

    def test_default_that_disables_a_linked_object_is_dropped_and_the_object_stays_open(self):
        dynamic = choose(1, when(7, obj(1)), otherwise())

        result = resolve(dynamic, plain(1, 'U8', value='5'), links=[1])

        assert result.assigned == {}
        assert result.defaulted == frozenset()
        assert result.numbers[1] is None
        assert result.conflicts == {}

    def test_dropped_default_does_not_take_independent_defaults_along(self):
        dynamic = choose(1, when(7, obj(1)), otherwise()) + choose(2, when(1, obj(2)), otherwise())

        result = resolve(dynamic, plain(1, 'U8', value='5'), plain(2, value='1'), links=[1])

        assert result.assigned == {rid(2): '1'}
        assert result.defaulted == frozenset({rid(2)})
        assert result.numbers == {1: None, 2: True}

    def test_default_that_disables_a_linked_object_through_its_group_drops_the_group(self):
        dynamic = (choose(1, when(7, choose(3, when(1, obj(1))))) + choose(2, when(1, obj(2)), otherwise()))

        result = resolve(dynamic, plain(1, 'U8', value='5'), plain(2, value='1'), plain(3, value='1'), links=[1])

        assert rid(1) not in result.assigned
        assert result.assigned.get(rid(2)) == '1'

    def test_defaults_of_other_groups_survive_the_drop(self):
        dynamic = (choose(1, when(7, choose(3, when(1, obj(1))))) +
                   choose(2, when(1, obj(2)), otherwise(choose(4, when(1, obj(2))))))
        specs = (plain(1, 'U8', value='5'), plain(2, 'B', value='1'), plain(3, value='1'), plain(4, 'B'))

        result = resolve(dynamic, *specs, links=[1, 2])

        assert result.assigned == {rid(3): '1', rid(2): '1'}
        assert result.defaulted == frozenset({rid(2)})

    def test_all_defaults_are_dropped_when_the_disabling_one_cannot_be_named(self):
        """Assign copies a default onto a selector without default: nothing on the path can be dropped alone."""
        dynamic = assign(1, source=2) + choose(1, when(1, obj(1))) + choose(3, when(1, obj(2)))

        result = resolve(dynamic, mem(1), plain(2, value='0'), plain(3, value='1'), links=[1])

        assert result.assigned == {}
        assert result.defaulted == frozenset()

    def test_defaults_of_non_enumerable_selectors_are_taken_without_a_search(self):
        dynamic = choose(1, when(5, obj(1)), otherwise(obj(2)))

        result = resolve(dynamic, plain(1, 'U8', value='5'), links=[1])

        assert result.assigned == {rid(1): '5'}
        assert result.numbers == {1: True, 2: False}
        assert result.sources[1] == DEFAULT


class TestCombinationLimit:
    """A group of selectors is searched jointly up to COMBINATION_LIMIT combinations."""

    @staticmethod
    def chain(count, value=None):
        """Object 1 is placed only when all `count` two-valued selectors are 1."""
        dynamic = obj(1)
        for n in range(count, 0, -1):
            dynamic = choose(n, when(1, dynamic))
        specs = [plain(n, 'B', value) if value else mem(n, 'B') for n in range(1, count + 1)]
        return resolve_activation(program(dynamic, *specs, objects=(1,)), {}, [1])

    def test_limit_is_a_power_of_two_of_the_two_valued_selectors(self):
        assert COMBINATION_LIMIT == 2 ** 12

    def test_group_of_exactly_the_limit_is_searched(self):
        started = time.monotonic()

        result = self.chain(12)

        assert result.assigned == {rid(n): '1' for n in range(1, 13)}
        assert result.numbers == {1: True}
        assert time.monotonic() - started < 10

    def test_group_above_the_limit_narrows_nothing(self):
        result = self.chain(13)

        assert result.assigned == {}
        assert result.numbers == {1: None}
        assert result.conflicts == {}

    @staticmethod
    def nested(selectors, leaf, fallback=''):
        """The leaf below all `selectors` set to 1; every other value places `fallback`."""
        dynamic = leaf
        for n in reversed(selectors):
            dynamic = choose(n, when(1, dynamic), otherwise(fallback))
        return dynamic

    def test_unlinked_undecided_object_does_not_widen_the_search(self):
        dynamic = choose(1, when(1, obj(1))) + self.nested(range(1, 14), obj(2))
        app = program(dynamic, *[mem(n, 'B') for n in range(1, 14)])

        result = resolve_activation(app, {}, [1])

        assert result.assigned == {rid(1): '1'}

    def test_linked_object_that_is_certain_through_other_references_does_not_widen_the_search(self):
        dynamic = choose(1, when(1, obj(1))) + self.nested(range(1, 14), obj(2, 1), obj(2, 2))
        app = program(dynamic, *[mem(n, 'B') for n in range(1, 14)], refs=extra_object_ref(2, 2))

        result = resolve_activation(app, {}, [1, 2])

        assert result.numbers[2] is True
        assert result.assigned == {rid(1): '1'}

    def test_group_above_the_limit_does_not_stop_the_search_of_the_next_group(self):
        dynamic = self.nested(range(1, 14), obj(1)) + choose(20, when(1, obj(2)))
        specs = [mem(n, 'B') for n in range(1, 14)] + [mem(20)]

        result = resolve_activation(program(dynamic, *specs), {}, [1, 2])

        assert result.assigned == {rid(20): '1'}
        assert result.numbers == {1: None, 2: True}

    def test_group_above_the_limit_still_drops_the_defaults_that_disable_the_object(self):
        result = self.chain(13, value='0')

        assert result.assigned == {}
        assert result.defaulted == frozenset()

    def test_group_above_the_limit_keeps_defaults_that_disable_nothing(self):
        result = self.chain(13, value='1')

        assert result.numbers == {1: True}
        assert result.defaulted == frozenset(rid(n) for n in range(1, 14))


class TestSelectorDomains:
    """Only enumerations and integer ranges of fewer than 64 steps are searched."""

    @staticmethod
    def assigned_for(kind, test, *, default=None):
        dynamic = choose(1, when(test, obj(1)), otherwise())
        return resolve(dynamic, mem(1, kind), links=[1]).assigned

    def test_enumeration_values_are_the_candidates(self):
        assert self.assigned_for('E', 2) == {rid(1): '2'}

    def test_integer_range_of_64_values_is_searched(self):
        assert self.assigned_for('I63', 5) == {rid(1): '5'}

    def test_integer_range_of_65_values_is_not_searched(self):
        assert self.assigned_for('I64', 5) == {}

    def test_integer_range_is_counted_from_its_minimum(self):
        assert self.assigned_for('R50', 77) == {rid(1): '77'}

    def test_integer_range_does_not_start_at_zero_and_ends_at_its_maximum(self):
        dynamic = choose(1, when(10, obj(2)), when(11, obj(2)), otherwise(obj(1)))

        result = resolve(dynamic, mem(1, 'R12'), links=[1])

        assert result.assigned == {rid(1): '12'}

    def test_float_selector_is_not_searched(self):
        assert self.assigned_for('DPT9', 1) == {}

    def test_text_selector_is_not_searched(self):
        assert self.assigned_for('Text', 1) == {}

    def test_integer_selector_that_is_not_enumerable_still_takes_its_default(self):
        dynamic = choose(1, when(200, obj(1)), otherwise(obj(2)))

        result = resolve(dynamic, plain(1, 'U8', value='200'))

        assert result.numbers == {1: True, 2: False}


class TestInactiveEvidence:
    """`inactive` references are proven inactive by the read values: combinations that place them are dropped."""

    HIDDEN = rid(9)

    def hidden_program(self, dynamic):
        return make_app(objects=(1, 2), static=declare(mem(1), plain(9)), dynamic=dynamic)

    def test_combination_that_places_an_inactive_reference_for_certain_is_dropped(self):
        dynamic = choose(1, when(1, rr(9), obj(1)), when(2, obj(1)))
        app = self.hidden_program(dynamic)

        plain_ = resolve_activation(app, {}, [1])
        hidden = resolve_activation(app, {}, [1], inactive=frozenset({self.HIDDEN}))

        assert plain_.assigned == {}
        assert hidden.assigned == {rid(1): '2'}
        assert hidden.numbers[1] is True

    def test_inactive_reference_alone_narrows_a_selector_of_a_captured_empty_link_table(self):
        dynamic = choose(1, when(1, rr(9)), otherwise())
        app = make_app(objects=(1,), static=declare(mem(1, 'B'), plain(9)), dynamic=dynamic)

        result = resolve_activation(app, {}, [], inactive=frozenset({self.HIDDEN}))

        assert result.assigned == {rid(1): '0'}

    def test_reference_the_known_values_place_proves_nothing(self):
        dynamic = choose(1, when(1, rr(9), obj(1)), when(2, obj(1)))
        app = self.hidden_program(dynamic)

        result = resolve_activation(app, {rid(1): '1'}, [1], inactive=frozenset({self.HIDDEN}))

        assert result.conflicts == {}
        assert result.numbers[1] is True

    def test_reference_that_is_never_placed_proves_nothing(self):
        dynamic = choose(1, when(1, obj(1)), when(2, obj(1)))
        app = self.hidden_program(dynamic)

        result = resolve_activation(app, {}, [1], inactive=frozenset({self.HIDDEN}))

        assert result.assigned == {}
        assert result.conflicts == {}

    def test_reference_placed_in_every_branch_of_an_undecided_choose_is_placed_for_certain(self):
        dynamic = choose(1, when(1, rr(9), obj(1)), otherwise(rr(9)))
        app = self.hidden_program(dynamic)

        result = resolve_activation(app, {}, [1], inactive=frozenset({self.HIDDEN}))

        assert result.assigned == {rid(1): '1'}

    def test_no_combination_without_the_inactive_reference_is_a_conflict_of_the_linked_objects(self):
        dynamic = choose(1, when(1, rr(9), obj(1)))
        app = self.hidden_program(dynamic)

        result = resolve_activation(app, {}, [1], inactive=frozenset({self.HIDDEN}))

        assert result.conflicts.keys() == {1}
        assert result.numbers[1] is None

    def test_inactive_reference_below_an_assign_and_a_module_is_found(self):
        dynamic = assign(1, value='1') + choose(1, when(1, rr(9)))
        app = self.hidden_program(dynamic)

        result = resolve_activation(app, {}, [], inactive=frozenset({self.HIDDEN}))

        assert result.assigned == {}


class TestRequestedActivation:
    """The requested values over the selector values resolved for the device."""

    DYNAMIC = choose(1, when(1, obj(1)), otherwise(obj(2)))

    def device(self, value='0', *, links=None):
        app = program(self.DYNAMIC, mem(1))
        return app, resolve_activation(app, {rid(1): value}, links)

    def test_request_changes_the_numbers_and_marks_them_as_requested(self):
        app, before = self.device('0')

        after = requested_activation(app, before, {rid(1): '1'})

        assert isinstance(after, Activation)
        assert after.numbers == {1: True, 2: False}
        assert after.sources == {1: REQUEST, 2: REQUEST}
        assert after.refs == {oid(1): True, oid(2): False}
        assert before.numbers == {1: False, 2: True}

    def test_unchanged_numbers_keep_their_source(self):
        app, before = self.device('0')

        after = requested_activation(app, before, {rid(1): '0'})

        assert after.numbers == before.numbers
        assert after.sources == before.sources == {1: DEVICE, 2: DEVICE}

    def test_only_the_changed_number_is_marked(self):
        app = make_app(objects=(1, 2, 3), static=declare(mem(1)),
                       dynamic=choose(1, when(1, obj(1))) + obj(3))
        before = resolve_activation(app, {rid(1): '0'})

        after = requested_activation(app, before, {rid(1): '1'})

        assert after.sources == {1: REQUEST, 2: DEVICE, 3: DEVICE}

    def test_number_that_stays_undecided_keeps_no_source(self):
        app = program(choose(1, when(1, obj(1))), mem(1))
        before = resolve_activation(app, {})

        after = requested_activation(app, before, {})

        assert after.numbers[1] is None
        assert after.sources[1] is None

    def test_request_wins_over_a_value_fixed_by_the_links(self):
        app = program(choose(1, when(1, obj(1)), otherwise()), mem(1))
        before = resolve_activation(app, {}, [1])

        after = requested_activation(app, before, {rid(1): '0'})

        assert before.assigned == {rid(1): '1'}
        assert after.numbers == {1: False, 2: False}
        assert after.sources == {1: REQUEST, 2: DEVICE}
        assert after.assigned == before.assigned

    def test_values_fixed_by_the_links_apply_when_nothing_is_requested(self):
        app = program(choose(1, when(1, obj(1)), otherwise()), mem(1))
        before = resolve_activation(app, {}, [1])

        after = requested_activation(app, before, {})

        assert after.numbers == {1: True, 2: False}
        assert after.sources == {1: LINK, 2: DEVICE}

    def test_conflict_of_the_device_stays_unresolved(self):
        app, before = self.device('0', links=[1])

        after = requested_activation(app, before, {rid(1): '1'})

        assert after.conflicts == before.conflicts and set(after.conflicts) == {1}
        assert after.numbers[1] is None
        assert after.refs[oid(1)] is None
        assert after.sources[1] == CONFLICT
        assert after.numbers[2] is False

    def test_assigned_values_defaults_and_open_numbers(self):
        app = program(choose(1, when(1, obj(1)), otherwise(obj(2))), plain(1, value='1'))
        before = resolve_activation(app, {})

        after = requested_activation(app, before, {})

        assert after.assigned == before.assigned == {rid(1): '1'}
        assert after.defaulted == before.defaulted == frozenset({rid(1)})

    def test_certain_object_through_other_references_is_open_in_the_request(self):
        dynamic = choose(2, when(1, choose(1, when(0, obj(1, 1)), otherwise(obj(1, 2)))), otherwise(obj(1, 1)))
        app = program(dynamic, mem(1), mem(2), objects=(1,), refs=extra_object_ref(1, 2))
        before = resolve_activation(app, {rid(2): '0'})

        after = requested_activation(app, before, {rid(2): '1'})

        assert after.numbers == {1: True}
        assert after.open_numbers == frozenset({1})
        assert after.sources == {1: DEVICE}


class TestDefaultNotes:
    """A requested (de)activation that only a manufacturer default of a selector without memory decides."""

    DYNAMIC = choose(1, when(1, choose(2, when(1, obj(1)), when(0, obj(2)))), when(2, obj(2)))

    def states(self, requested, dynamic=DYNAMIC):
        app = make_app(objects=(1, 2, 3), static=declare(mem(1), plain(2, value='1')), dynamic=dynamic)
        before = resolve_activation(app, {})
        return app, before, requested_activation(app, before, requested)

    def test_activation_and_deactivation_resting_on_a_default_are_noted_in_number_order(self):
        app, before, after = self.states({rid(1): '1'})

        notes = default_notes(app, before, after, {rid(1): '1'})

        assert after.numbers[1] is True and after.numbers[2] is False
        assert [note.values['n'] for note in notes] == [1, 2]
        assert all(translated(note) for note in notes)
        assert translated(notes[0].values['change']) and translated(notes[1].values['change'])
        assert notes[0].values['change'] != notes[1].values['change']
        assert notes[0].values['change'].source == 'activation'
        assert notes[1].values['change'].source == 'deactivation'

    @pytest.mark.parametrize('selector', ['0', '2'])
    def test_request_that_decides_without_the_default_gets_no_note(self, selector):
        app, before, after = self.states({rid(1): selector})

        assert default_notes(app, before, after, {rid(1): selector}) == []

    def test_request_that_changes_nothing_gets_no_note(self):
        app, before, after = self.states({})

        assert after.numbers == before.numbers
        assert default_notes(app, before, after, {}) == []

    def test_request_that_gives_the_selector_itself_needs_no_default(self):
        requested = {rid(1): '1', rid(2): '0'}
        app, before, after = self.states(requested)

        assert after.numbers[2] is True
        assert default_notes(app, before, after, requested) == []

    def test_device_without_defaults_gets_no_note(self):
        app = program(choose(1, when(1, obj(1))), mem(1))
        before = resolve_activation(app, {})
        after = requested_activation(app, before, {rid(1): '1'})

        assert after.numbers[1] is True
        assert default_notes(app, before, after, {rid(1): '1'}) == []

    def test_values_fixed_by_the_links_are_proven_values(self):
        dynamic = choose(1, when(1, obj(1), choose(2, when(1, obj(2)), when(0, obj(3)))))
        app = make_app(objects=(1, 2, 3), static=declare(mem(1), plain(2, value='1')), dynamic=dynamic)
        before = resolve_activation(app, {}, [1])
        requested = {rid(2): '0'}
        after = requested_activation(app, before, requested)

        assert before.assigned == {rid(1): '1', rid(2): '1'}
        assert before.defaulted == frozenset({rid(2)})
        assert after.numbers[2] is False and after.numbers[3] is True
        assert default_notes(app, before, after, requested) == []

    def test_only_the_objects_that_changed_are_noted(self):
        app, before, after = self.states({rid(1): '1'}, dynamic=self.DYNAMIC + obj(3))

        notes = default_notes(app, before, after, {rid(1): '1'})

        assert after.numbers[3] is True and before.numbers[3] is True
        assert [note.values['n'] for note in notes] == [1, 2]

    def test_object_that_the_request_does_not_change_is_not_noted_although_a_default_decides_it(self):
        app, before, after = self.states({rid(1): '1'}, dynamic=self.DYNAMIC + choose(2, when(1, obj(3))))

        notes = default_notes(app, before, after, {rid(1): '1'})

        assert before.numbers[3] is True and after.numbers[3] is True
        assert before.sources[3] == DEFAULT
        assert [note.values['n'] for note in notes] == [1, 2]

    def test_request_that_leaves_a_decided_object_open_is_not_noted(self):
        open_branch = choose(1, when(1, obj(1)))
        dynamic = choose(2, when(1, assign(1, source=3), open_branch), otherwise(open_branch))
        app = make_app(objects=(1,), static=declare(mem(1), plain(2, value='0'), mem(3)), dynamic=dynamic)
        before = resolve_activation(app, {rid(1): '1'})
        requested = {rid(1): '1', rid(2): '1'}
        after = requested_activation(app, before, requested)

        assert before.numbers[1] is True and after.numbers[1] is None
        assert default_notes(app, before, after, requested) == []

    def test_object_that_stays_undecided_is_not_noted(self):
        dynamic = choose(1, when(1, choose(2, when(1, obj(1)))), when(2, obj(2))) + choose(3, when(1, obj(3)))
        app = make_app(objects=(1, 2, 3), static=declare(mem(1), plain(2, value='1'), mem(3)), dynamic=dynamic)
        before = resolve_activation(app, {})
        after = requested_activation(app, before, {rid(1): '1'})

        notes = default_notes(app, before, after, {rid(1): '1'})

        assert after.numbers[3] is None
        assert [note.values['n'] for note in notes] == [1]
