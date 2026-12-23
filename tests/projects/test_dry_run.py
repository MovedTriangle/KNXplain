"""Tests of `projects.dry_run`: the tables a device would hold after the planned links. The bus is a fake."""
import asyncio

import pytest

from devices.adoption_fakes import FakeManagement
from devices.mask_master import isolated_masks  # noqa: F401  an empty master data store for every test
from downloads.ids import safe_id
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedMask
from knxplain.devices.table_data import RawTables
from knxplain.devices.table_image import TableImage
from knxplain.devices.tables import DeviceTables
from knxplain.projects import dry_run as module
from knxplain.projects.changes import change_to_dict
from knxplain.projects.dry_run import (
    _capacity_problems, _decoded, _hex, _table_report, compute_device_dry_run, dry_run, planned_links)
from knxplain.projects.linking import plan_link
from projects.linking_data import House, fresh_caches, german, home, says  # noqa: F401

SYSTEM_B = 0x07B0
SYSTEM_7 = 0x0705
ROUTER = 0x091A
ADDRESS = '1.1.7'


def property_raw(addresses=(0x0901,), pairs=((1, 1),)):
    return RawTables('property', b''.join(a.to_bytes(2, 'big') for a in addresses),
                     b''.join(t.to_bytes(2, 'big') + o.to_bytes(2, 'big') for t, o in pairs))


def memory_raw(addresses=(0x0901,), pairs=((1, 1),), own=0x1107, locations=(0x0116, 0x0150)):
    return RawTables('memory', bytes([len(addresses) + 1]) + b''.join(a.to_bytes(2, 'big') for a in (own, *addresses)),
                     bytes([len(pairs)]) + b''.join(bytes([t, o]) for t, o in pairs), *locations)


def compute(raw=None, additions=((2, '1/1/2'),), mask=SYSTEM_B, capacity=None, expected=None):
    return compute_device_dry_run('dev', 'Aktor', mask, raw or property_raw(), list(additions), capacity, expected)


class TestPlannedLinks:
    @staticmethod
    def plans(*changes_lists):
        return [{'changes': [change_to_dict(c) for c in changes]} for changes in changes_lists]

    def test_the_links_of_all_plans_are_grouped_by_device(self):
        house, n = home()
        model = house.model()
        first = plan_link(model, n.key, n.channels[0], 'Eins', custom_address='7/1/20')
        second = plan_link(model, n.key_living, n.channels[1], 'Zwei', custom_address='7/1/21')

        found = planned_links(model, self.plans(first.changes, second.changes))

        assert found == {n.button: [(1, '7/1/20')], n.actuator: [(1, '7/1/20'), (2, '7/1/21')],
                         n.button_living: [(1, '7/1/21')]}

    def test_only_links_count(self):
        house, n = home()
        model = house.model()
        plan = plan_link(model, n.key, n.channels[0], 'Eins', custom_address='7/1/20')

        found = planned_links(model, self.plans(plan.changes[:1]))

        assert found == {}

    def test_a_link_that_two_plans_hold_is_listed_once_in_the_order_of_its_first_appearance(self):
        house, n = home()
        model = house.model()
        plan = plan_link(model, n.key, n.channels[0], 'Eins', custom_address='7/1/20')

        found = planned_links(model, self.plans(plan.changes, plan.changes))

        assert found[n.button] == [(1, '7/1/20')]

    def test_the_order_of_the_links_of_a_device_is_the_order_of_the_plans(self):
        house, n = home()
        model = house.model()
        late = plan_link(model, n.key, n.channels[1], 'Spaet', custom_address='7/1/22')
        early = plan_link(model, n.key_living, n.channels[0], 'Frueh', custom_address='7/1/21')

        found = planned_links(model, self.plans(late.changes, early.changes))

        assert found[n.actuator] == [(2, '7/1/22'), (1, '7/1/21')]

    def test_the_number_of_the_object_and_not_its_id_is_listed(self):
        house, n = home()
        model = house.model()
        plan = plan_link(model, n.key, n.channels[2], 'Drei', custom_address='7/1/20')

        assert planned_links(model, self.plans(plan.changes))[n.actuator] == [(3, '7/1/20')]

    def test_without_plans_there_are_no_links(self):
        house, n = home()

        assert planned_links(house.model(), []) == {}
        assert planned_links(house.model(), [{'changes': []}]) == {}

    def test_the_result_is_a_plain_dictionary_of_lists(self):
        house, n = home()
        model = house.model()
        plan = plan_link(model, n.key, n.channels[0], 'Eins', custom_address='7/1/20')

        found = planned_links(model, self.plans(plan.changes))

        assert type(found) is dict and all(type(v) is list for v in found.values())
        assert found.get('missing') is None


class TestHelpers:
    def test_the_hex_text_groups_the_bytes_by_blanks(self):
        assert _hex(b'\x09\x01\xff') == '09 01 ff'
        assert _hex(b'') == ''

    def test_the_decoded_image_lists_its_addresses_in_the_order_of_the_table(self):
        image = TableImage('property', None, (0x0901, 0x0A02), ((2, 5), (1, 1), (1, 3)))

        assert _decoded(image)['addresses'] == ['1/1/1', '1/2/2']

    def test_every_link_is_a_number_and_an_address_in_sorted_order(self):
        image = TableImage('property', None, (0x0901, 0x0A02), ((2, 5), (1, 1), (1, 3)))

        assert _decoded(image)['links'] == [[1, '1/1/1'], [3, '1/1/1'], [5, '1/2/2']]

    def test_a_table_report_names_sizes_bytes_location_and_change(self):
        report = _table_report(b'\x01\x02', b'\x01\x02\x03', 0x0116)

        assert report == {'old_size': 2, 'new_size': 3, 'old_hex': '01 02', 'new_hex': '01 02 03',
                          'memory_address': '0x0116', 'changed': True}

    def test_the_memory_address_has_four_hex_digits_and_a_prefix(self):
        assert _table_report(b'', b'', 0x0A)['memory_address'] == '0x000a'
        assert _table_report(b'', b'', 0)['memory_address'] == '0x0000'

    def test_a_table_without_a_location_has_no_memory_address(self):
        assert _table_report(b'a', b'a', None) == {'old_size': 1, 'new_size': 1, 'old_hex': '61', 'new_hex': '61',
                                                  'memory_address': None, 'changed': False}


class TestCapacityProblems:
    @staticmethod
    def image(addresses, associations, layout='property'):
        return TableImage(layout, 0x1107 if layout == 'memory' else None, tuple(range(1, addresses + 1)),
                          tuple((1, n) for n in range(associations)))

    @pytest.mark.parametrize('capacity', [
        lambda: None, lambda: {}, lambda: {'address_max': 8}, lambda: {'association_max': 8},
        lambda: {'address_max': None, 'association_max': 8}, lambda: {'address_max': 8, 'association_max': None},
    ], ids=['none', 'empty', 'only_addresses', 'only_associations', 'no_address_maximum', 'no_association_maximum'])
    def test_an_unknown_capacity_is_a_warning_and_no_reason_to_refuse(self, capacity):
        problems, warnings = _capacity_problems(self.image(100, 100), capacity())

        assert problems == []
        assert [w.source for w in warnings] == ['The table capacity of the device is unknown and was not checked.']

    def test_a_capacity_of_zero_is_a_known_capacity(self):
        problems, warnings = _capacity_problems(self.image(1, 1), {'address_max': 0, 'association_max': 0})

        assert warnings == [] and len(problems) == 2

    def test_tables_within_the_capacity_have_no_problem_and_no_warning(self):
        assert _capacity_problems(self.image(8, 16), {'address_max': 8, 'association_max': 16}) == ([], [])

    def test_one_address_too_many_is_a_problem(self):
        problems, _ = _capacity_problems(self.image(9, 16), {'address_max': 8, 'association_max': 16})

        assert [p.source for p in problems] == [
            'The address table would need {needed} entries, the device holds {maximum}.']
        assert problems[0].values == {'needed': 9, 'maximum': 8}

    def test_one_association_too_many_is_a_problem(self):
        problems, _ = _capacity_problems(self.image(8, 17), {'address_max': 8, 'association_max': 16})

        assert [p.source for p in problems] == [
            'The association table would need {needed} entries, the device holds {maximum}.']
        assert problems[0].values == {'needed': 17, 'maximum': 16}

    def test_both_problems_are_listed_address_table_first(self):
        problems, _ = _capacity_problems(self.image(9, 17), {'address_max': 8, 'association_max': 16})

        assert [p.values['needed'] for p in problems] == [9, 17]

    def test_the_own_address_of_a_memory_table_takes_an_entry(self):
        capacity = {'address_max': 8, 'association_max': 16}

        assert _capacity_problems(self.image(7, 1, 'memory'), capacity) == ([], [])
        problems, _ = _capacity_problems(self.image(8, 1, 'memory'), capacity)
        assert problems[0].values == {'needed': 9, 'maximum': 8}

    def test_the_own_address_takes_no_entry_in_the_other_layouts(self):
        capacity = {'address_max': 8, 'association_max': 16}

        assert _capacity_problems(self.image(8, 1, 'property'), capacity) == ([], [])
        assert _capacity_problems(self.image(8, 1, 'property_compact'), capacity) == ([], [])

    def test_the_problems_are_translated_texts(self, german):
        problems, _ = _capacity_problems(self.image(9, 17), {'address_max': 8, 'association_max': 16})

        assert all(says(p, p.source) for p in problems)


class TestComputeDeviceDryRun:
    def test_a_new_link_gives_new_tables_and_the_status_ok(self):
        result = compute()

        assert result['status'] == 'ok'
        assert (result['device'], result['name'], result['mask'], result['layout']) == ('dev', 'Aktor', '0x07b0',
                                                                                       'property')
        assert result['reasons'] == []
        assert result['additions'] == [{'object_number': 2, 'address': '1/1/2', 'already_in_device': False}]
        assert result['before'] == {'addresses': ['1/1/1'], 'links': [[1, '1/1/1']]}
        assert result['after'] == {'addresses': ['1/1/1', '1/1/2'], 'links': [[1, '1/1/1'], [2, '1/1/2']]}

    def test_the_tables_are_reported_with_their_bytes(self):
        result = compute()

        assert result['address_table'] == {'old_size': 2, 'new_size': 4, 'old_hex': '09 01', 'new_hex': '09 01 09 02',
                                           'memory_address': None, 'changed': True}
        assert result['association_table']['old_hex'] == '00 01 00 01'
        assert result['association_table']['new_hex'] == '00 01 00 01 00 02 00 02'
        assert result['association_table']['changed'] is True

    def test_a_link_that_the_device_holds_is_marked_and_changes_nothing(self):
        result = compute(additions=((1, '1/1/1'),))

        assert result['status'] == 'unchanged'
        assert result['additions'] == [{'object_number': 1, 'address': '1/1/1', 'already_in_device': True}]
        assert result['address_table']['changed'] is False and result['association_table']['changed'] is False

    def test_a_link_to_an_address_the_device_holds_changes_only_the_association_table(self):
        result = compute(additions=((2, '1/1/1'),))

        assert result['status'] == 'ok'
        assert result['address_table']['changed'] is False
        assert result['association_table']['changed'] is True

    def test_the_additions_name_each_link_in_order(self):
        result = compute(additions=((2, '1/1/2'), (1, '1/1/1'), (3, '1/1/3')))

        assert [(a['object_number'], a['address'], a['already_in_device']) for a in result['additions']] == [
            (2, '1/1/2', False), (1, '1/1/1', True), (3, '1/1/3', False)]

    def test_a_memory_layout_reports_the_places_of_its_tables(self):
        result = compute(memory_raw(), mask=SYSTEM_7)

        assert result['layout'] == 'memory' and result['mask'] == '0x0705'
        assert result['address_table']['memory_address'] == '0x0116'
        assert result['association_table']['memory_address'] == '0x0150'
        assert result['address_table']['new_hex'] == '03 11 07 09 01 09 02'
        assert result['association_table']['new_hex'] == '02 01 01 02 02'

    def test_the_mask_is_written_as_four_hex_digits(self):
        assert compute()['mask'] == '0x07b0'
        assert compute(memory_raw(), mask=SYSTEM_7)['mask'] == '0x0705'

    def test_a_mask_without_a_proven_table_change_is_refused(self):
        result = compute(mask=ROUTER)

        assert result['status'] == 'refused'
        assert result['mask'] == '0x091a'
        assert len(result['reasons']) == 1 and result['warnings'] == []
        assert 'before' not in result and 'additions' not in result

    def test_the_refusal_of_the_mask_is_a_translated_text(self, german):
        result = compute(mask=ROUTER)

        assert says(result['reasons'][0], 'No table change with a download image is proven for this mask.')

    def test_a_device_that_can_only_be_read_is_refused(self, german):
        raw = RawTables('property_compact', b'\x09\x01', b'\x01\x01')

        result = compute(raw)

        assert result['status'] == 'refused' and result['layout'] == 'property_compact'
        assert says(result['reasons'][0],
                    'This device can only be read so far. How it keeps the length of its tables is not clear.')
        assert 'before' not in result

    @pytest.mark.parametrize('additions', [((2, '1/9/1'),), ((2, 'x'),), ((2, '1/1'),), ((2, '32/0/0'),)], ids=safe_id)
    def test_an_address_that_is_no_group_address_is_refused_as_not_calculable(self, additions, german):
        result = compute(additions=additions)

        assert result['status'] == 'refused'
        assert says(result['reasons'][0], 'The tables could not be calculated: {error}')
        assert additions[0][1] in result['reasons'][0]
        assert 'before' not in result and 'address_table' not in result

    def test_tables_that_cannot_be_read_are_refused_as_not_calculable(self, german):
        result = compute(RawTables('property', b'', b'\x00\x05\x00\x01'))

        assert result['status'] == 'refused'
        assert says(result['reasons'][0], 'The tables could not be calculated: {error}')

    def test_an_empty_memory_table_is_refused_as_not_calculable(self, german):
        result = compute(RawTables('memory', b'', b''), mask=SYSTEM_7)

        assert result['status'] == 'refused'
        assert says(result['reasons'][0], 'The tables could not be calculated: {error}')

    def test_a_refusal_as_not_calculable_keeps_the_identity_fields(self):
        result = compute(additions=((2, 'x'),))

        assert (result['device'], result['name'], result['mask'], result['layout']) == ('dev', 'Aktor', '0x07b0',
                                                                                       'property')
        assert result['warnings'] == []

    def test_the_additions_are_listed_before_the_calculation_can_fail(self):
        result = compute(additions=((2, '1/1/2'), (3, 'x')))

        assert result['status'] == 'refused' and 'additions' not in result

    def test_an_unknown_capacity_is_a_warning_and_the_tables_are_still_reported(self):
        result = compute()

        assert [w.source for w in result['warnings']] == [
            'The table capacity of the device is unknown and was not checked.']
        assert result['status'] == 'ok'

    def test_a_known_capacity_without_problems_adds_no_warning(self):
        result = compute(capacity={'address_max': 8, 'association_max': 8})

        assert result['warnings'] == [] and result['status'] == 'ok'

    def test_a_table_over_the_capacity_is_refused_with_the_reasons_and_the_tables_are_still_reported(self):
        result = compute(capacity={'address_max': 1, 'association_max': 1})

        assert result['status'] == 'refused'
        assert len(result['reasons']) == 2
        assert result['warnings'] == []
        assert result['after']['addresses'] == ['1/1/1', '1/1/2']
        assert result['address_table']['changed'] is True

    def test_a_table_that_just_fits_the_capacity_is_not_refused(self):
        result = compute(capacity={'address_max': 2, 'association_max': 2})

        assert result['status'] == 'ok' and result['reasons'] == []

    def test_a_table_over_the_capacity_is_refused_even_if_nothing_changes(self):
        result = compute(additions=((1, '1/1/1'),), capacity={'address_max': 0, 'association_max': 5})

        assert result['status'] == 'refused'

    def test_a_memory_table_counts_its_own_address_against_the_capacity(self):
        result = compute(memory_raw(), mask=SYSTEM_7, capacity={'address_max': 2, 'association_max': 5})

        assert result['status'] == 'refused'
        assert len(result['reasons']) == 1

    def test_a_device_that_matches_the_project_has_no_extra_warning(self):
        expected = DeviceTables(ADDRESS, ('1/1/1',), frozenset({(1, '1/1/1')}))

        result = compute(capacity={'address_max': 8, 'association_max': 8}, expected=expected)

        assert result['warnings'] == []

    def test_a_device_that_differs_from_the_project_gets_a_warning_after_the_capacity_warnings(self):
        expected = DeviceTables(ADDRESS, ('1/1/9',), frozenset({(1, '1/1/9')}))

        result = compute(expected=expected)

        assert [w.source for w in result['warnings']] == [
            'The table capacity of the device is unknown and was not checked.',
            'The device already differs from the project. The calculation builds on the device state, not on the '
            'project.']

    def test_the_project_is_not_compared_when_no_expectation_is_given(self):
        assert len(compute(capacity={'address_max': 8, 'association_max': 8})['warnings']) == 0

    def test_the_comparison_looks_at_the_stored_tables_and_not_at_the_new_ones(self):
        expected = DeviceTables(ADDRESS, ('1/1/1', '1/1/2'), frozenset({(1, '1/1/1'), (2, '1/1/2')}))

        result = compute(capacity={'address_max': 8, 'association_max': 8}, expected=expected)

        assert len(result['warnings']) == 1

    def test_a_refusal_for_the_capacity_keeps_the_difference_warning(self):
        expected = DeviceTables(ADDRESS, (), frozenset())

        result = compute(capacity={'address_max': 1, 'association_max': 1}, expected=expected)

        assert result['status'] == 'refused' and len(result['warnings']) == 1

    def test_the_input_is_not_changed(self):
        raw = property_raw()
        additions = [(2, '1/1/2')]

        compute_device_dry_run('dev', 'Aktor', SYSTEM_B, raw, additions)

        assert additions == [(2, '1/1/2')] and raw == property_raw()

    def test_the_answer_is_a_new_dictionary_each_time(self):
        assert compute() is not compute()
        assert compute()['warnings'] is not compute()['warnings']


class Reads:
    """Replaces `read_device_mask` and `read_raw_tables`: it records what was read and returns prepared tables."""

    def __init__(self, tables, failures=None):
        self.tables, self.failures, self.reads = tables, failures or {}, []

    def install(self, monkeypatch):
        async def read_mask(conn):
            self.reads.append(('mask', conn.marker))
            if conn.marker in self.failures:
                raise self.failures[conn.marker]
            return SYSTEM_B

        async def read_tables(conn, mask):
            self.reads.append(('tables', mask, conn.marker))
            return self.tables

        monkeypatch.setattr(module, 'read_device_mask', read_mask)
        monkeypatch.setattr(module, 'read_raw_tables', read_tables)


class RecordingManagement(FakeManagement):
    """`FakeManagement` whose connections tell the reads which device they belong to."""

    def __init__(self):
        super().__init__()
        self.markers = []

    def connection(self, address):
        outer = super().connection(address)
        marker = str(address)

        class Context:
            async def __aenter__(self):
                conn = await outer.__aenter__()
                conn.marker = marker
                return conn

            async def __aexit__(self, *args):
                return await outer.__aexit__(*args)

        return Context()


def plans_for(model, *pairs):
    plans = []
    for index, (sender, receiver) in enumerate(pairs):
        plan = plan_link(model, sender, receiver, f'Licht {index}', custom_address=f'7/1/{20 + index}')
        assert plan.ok, plan.errors
        plans.append({'changes': [change_to_dict(c) for c in plan.changes]})
    return plans


class TestDryRun:
    def run(self, base, effective, plans, monkeypatch, tables=None, failures=None):
        reads = Reads(tables or property_raw(), failures)
        reads.install(monkeypatch)
        management = RecordingManagement()
        results = asyncio.run(dry_run(management, base, effective, plans))
        return results, management, reads

    def test_every_device_with_a_planned_link_is_read_and_calculated(self, monkeypatch):
        house, n = home()
        base = house.model()
        plans = plans_for(base, (n.key, n.channels[0]))
        effective = base.with_changes([])

        results, management, reads = self.run(base, effective, plans, monkeypatch)

        assert [r['device'] for r in results] == [n.button, n.actuator]
        assert [r['name'] for r in results] == ['Taster Kueche', 'Aktor']
        assert all(r['layout'] == 'property' for r in results)
        assert management.opened == ['1.1.1', '1.1.3'] and management.closed == ['1.1.1', '1.1.3']

    def test_the_additions_of_a_device_are_its_planned_links(self, monkeypatch):
        house, n = home()
        base = house.model()
        plans = plans_for(base, (n.key, n.channels[0]), (n.key_living, n.channels[1]))

        results, _, _ = self.run(base, base, plans, monkeypatch)

        by_device = {r['device']: r for r in results}
        assert [(a['object_number'], a['address']) for a in by_device[n.actuator]['additions']] == [
            (1, '7/1/20'), (2, '7/1/21')]
        assert [(a['object_number'], a['address']) for a in by_device[n.button]['additions']] == [(1, '7/1/20')]

    def test_the_mask_and_the_tables_are_read_from_the_connection(self, monkeypatch):
        house, n = home()
        base = house.model()

        _, _, reads = self.run(base, base, plans_for(base, (n.key, n.channels[0])), monkeypatch)

        assert reads.reads == [('mask', '1.1.1'), ('tables', SYSTEM_B, '1.1.1'), ('mask', '1.1.3'),
                               ('tables', SYSTEM_B, '1.1.3')]

    def test_the_capacity_of_the_project_is_used(self, monkeypatch):
        house, n = home()
        house.devices[n.actuator]['table_capacity'] = {'address_max': 1, 'association_max': 1}
        base = house.model()

        results, _, _ = self.run(base, base, plans_for(base, (n.key, n.channels[0])), monkeypatch)

        by_device = {r['device']: r for r in results}
        assert by_device[n.actuator]['status'] == 'refused' and len(by_device[n.actuator]['reasons']) == 2
        assert by_device[n.button]['status'] == 'ok'

    def test_the_tables_of_the_project_are_compared_with_the_device(self, monkeypatch):
        house, n = home()
        base = house.model()

        results, _, _ = self.run(base, base, plans_for(base, (n.key, n.channels[0])), monkeypatch)

        assert all(len(r['warnings']) == 2 for r in results)

    def test_a_dummy_device_is_never_read(self, monkeypatch):
        house, n = home()
        dummy = house.device(8, name='Attrappe', hardware='Dummy')
        house.receives(dummy, 'O-1', 1)
        base = house.model()
        plans = plans_for(base, (n.key, f'{dummy}/O-1'))

        results, management, reads = self.run(base, base, plans, monkeypatch)

        assert [r['device'] for r in results] == [n.button]
        assert management.opened == ['1.1.1']

    def test_a_device_that_cannot_be_read_is_refused_and_the_others_are_still_calculated(self, monkeypatch, german):
        house, n = home()
        base = house.model()
        plans = plans_for(base, (n.key, n.channels[0]))

        results, management, _ = self.run(base, base, plans, monkeypatch,
                                          failures={'1.1.1': TimeoutError('late')})

        first, second = results
        assert first['device'] == n.button and first['status'] == 'refused'
        assert first['name'] == 'Taster Kueche'
        assert says(first['reasons'][0], 'The device does not answer.')
        assert first['technical'] == 'TimeoutError: late'
        assert first['warnings'] == []
        assert set(first) == {'device', 'name', 'status', 'reasons', 'technical', 'warnings'}
        assert second['device'] == n.actuator and second['status'] in {'ok', 'unchanged'}
        assert management.opened == ['1.1.1', '1.1.3']

    @pytest.mark.parametrize('error,reason', [
        (DeviceNotLoaded('x'), 'The application in the device is not loaded.'),
        (UnsupportedMask('x'), 'The table format of this device is not supported yet.'),
        (RuntimeError('boom'), 'The device could not be read.'),
    ], ids=safe_id)
    def test_the_reason_of_a_failed_read_is_named(self, error, reason, monkeypatch, german):
        house, n = home()
        base = house.model()

        results, _, _ = self.run(base, base, plans_for(base, (n.key, n.channels[0])), monkeypatch,
                                 failures={'1.1.1': error})

        assert says(results[0]['reasons'][0], reason)
        assert results[0]['technical'].startswith(type(error).__name__ + ': ')

    def test_the_devices_are_taken_from_the_effective_project_and_the_facts_from_the_base_project(self, monkeypatch):
        house, n = home()
        base = house.model()
        plans = plans_for(base, (n.key, n.channels[0]))
        house.devices[n.actuator]['name'] = 'Neuer Name'
        effective = house.model()

        results, _, _ = self.run(base, effective, plans, monkeypatch)

        assert [r['name'] for r in results] == ['Taster Kueche', 'Aktor']

    def test_without_plans_nothing_is_read(self, monkeypatch):
        house, n = home()
        base = house.model()

        results, management, reads = self.run(base, base, [], monkeypatch)

        assert results == [] and management.opened == [] and reads.reads == []

    def test_a_device_that_is_not_a_dummy_is_not_skipped_for_its_neighbour(self, monkeypatch):
        house, n = home()
        dummy = house.device(8, name='Attrappe', hardware='Dummy')
        house.receives(dummy, 'O-1', 1)
        base = house.model()
        plans = plans_for(base, (n.key, f'{dummy}/O-1'), (n.key_living, n.channels[0]))

        results, _, _ = self.run(base, base, plans, monkeypatch)

        assert [r['device'] for r in results] == [n.button, n.button_living, n.actuator]
