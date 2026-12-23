"""Tests of `projects.matrix`: the sender x receiver matrix of the planning board."""
import gc

import pytest

from devices.profile_data import SWITCH_DPT
from downloads.ids import safe_id
from knxplain.projects import matrix
from knxplain.projects.matrix import (
    INCOMPATIBLE, LINKED, MAX_LIMIT, POSSIBLE, _axes, _cell, _check_objects, _col, _devices_in, _has_open_cell,
    _joining_conflict, _links, _main_type, _row, _sorted, _trades, _type_conflict, _units, build_matrix)
from projects.linking_data import LEVEL_DPT, TEMPERATURE_DPT, House, fresh_caches, german, home, info, planned, says  # noqa: F401
from configuration.conftest import refused
from knxplain.projects.model import ProjectModel


def built_in_trades():
    from knxplain.projects.function_templates import trades
    return trades()


def cell_key(sender, receiver):
    return f'{sender}|{receiver}'


def linked_home(address='1/1/1'):
    """`home()` where the kitchen button and the first channel share an address."""
    house, n = home()
    house.group(address, 'Licht Kueche')
    for oid in (n.key, n.channels[0]):
        house.objects[oid]['group_address_links'] = [address]
    return house, n


class TestMainType:
    @pytest.mark.parametrize('label,main', [('1.001', '1'), ('9', '9'), ('14.056', '14'), ('', '')])
    def test_the_main_type_is_the_part_before_the_dot(self, label, main):
        assert _main_type(label) == main


class TestAxes:
    def test_sensor_objects_are_rows_and_actuator_objects_are_columns(self):
        house, n = home()

        rows, cols = _axes(house.model(), None)

        assert [o.id for o in rows] == [n.key, n.key_living]
        assert [o.id for o in cols] == [*n.channels, n.status]

    def test_a_room_keeps_only_the_rows_of_its_devices_and_every_column(self):
        house, n = home()

        rows, cols = _axes(house.model(), n.kitchen)

        assert [o.id for o in rows] == [n.key]
        assert len(cols) == 5

    def test_a_floor_includes_the_rooms_below_it(self):
        house, n = home()

        rows, _ = _axes(house.model(), n.ground)

        assert [o.id for o in rows] == [n.key, n.key_living]

    def test_a_floor_without_devices_gives_no_row(self):
        house, n = home()

        rows, cols = _axes(house.model(), n.upper)

        assert rows == [] and len(cols) == 5

    def test_a_device_without_a_room_is_in_no_space(self):
        house, n = home()
        loose = house.sensor(9, 'Lose')
        house.sends(loose, 'O-1', 1)

        rows, _ = _axes(house.model(), n.ground)

        assert f'{loose}/O-1' not in [o.id for o in rows]

    def test_without_a_space_the_device_without_a_room_is_a_row(self):
        house, n = home()
        loose = house.sensor(9, 'Lose')
        house.sends(loose, 'O-1', 1)

        rows, _ = _axes(house.model(), None)

        assert f'{loose}/O-1' in [o.id for o in rows]

    def test_a_trade_keeps_the_objects_that_the_functions_of_the_trade_bind(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        model, _ = planned(model, name='Mehr', room=n.kitchen, bindings={'switch': [n.channels[1], n.key]})

        rows, cols = _axes(model, None, 1)

        assert {o.id for o in rows} == {n.key} and {o.id for o in cols} == {n.channels[0], n.channels[1]}
        assert _axes(house.model(), None, 1) == ([], [])

    def test_a_trade_without_functions_leaves_nothing(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})

        assert _axes(model, None, 2) == ([], [])

    def test_trade_0_is_a_trade_like_any_other(self):
        house, n = home()
        model, _ = planned(house.model(), 'central', 'Alles aus', scope='central',
                           bindings={'command': [n.channels[0]]})

        rows, cols = _axes(model, None, 0)

        assert [o.id for o in cols] == [n.channels[0]]

    def test_the_room_and_the_trade_cut_together(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.001'},
                           bindings={'switch': [n.channels[0]], 'switch_status': [n.key]})

        assert [o.id for o in _axes(model, n.kitchen, 1)[0]] == [n.key]
        assert _axes(model, n.living, 1)[0] == []

    def test_the_axes_are_sorted_by_room_device_number_and_id(self):
        house, n = home()
        first = house.sensor(9, 'Aaa', n.living)
        house.sends(first, 'O-2', 2)
        house.sends(first, 'O-1', 1)
        second = house.sensor(10, 'Aaa', n.kitchen)
        house.sends(second, 'O-1', 1)

        rows, _ = _axes(house.model(), None)

        assert [(o.location, o.device_name, o.number) for o in rows] == [
            (('EG', 'Kueche'), 'Aaa', 1), (('EG', 'Kueche'), 'Taster Kueche', 1), (('EG', 'Wohnen'), 'Aaa', 1),
            (('EG', 'Wohnen'), 'Aaa', 2), (('EG', 'Wohnen'), 'Taster Wohnen', 1)]


class TestSorted:
    def test_the_location_comes_first_then_the_device_name_the_number_and_the_id(self):
        a = info('b/O-1', name='B', number=1, location=('Z',))
        b = info('a/O-2', name='B', number=2, location=('A',))
        c = info('a/O-1', name='A', number=3, location=('A',))
        d = info('c/O-1', name='A', number=3, location=('A',))
        e = info('a/O-0', name='A', number=1, location=('A',))

        assert [o.id for o in _sorted([a, b, c, d, e])] == ['a/O-0', 'a/O-1', 'c/O-1', 'a/O-2', 'b/O-1']


class TestDevicesIn:
    def test_a_space_holds_its_own_devices_and_those_below_it(self):
        house, n = home()

        assert _devices_in(house.model(), n.kitchen) == {n.button}
        assert _devices_in(house.model(), n.ground) == {n.button, n.button_living}
        assert _devices_in(house.model(), n.building) == {n.button, n.button_living}

    def test_a_space_that_does_not_exist_is_refused(self):
        house, n = home()

        with refused():
            _devices_in(house.model(), 'missing')

    def test_a_space_without_devices_gives_an_empty_set(self):
        house, n = home()

        assert _devices_in(house.model(), n.bath) == set()


class TestUnits:
    def test_the_objects_of_each_trade_are_collected(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.channels[1]]})

        found = _units(model)

        assert found['objects'] == {1: {n.channels[0], n.channels[1]}}
        assert found['counts'] == {1: 1}

    def test_every_function_of_a_trade_is_counted(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        model, _ = planned(model, name='Zwei', room=n.kitchen, bindings={'switch': [n.channels[1]]})

        found = _units(model)

        assert found['counts'] == {1: 2}
        assert found['objects'] == {1: {n.channels[0], n.channels[1]}}

    def test_the_answer_is_kept_per_model(self):
        house, n = home()
        model = house.model()

        assert _units(model) is _units(model)
        assert _units(model) is not _units(house.model())

    def test_a_model_that_is_gone_leaves_no_entry(self):
        house, n = home()
        model = house.model()
        _units(model)
        assert len(matrix._UNITS) == 1

        del model
        gc.collect()

        assert len(matrix._UNITS) == 0

    def test_the_owner_of_an_address_is_the_function_with_a_role_on_it(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                              bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})

        assert _units(model)['owner'] == {'1/0/10': plan.function['id'], '1/0/11': plan.function['id']}

    def test_a_project_without_functions_has_empty_answers(self):
        house, n = home()

        assert _units(house.model()) == {'objects': {}, 'owner': {}, 'counts': {}}


class TestTrades:
    def test_every_trade_of_the_project_is_listed_with_the_number_of_functions(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        model, _ = planned(model, name='Zwei', room=n.kitchen, bindings={'switch': [n.channels[1]]})

        found = _trades(model)

        assert [t['id'] for t in found] == list(range(12))
        assert {t['id']: t['functions'] for t in found} == {**{i: 0 for i in range(12)}, 1: 2}
        assert all(t['name'] for t in found)

    def test_the_names_come_from_the_function_groups_of_the_project(self):
        house, n = home()
        house.extra['function_groups'] = {'a' * 32: {'id': 'a' * 32, 'name': 'Meine Beleuchtung', 'main_group': 1,
                                                     'entries': []}}

        assert _trades(house.model()) == [{'id': 1, 'name': 'Meine Beleuchtung', 'functions': 0}]

    def test_a_group_without_a_name_falls_back_to_the_name_of_the_built_in_trade(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        raw = model.project_data()
        raw['function_groups'] = {'b' * 32: {'id': 'b' * 32, 'name': 'Wetter', 'main_group': 6, 'entries': []}}
        found = _trades(ProjectModel(raw))

        assert [(t['id'], t['functions']) for t in found] == [(1, 1), (6, 0)]
        assert found[0]['name'] == built_in_trades()[1] and found[1]['name'] == 'Wetter'

    def test_a_trade_that_only_a_function_uses_and_that_has_no_built_in_name_is_numbered(self, german):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})
        raw = model.project_data()
        raw['function_units'][next(iter(raw['function_units']))]['trade'] = 25
        raw['function_groups'] = {'b' * 32: {'id': 'b' * 32, 'name': 'Wetter', 'main_group': 6, 'entries': []}}
        raw['group_addresses'] = {k: v for k, v in raw['group_addresses'].items() if k != '1/0/10'} | {
            '25/0/10': raw['group_addresses']['1/0/10']}
        raw['communication_objects'][n.channels[0]]['group_address_links'] = ['25/0/10']
        raw['function_units'][next(iter(raw['function_units']))]['roles']['switch']['address'] = '25/0/10'
        found = {t['id']: t for t in _trades(ProjectModel(raw))}

        assert found[25]['functions'] == 1
        assert says(found[25]['name'], 'Trade {number}') and '25' in found[25]['name']


class TestCell:
    def test_two_free_fitting_objects_can_be_linked(self):
        house, n = home()
        model = house.model()

        state = _cell(model, model.objects[n.key], model.objects[n.channels[0]], {})

        assert state == (POSSIBLE, '')

    def test_a_pair_with_a_shared_address_is_linked_and_names_the_address(self):
        house, n = linked_home()
        model = house.model()

        state, reason = _cell(model, model.objects[n.key], model.objects[n.channels[0]], {})

        assert state == LINKED
        assert '1/1/1' in reason and 'Licht Kueche' in reason

    def test_the_reason_of_a_linked_cell_is_a_translated_text(self, german):
        house, n = linked_home()
        model = house.model()

        _, reason = _cell(model, model.objects[n.key], model.objects[n.channels[0]], {})

        assert says(reason, 'Connected via {address} “{name}”.')

    def test_the_first_shared_address_of_the_sender_is_named(self):
        house, n = linked_home()
        house.group('2/2/2', 'Zweite')
        for oid in (n.key, n.channels[0]):
            house.objects[oid]['group_address_links'] = ['2/2/2', '1/1/1']
        model = house.model()

        _, reason = _cell(model, model.objects[n.key], model.objects[n.channels[0]], {})

        assert '2/2/2' in reason and '1/1/1' not in reason

    def test_a_receiver_without_the_write_flag_is_incompatible_with_the_reason_from_the_check(self, german):
        house, n = home()
        model = house.model()

        state, reason = _cell(model, model.objects[n.key], model.objects[n.status], {})

        assert state == INCOMPATIBLE
        assert says(reason, 'Direction: {errors}')
        assert 'Status' in reason

    def test_the_direction_is_checked_before_the_shared_address(self):
        house, n = linked_home()
        model = house.model()

        state, _ = _cell(model, model.objects[n.channels[0]], model.objects[n.key], {})

        assert state == INCOMPATIBLE

    def test_all_direction_errors_are_named(self):
        house, n = home()
        model = house.model()

        sender, receiver = model.objects[n.channels[0]], model.objects[n.key]

        _, reason = _cell(model, sender, receiver, {})

        errors = _check_objects(sender, receiver)
        assert len(errors) == 2
        assert reason.values == {'errors': f'{errors[0]} {errors[1]}'}
        assert 'Taster Kueche' in reason and 'Aktor' in reason

    def test_two_free_objects_with_types_that_do_not_fit_are_incompatible_with_the_reason(self, german):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)
        model = house.model()

        state, reason = _cell(model, model.objects[f'{n.button}/O-9'], model.objects[n.channels[0]], {})

        assert state == INCOMPATIBLE
        assert says(reason, 'Data types do not fit together: {sender} and {receiver}.')

    def test_the_memo_answers_for_the_same_types_without_asking_again(self):
        house, n = home()
        model = house.model()
        sender, receiver = model.objects[n.key], model.objects[n.channels[0]]
        memo = {(sender.dpts, receiver.dpts): 'remembered'}

        assert _cell(model, sender, receiver, memo) == (INCOMPATIBLE, 'remembered')

    def test_the_memo_is_filled_with_the_answer_for_the_types(self):
        house, n = home()
        model = house.model()
        sender, receiver = model.objects[n.key], model.objects[n.channels[0]]
        memo = {}

        _cell(model, sender, receiver, memo)

        assert memo == {(('1.001',), ('1.001',)): None}

    def test_a_remembered_answer_is_not_used_for_other_types(self):
        house, n = home()
        model = house.model()
        sender, receiver = model.objects[n.key], model.objects[n.channels[0]]
        memo = {((), ()): 'other', (sender.dpts,): 'other'}

        assert _cell(model, sender, receiver, memo) == (POSSIBLE, '')


class TestTypeConflict:
    def test_an_object_joining_an_address_of_another_main_type_conflicts(self, german):
        house, n = linked_home()
        house.group('1/1/1', 'Licht', TEMPERATURE_DPT)
        house.sends(n.button_living, 'O-9', 9, dpt=SWITCH_DPT)
        model = house.model()

        reason = _type_conflict(model, model.objects[f'{n.button_living}/O-9'], model.objects[n.channels[0]], {})

        assert says(reason, 'Data type: {address} has {declared}, the object {own}.')

    def test_another_subtype_of_the_same_main_type_is_no_conflict(self):
        house, n = linked_home()
        house.group('1/1/1', 'Licht', {'main': 1, 'sub': 2})
        model = house.model()

        assert _type_conflict(model, model.objects[n.key], model.objects[n.channels[1]], {}) is None

    def test_free_objects_with_the_same_main_type_are_no_conflict(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt={'main': 1, 'sub': 2})
        model = house.model()

        assert _type_conflict(model, model.objects[f'{n.button}/O-9'], model.objects[n.channels[0]], {}) is None


class TestJoiningConflict:
    def test_an_address_that_the_project_does_not_list_is_no_conflict(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, links=['9/9/9'])
        house.receives(n.actuator, 'O-9', 9)
        raw = house.raw()
        del raw['group_addresses']['9/9/9']
        model = ProjectModel(raw)

        assert _joining_conflict(model, model.objects[f'{n.button}/O-9'], model.objects[f'{n.actuator}/O-9']) is None

    @staticmethod
    def joined(declared, own, *, sender_has=True):
        house, n = home()
        house.group('1/1/1', 'Licht', declared)
        house.sends(n.button, 'O-9', 9, dpt=own, links=['1/1/1'] if sender_has else [])
        house.receives(n.actuator, 'O-9', 9, dpt=own, links=[] if sender_has else ['1/1/1'])
        model = house.model()
        return model, model.objects[f'{n.button}/O-9'], model.objects[f'{n.actuator}/O-9']

    def test_a_receiver_that_joins_the_address_of_the_sender_is_checked(self, german):
        model, sender, receiver = self.joined(TEMPERATURE_DPT, SWITCH_DPT, sender_has=True)

        reason = _joining_conflict(model, sender, receiver)

        assert says(reason, 'Data type: {address} has {declared}, the object {own}.')
        assert reason.values == {'address': '1/1/1', 'declared': '9.001', 'own': '1.001'}

    def test_a_sender_that_joins_names_its_own_type(self):
        model, sender, receiver = self.joined(TEMPERATURE_DPT, SWITCH_DPT, sender_has=False)

        reason = _joining_conflict(model, sender, receiver)

        assert reason.values == {'address': '1/1/1', 'declared': '9.001', 'own': '1.001'}

    @pytest.mark.parametrize('declared', [(1, 1), (1, 2), None], ids=safe_id)
    def test_a_fitting_or_unknown_type_is_no_conflict(self, declared):
        """The declared type of the address is (main, sub) or none."""
        model, sender, receiver = self.joined(None if declared is None else {'main': declared[0], 'sub': declared[1]},
                                              dict(SWITCH_DPT))

        assert _joining_conflict(model, sender, receiver) is None

    def test_an_object_without_a_declared_type_is_no_conflict(self):
        model, sender, receiver = self.joined(TEMPERATURE_DPT, None)

        assert _joining_conflict(model, sender, receiver) is None

    def test_one_of_several_declared_types_may_be_the_type_of_the_address(self):
        house, n = home()
        house.group('1/1/1', 'Licht', SWITCH_DPT)
        house.sends(n.button, 'O-9', 9, links=['1/1/1'])
        house.receives(n.actuator, 'O-9', 9)
        house.objects[f'{n.actuator}/O-9']['dpts'] = [TEMPERATURE_DPT, SWITCH_DPT]
        model = house.model()

        assert _joining_conflict(model, model.objects[f'{n.button}/O-9'], model.objects[f'{n.actuator}/O-9']) is None

    def test_the_first_of_several_declared_types_is_named(self):
        house, n = home()
        house.group('1/1/1', 'Licht', TEMPERATURE_DPT)
        house.sends(n.button, 'O-9', 9, links=['1/1/1'])
        house.receives(n.actuator, 'O-9', 9)
        house.objects[f'{n.actuator}/O-9']['dpts'] = [SWITCH_DPT, LEVEL_DPT]
        model = house.model()

        reason = _joining_conflict(model, model.objects[f'{n.button}/O-9'], model.objects[f'{n.actuator}/O-9'])

        assert reason.values['own'] == '1.001'


class TestRowAndColumn:
    def test_a_row_names_object_device_and_room(self):
        house, n = home()
        obj = house.model().objects[n.key]

        assert _row(obj) == {'id': n.key, 'name': 'Taster Kueche', 'sub': obj.label, 'room': 'EG › Kueche'}

    def test_a_column_also_names_its_types(self):
        house, n = home()
        obj = house.model().objects[n.channels[0]]
        obj_two = house.model().objects[n.status]

        assert _col(obj) == {'id': n.channels[0], 'name': 'Aktor', 'sub': obj.label, 'room': '', 'tag': '1.001'}
        assert _col(obj_two)['tag'] == '1.011'

    def test_several_types_are_joined_with_a_comma(self):
        house, n = home()
        house.objects[n.channels[0]]['dpts'] = [SWITCH_DPT, {'main': 1, 'sub': 2}]

        assert _col(house.model().objects[n.channels[0]])['tag'] == '1.001, 1.002'

    def test_an_object_without_a_type_has_an_empty_tag(self):
        house, n = home()
        house.objects[n.channels[0]]['dpts'] = []

        assert _col(house.model().objects[n.channels[0]])['tag'] == ''


class TestLinks:
    def test_a_linked_cell_names_its_address_and_an_empty_owner(self):
        house, n = linked_home()
        model = house.model()
        cells = {cell_key(n.key, n.channels[0]): LINKED}

        found = _links(model, [model.objects[n.key]], [model.objects[n.channels[0]]], cells)

        assert found == {cell_key(n.key, n.channels[0]): {'address': '1/1/1', 'function_id': ''}}

    def test_a_cell_that_is_not_linked_has_no_entry(self):
        house, n = linked_home()
        model = house.model()
        cells = {cell_key(n.key, n.channels[0]): POSSIBLE}

        assert _links(model, [model.objects[n.key]], [model.objects[n.channels[0]]], cells) == {}

    def test_the_owning_function_is_named(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                              bindings={'switch': [n.channels[0], n.key]})
        cells = {cell_key(n.key, n.channels[0]): LINKED}

        found = _links(model, [model.objects[n.key]], [model.objects[n.channels[0]]], cells)

        assert found[cell_key(n.key, n.channels[0])] == {'address': '1/0/10', 'function_id': plan.function['id']}

    def test_only_the_cells_of_the_page_are_listed(self):
        house, n = linked_home()
        model = house.model()
        cells = {cell_key(n.key, n.channels[0]): LINKED, cell_key(n.key_living, n.channels[0]): LINKED}

        found = _links(model, [model.objects[n.key]], [model.objects[n.channels[0]]], cells)

        assert list(found) == [cell_key(n.key, n.channels[0])]

    def test_the_first_shared_address_of_the_sender_is_named(self):
        house, n = linked_home()
        house.group('2/2/2', 'Zweite')
        house.objects[n.key]['group_address_links'] = ['2/2/2', '1/1/1']
        house.objects[n.channels[0]]['group_address_links'] = ['1/1/1', '2/2/2']
        model = house.model()
        cells = {cell_key(n.key, n.channels[0]): LINKED}

        found = _links(model, [model.objects[n.key]], [model.objects[n.channels[0]]], cells)

        assert found[cell_key(n.key, n.channels[0])]['address'] == '2/2/2'


class TestHasOpenCell:
    def test_a_sender_with_a_possible_receiver_has_an_open_cell(self):
        house, n = home()
        model = house.model()

        assert _has_open_cell(model, model.objects[n.key], [model.objects[n.channels[0]]], {})

    def test_a_sender_whose_receivers_are_all_linked_has_none(self):
        house, n = linked_home()
        model = house.model()

        assert not _has_open_cell(model, model.objects[n.key], [model.objects[n.channels[0]]], {})

    def test_an_object_that_does_not_send_has_none(self):
        house, n = home()
        model = house.model()

        assert not _has_open_cell(model, model.objects[n.channels[1]], [model.objects[n.channels[0]]], {})

    def test_one_possible_receiver_among_incompatible_ones_is_enough(self):
        house, n = home()
        model = house.model()
        receivers = [model.objects[n.status], model.objects[n.channels[0]]]

        assert _has_open_cell(model, model.objects[n.key], receivers, {})

    def test_without_receivers_there_is_none(self):
        house, n = home()
        model = house.model()

        assert not _has_open_cell(model, model.objects[n.key], [], {})


class TestBuildMatrix:
    def test_rows_columns_and_cells_of_a_small_project(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 0, 10)

        assert [r['id'] for r in result['rows']] == [n.key, n.key_living]
        assert [c['id'] for c in result['cols']] == [*n.channels, n.status]
        assert (result['total_rows'], result['total_cols']) == (2, 5)
        assert len(result['cells']) == 10
        assert result['cells'][cell_key(n.key, n.channels[0])] == POSSIBLE
        assert result['cells'][cell_key(n.key_living, n.status)] == INCOMPATIBLE

    def test_only_the_reasons_of_cells_with_a_reason_are_listed(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 0, 10)

        assert set(result['reasons']) == {cell_key(n.key, n.status), cell_key(n.key_living, n.status)}

    def test_a_linked_cell_has_its_reason_and_its_link(self):
        house, n = linked_home()

        result = build_matrix(house.model(), None, False, 0, 10)

        key = cell_key(n.key, n.channels[0])
        assert result['cells'][key] == LINKED
        assert '1/1/1' in result['reasons'][key]
        assert result['links'] == {key: {'address': '1/1/1', 'function_id': ''}}

    def test_the_trades_of_the_project_are_listed(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 0, 10)

        assert result['trades'] == _trades(house.model())

    def test_the_rows_are_paged_by_offset_and_limit(self):
        house, n = home()

        first = build_matrix(house.model(), None, False, 0, 1)
        second = build_matrix(house.model(), None, False, 1, 1)
        beyond = build_matrix(house.model(), None, False, 2, 1)

        assert [r['id'] for r in first['rows']] == [n.key]
        assert [r['id'] for r in second['rows']] == [n.key_living]
        assert beyond['rows'] == [] and beyond['cells'] == {}
        assert first['total_rows'] == second['total_rows'] == beyond['total_rows'] == 2

    def test_the_columns_are_paged_by_the_column_offset_and_the_same_limit(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 0, 2, col_offset=3)

        assert [c['id'] for c in result['cols']] == [n.channels[3], n.status]
        assert len(result['cells']) == 4 and result['total_cols'] == 5

    def test_the_column_offset_does_not_move_the_rows(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 0, 10, col_offset=4)

        assert len(result['rows']) == 2 and len(result['cols']) == 1

    def test_the_offset_does_not_move_the_columns(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 1, 10)

        assert len(result['rows']) == 1 and len(result['cols']) == 5

    def test_the_limit_cuts_rows_and_columns(self):
        house, n = home()

        result = build_matrix(house.model(), None, False, 0, 1)

        assert len(result['rows']) == 1 and len(result['cols']) == 1 and len(result['cells']) == 1

    @pytest.mark.parametrize('limit', [1, MAX_LIMIT])
    def test_the_limit_may_be_1_or_the_maximum(self, limit):
        house, n = home()

        assert build_matrix(house.model(), None, False, 0, limit)['total_rows'] == 2

    @pytest.mark.parametrize('limit', [0, MAX_LIMIT + 1, -1])
    def test_a_limit_outside_1_to_60_is_refused(self, limit):
        house, n = home()

        with refused() as caught:
            build_matrix(house.model(), None, False, 0, limit)

        assert caught.value.args[0].values == {'maximum': 60}

    def test_the_maximum_limit_is_sixty(self):
        assert MAX_LIMIT == 60

    @pytest.mark.parametrize('offset,col_offset', [(-1, 0), (0, -1), (-5, -5)])
    def test_a_negative_offset_is_refused(self, offset, col_offset):
        house, n = home()

        with refused():
            build_matrix(house.model(), None, False, offset, 5, col_offset=col_offset)

    def test_an_offset_of_zero_is_allowed(self):
        house, n = home()

        assert build_matrix(house.model(), None, False, 0, 5, col_offset=0)['total_rows'] == 2

    @pytest.mark.parametrize('trade', [0, 31])
    def test_the_trade_may_be_0_or_31(self, trade):
        house, n = home()

        assert build_matrix(house.model(), None, False, 0, 5, trade=trade)['rows'] == []

    @pytest.mark.parametrize('trade', [-1, 32])
    def test_a_trade_outside_0_to_31_is_refused(self, trade):
        house, n = home()

        with refused():
            build_matrix(house.model(), None, False, 0, 5, trade=trade)

    def test_a_trade_keeps_only_the_objects_of_its_functions(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.key]})

        result = build_matrix(model, None, False, 0, 10, trade=1)

        assert [r['id'] for r in result['rows']] == [n.key]
        assert [c['id'] for c in result['cols']] == [n.channels[0]]
        assert (result['total_rows'], result['total_cols']) == (1, 1)

    def test_without_a_trade_every_object_stays(self):
        house, n = home()
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})

        assert build_matrix(model, None, False, 0, 10)['total_cols'] == 5

    def test_a_room_cuts_the_rows_only(self):
        house, n = home()

        result = build_matrix(house.model(), n.living, False, 0, 10)

        assert [r['id'] for r in result['rows']] == [n.key_living]
        assert result['total_cols'] == 5

    def test_a_space_that_does_not_exist_is_refused(self):
        house, n = home()

        with refused():
            build_matrix(house.model(), 'missing', False, 0, 10)

    def test_the_unlinked_filter_hides_rows_without_an_open_cell(self):
        house, n = home()
        house.objects[n.key]['group_address_links'] = []
        # the living room button has no receiver left that it could be linked with
        for oid in n.channels:
            house.objects[oid]['flags']['write'] = False
        house.objects[n.channels[0]]['flags']['write'] = True
        house.group('1/1/1', 'Licht')
        house.objects[n.key_living]['group_address_links'] = ['1/1/1']
        house.objects[n.channels[0]]['group_address_links'] = ['1/1/1']
        model = house.model()

        every = build_matrix(model, None, False, 0, 10)
        unlinked = build_matrix(model, None, True, 0, 10)

        assert [r['id'] for r in every['rows']] == [n.key, n.key_living]
        assert [r['id'] for r in unlinked['rows']] == [n.key]
        assert unlinked['total_rows'] == 1

    def test_the_unlinked_filter_keeps_every_column(self):
        house, n = home()

        result = build_matrix(house.model(), None, True, 0, 10)

        assert result['total_cols'] == 5 and len(result['cols']) == 5

    def test_the_unlinked_filter_considers_only_receiving_columns(self):
        house, n = home()
        for oid in n.channels:
            house.objects[oid]['flags']['write'] = False
        model = house.model()

        assert build_matrix(model, None, True, 0, 10)['rows'] == []

    def test_the_unlinked_filter_runs_before_the_paging(self):
        house, n = home()
        house.objects[n.key]['flags']['transmit'] = False

        result = build_matrix(house.model(), None, True, 0, 1)

        assert [r['id'] for r in result['rows']] == [n.key_living]
        assert result['total_rows'] == 1

    def test_the_links_of_the_page_only(self):
        house, n = linked_home()

        result = build_matrix(house.model(), None, False, 1, 1)

        assert result['links'] == {}
