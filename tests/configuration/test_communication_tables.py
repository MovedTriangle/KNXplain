"""The mask-neutral table model: group objects, sorted group addresses and associations of one device."""
import logging

import pytest

from configuration.conftest import APP, flags, make_app, refused
from knxplain.configuration.communication_tables import (CommunicationTables, GroupObject, build_tables,
                                                          eib_easy_style, require_sending_links,
                                                          reserved_slot_associations, reset_unlinked_communication,
                                                          sending_block, sort_associations)
from knxplain.devices.table_image import FREE_SLOT

SWITCH = (0, '1 Bit', 'Low', ('communication', 'write'))
VALUE = (2, '2 Bytes', 'High', ('communication', 'read', 'transmit'))
SECOND_REF = f'{APP}_O-2_R-9'
EASY = '<Options EasyCtrlModeModeStyleEmptyGroupComTables="true"/>'


def device(**parts):
    return make_app('MV-0020', [SWITCH, VALUE], **parts)


def build(app=None, *, links=(), active=(0, 2), project=None, reset_unlinked=False, active_refs=None):
    return build_tables(app or device(), flags=project or {}, links=list(links), active=set(active),
                        reset_unlinked=reset_unlinked, active_refs=active_refs)


def tables(objects=3, associations=()):
    entries = tuple(GroupObject(n, True, flags(), 0, 0) for n in range(objects))
    return CommunicationTables(entries, (0x0801, 0x0802, 0x0803), tuple(associations), frozenset())


class TestObjectList:
    def test_the_list_index_is_the_object_number_up_to_the_highest_number(self):
        model = build()

        assert [o.number for o in model.objects] == [0, 1, 2]

    def test_a_gap_is_an_inactive_object_without_flags_at_low_priority(self):
        assert build().objects[1] == GroupObject(1, False, flags(), 3, 0)

    def test_priority_and_size_come_from_the_product(self):
        objects = build().objects

        assert (objects[0].priority, objects[0].size_code) == (3, 0)
        assert (objects[2].priority, objects[2].size_code) == (1, 8)

    def test_project_flags_apply_to_active_objects(self):
        model = build(project={0: {'write': False, 'read': True}})

        assert model.objects[0].flags == flags('communication', 'read')

    def test_inactive_objects_keep_the_product_flags(self):
        model = build(active=(2,), project={0: {'write': False, 'read': True}})

        assert model.objects[0].active is False
        assert model.objects[0].flags == flags('communication', 'write')

    def test_without_an_active_ref_the_last_ref_of_a_number_applies(self):
        app = device(refs=f'<ComObjectRef Id="{SECOND_REF}" RefId="{APP}_O-2" Priority="Alert" ObjectSize="4 Bytes"/>')

        assert (build(app).objects[2].priority, build(app).objects[2].size_code) == (2, 10)

    def test_the_active_ref_of_a_number_decides_priority_and_size(self):
        app = device(refs=f'<ComObjectRef Id="{SECOND_REF}" RefId="{APP}_O-2" Priority="Alert" ObjectSize="4 Bytes"/>')

        model = build(app, active_refs={2: f'{APP}_O-2_R-1'})

        assert (model.objects[2].priority, model.objects[2].size_code) == (1, 8)

    @pytest.mark.parametrize('ref', [f'{APP}_O-0_R-1', f'{APP}_O-9_R-1'])
    def test_an_active_ref_of_another_or_no_object_is_refused(self, ref):
        with refused():
            build(active_refs={2: ref})

    def test_an_application_without_objects_has_an_empty_list(self):
        assert build(make_app('MV-0020'), active=()).objects == ()

    def test_an_active_object_that_the_application_lacks_is_refused(self):
        with refused():
            build(active=(0, 5))


class TestAddressesAndAssociations:
    def test_addresses_are_sorted_ascending_without_duplicates(self):
        model = build(links=[(2, '1/0/9', True), (0, '1/0/3', True), (2, '1/0/3', False)])

        assert model.addresses == (0x0803, 0x0809)

    def test_associations_follow_the_object_number_then_the_link_order(self):
        model = build(links=[(2, '1/0/9', True), (0, '1/0/3', True), (2, '1/0/3', False)])

        assert model.associations == ((0, 0, True), (1, 2, True), (0, 2, False))

    def test_links_of_inactive_objects_are_dropped(self):
        model = build(active=(0,), links=[(2, '1/0/9', True), (0, '1/0/3', True)])

        assert (model.addresses, model.associations) == ((0x0803,), ((0, 0, True),))

    def test_a_repeated_link_appears_once(self):
        model = build(links=[(0, '1/0/3', True), (0, '1/0/3', True)])

        assert model.associations == ((0, 0, True),)

    def test_no_address_is_a_group_responder(self):
        assert build(links=[(0, '1/0/3', True)]).responders == frozenset()


class TestSendingLinks:
    def test_an_object_without_a_sending_link_sends_on_its_first_new_link(self):
        model = build(links=[(0, '1/0/1', False), (0, '1/0/2', None), (0, '1/0/3', None)])

        assert [sending for _, _, sending in model.associations] == [False, True, False]

    def test_a_known_sending_link_keeps_new_links_silent(self):
        model = build(links=[(0, '1/0/1', None), (0, '1/0/2', True)])

        assert [sending for _, _, sending in model.associations] == [False, True]

    def test_without_a_new_link_no_link_becomes_sending(self):
        model = build(links=[(0, '1/0/1', False), (0, '1/0/2', False)])

        assert [sending for _, _, sending in model.associations] == [False, False]

    def test_each_object_chooses_its_own_sending_link(self):
        model = build(links=[(0, '1/0/1', None), (2, '1/0/1', None)])

        assert model.associations == ((0, 0, True), (0, 2, True))


class TestCommunicationFlag:
    def test_resetting_clears_the_flag_of_unlinked_objects_only(self):
        model = build(links=[(0, '1/0/1', True)], reset_unlinked=True)

        assert model.objects[0].flags['communication'] is True
        assert model.objects[2].flags['communication'] is False

    def test_without_reset_unlinked_objects_keep_the_flag(self):
        assert build(reset_unlinked=False).objects[2].flags['communication'] is True

    def test_a_link_does_not_switch_a_cleared_flag_on(self):
        model = build(links=[(0, '1/0/1', True)], project={0: {'communication': False}}, reset_unlinked=True)

        assert model.objects[0].flags['communication'] is False

    def test_the_eib_easy_option_sets_the_flag_when_no_object_is_active(self):
        model = build(device(static=EASY), active=(), reset_unlinked=True)

        assert [o.flags['communication'] for o in model.objects] == [True, True, True]

    def test_other_fields_stay_when_the_communication_flag_changes(self):
        model = build(reset_unlinked=True)

        assert model.objects[2] == GroupObject(2, True, flags('read', 'transmit'), 1, 8)


class TestEibEasyStyle:
    @pytest.mark.parametrize('value', ['true', '1'])
    def test_the_option_applies_without_active_objects(self, value):
        app = device(static=f'<Options EasyCtrlModeModeStyleEmptyGroupComTables="{value}"/>')

        assert eib_easy_style(app, [GroupObject(0, False, flags(), 0, 0)])

    def test_an_active_object_ends_the_eib_easy_style(self):
        assert not eib_easy_style(device(static=EASY), [GroupObject(0, True, flags(), 0, 0)])

    @pytest.mark.parametrize('static', ['', '<Options/>',
                                        '<Options EasyCtrlModeModeStyleEmptyGroupComTables="false"/>'])
    def test_without_the_option_there_is_no_eib_easy_style(self, static):
        assert not eib_easy_style(device(static=static), [])


class TestResetUnlinked:
    def test_the_rule_applies_without_an_ex_factory_image(self):
        assert reset_unlinked_communication(device()) is True

    def test_an_ex_factory_image_is_refused(self):
        app = device()
        app.has_ex_factory_image = True

        with refused():
            reset_unlinked_communication(app)


class TestReservedSlots:
    def test_entry_i_holds_the_sending_association_of_object_i(self):
        result = reserved_slot_associations(tables(3, [(1, 2, True), (0, 0, True)]))

        assert result == [(0, 0), (FREE_SLOT, 1), (1, 2)]

    def test_non_sending_associations_are_appended_or_fill_free_slots(self):
        result = reserved_slot_associations(tables(3, [(0, 0, True), (1, 1, False), (0, 2, False)]))

        assert result == [(0, 0), (1, 1), (FREE_SLOT, 2), (0, 2)]

    def test_a_free_slot_takes_no_address_that_a_reserved_slot_holds(self):
        result = reserved_slot_associations(tables(2, [(0, 0, True), (0, 0, False)]))

        assert result == [(0, 0), (FREE_SLOT, 1), (0, 0)]

    def test_the_free_slot_check_compares_addresses_not_object_numbers(self):
        result = reserved_slot_associations(tables(3, [(1, 0, True), (1, 2, False), (0, 2, False)]))

        assert result == [(1, 0), (0, 2), (FREE_SLOT, 2), (1, 2)]

    def test_a_second_sending_association_is_logged_and_appended(self, caplog):
        with caplog.at_level(logging.ERROR, logger='knxplain'):
            result = reserved_slot_associations(tables(1, [(0, 0, True), (1, 0, True)]))

        assert result == [(0, 0), (1, 0)]
        assert any(record.levelno == logging.ERROR for record in caplog.records)


class TestAssociationOrder:
    def test_sorting_puts_sending_first_then_object_then_address(self):
        rows = [(2, 1, False), (0, 2, True), (1, 1, False), (5, 0, False), (3, 1, True)]

        assert sort_associations(rows) == ((3, 1, True), (0, 2, True), (5, 0, False), (1, 1, False), (2, 1, False))

    def test_the_sending_block_ends_at_a_repeated_object(self):
        result = sending_block([(0, 1, False), (1, 2, False), (0, 1, False)])

        assert result == ((0, 1, True), (1, 2, True), (0, 1, False))

    def test_the_sending_block_ends_at_a_repeated_object_with_a_higher_index(self):
        result = sending_block([(1, 1, False), (0, 2, False), (2, 1, False), (2, 2, False)])

        assert [sending for _, _, sending in result] == [True, True, False, False]

    def test_an_object_behind_a_descent_is_outside_the_sending_block(self):
        with refused():
            sending_block([(0, 1, False), (0, 3, False), (0, 2, False)])

    def test_a_linked_object_outside_the_sending_block_is_refused(self):
        with refused():
            sending_block([(1, 2, False), (0, 1, False)])

    def test_require_sending_links_accepts_covered_objects(self):
        require_sending_links({1, 2}, {1, 2, 3})

    def test_require_sending_links_refuses_a_missing_object(self):
        with refused():
            require_sending_links({1, 2}, {1})
