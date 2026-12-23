"""Read-only scan of device tables against the project: one row per device, a background service, a saved file."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import apci

from configuration.conftest import refused, translated
from devices.bus_fakes import (BusManagement, FakeDevice, FakeModel, Hanging, cases, device_key, isolated_masters, run,
                               system1_device)
from downloads.ids import safe_id
from knxplain.devices import scan
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout, UnsupportedMask
from knxplain.devices.scan import ScanBusy, ScanService, failure_reason, failure_text, findings, scan_device

pytestmark = pytest.mark.usefixtures('isolated_masters')

KEY = device_key(0xa1)
OTHER = device_key(0xa2)
THIRD = device_key(0xa3)
GA1, GA2 = '1/0/1', '1/0/2'


def model(*, links=((1, GA1),), table_groups=(GA1,), **options):
    """A project with two real devices (1.1.1 and 1.1.2) that expect the given tables."""
    tables = {KEY: (table_groups, links), OTHER: (table_groups, links)}
    return FakeModel({KEY: '1.1.1', OTHER: '1.1.2'}, names={KEY: 'Dimmer', OTHER: 'Switch'}, tables=tables,
                     **options)


def device(*, groups=(0x0801, 0x0802), links=((1, 1),)):
    """A BCU1 whose association table holds the links (object number, index of the group address)."""
    return system1_device(groups=groups, links=tuple((index, number) for number, index in links))


def bus(**by_address):
    return BusManagement({a.replace('_', '.'): d for a, d in by_address.items()})


class HangingAfterMask(FakeDevice):
    """Answers the device descriptor, then never answers a table read."""

    async def request(self, payload, **kwargs):
        if type(payload) is not apci.DeviceDescriptorRead:
            await asyncio.Event().wait()
        return await super().request(payload, **kwargs)


async def settled(service):
    while service.running:
        await asyncio.sleep(0)


def scanned(service, management, devices=None):
    async def main():
        service.start(management, devices)
        await settled(service)
    run(main())


class TestFailureText:
    @pytest.mark.parametrize('reason', ['no_response', 'not_loaded', 'unsupported', 'error'])
    def test_every_reason_has_a_translated_text(self, reason):
        assert translated(failure_text(reason))

    def test_the_known_reasons_have_texts_of_their_own(self):
        sources = {failure_text(r).source for r in ('no_response', 'not_loaded', 'unsupported', 'error')}

        assert len(sources) == 4

    @pytest.mark.parametrize('reason, keyword', [
        ('no_response', 'answer'), ('not_loaded', 'loaded'), ('unsupported', 'supported'), ('error', 'read'),
    ])
    def test_each_reason_has_the_text_that_fits_it(self, reason, keyword):
        # a keyword only: the wording of the text is free, but a text for another reason would mislead the user
        assert keyword in failure_text(reason).source
        assert all(keyword not in failure_text(other).source
                   for other in ('no_response', 'not_loaded', 'unsupported', 'error') if other != reason)

    @pytest.mark.parametrize('reason', ['', 'other', 'NO_RESPONSE', None], ids=safe_id)
    def test_an_unknown_reason_has_the_text_of_a_read_error(self, reason):
        assert failure_text(reason).source == failure_text('error').source


class TestFailureReason:
    @pytest.mark.parametrize('error, reason', [
        (ManagementConnectionTimeout, 'no_response'), (TimeoutError, 'no_response'),
        (DeviceNotLoaded, 'not_loaded'),
        (UnsupportedMask, 'unsupported'), (UnsupportedLayout, 'unsupported'),
        (ValueError, 'error'), (ManagementConnectionError, 'error'), (ManagementConnectionRefused, 'error'),
        (KeyError, 'error'), (RuntimeError, 'error'), (OSError, 'error'),
    ], ids=lambda value: value if isinstance(value, str) else value.__name__)
    def test_an_error_is_sorted_into_the_reason_code_of_the_screen(self, error, reason):
        assert failure_reason(error('x')) == reason

    def test_a_subclass_of_a_known_error_keeps_its_reason(self):
        class Silent(ManagementConnectionTimeout):
            pass

        assert failure_reason(Silent('x')) == 'no_response'


class TestScanDeviceMatch:
    def row(self, project=None, **by_address):
        management = bus(**by_address) if by_address else bus(**{'1_1_1': device()})
        return run(scan_device(management, project or model(), KEY)), management

    def test_a_device_that_holds_the_expected_links_matches(self):
        row, _ = self.row()

        assert row['status'] == 'match'
        assert (row['missing_in_device'], row['extra_in_device']) == ([], [])

    def test_the_row_names_the_device_its_address_and_its_mask(self):
        row, _ = self.row()

        assert (row['device_id'], row['address'], row['name'], row['mask']) == (KEY, '1.1.1', 'Dimmer', '0x0010')

    def test_the_row_counts_the_group_addresses_and_links_of_the_device(self):
        row, _ = self.row(**{'1_1_1': device(groups=(0x0801, 0x0802, 0x0803), links=((1, 1), (2, 2)))})

        assert (row['device_group_addresses'], row['device_links']) == (3, 2)

    def test_the_connection_goes_to_the_address_of_the_project_device(self):
        _, management = self.row()

        assert management.opened == ['1.1.1']

    def test_the_mask_is_written_with_four_hex_digits(self):
        row, _ = self.row(**{'1_1_1': FakeDevice(mask=0x0000)})

        assert row['mask'] == '0x0000'

    def test_the_scan_time_is_a_utc_time_in_whole_seconds(self):
        row, _ = self.row()

        moment = datetime.fromisoformat(row['scanned_at'])
        assert moment.utcoffset() == timedelta(0)
        assert moment.microsecond == 0
        assert abs(datetime.now(timezone.utc) - moment) < timedelta(minutes=1)

    def test_the_duration_is_rounded_to_a_tenth_of_a_second(self, monkeypatch):
        clock = iter([10.0, 12.34])
        monkeypatch.setattr(scan, 'time', SimpleNamespace(monotonic=lambda: next(clock)))

        row, _ = self.row()

        assert row['seconds'] == 2.3

    def test_a_row_of_a_match_has_neither_reason_nor_error(self):
        row, _ = self.row()

        assert 'reason' not in row and 'error' not in row


class TestScanDeviceDifferences:
    def test_links_missing_in_the_device_are_listed_as_pairs_in_order(self):
        project = model(links=((2, GA2), (1, GA1), (3, GA1)))

        row = run(scan_device(bus(**{'1_1_1': device(links=((1, 1),))}), project, KEY))

        assert row['status'] == 'differs'
        assert row['missing_in_device'] == [[2, GA2], [3, GA1]]
        assert row['extra_in_device'] == []

    def test_links_that_the_project_does_not_know_are_listed_as_extra(self):
        project = model(links=((1, GA1),))

        row = run(scan_device(bus(**{'1_1_1': device(links=((1, 1), (5, 2), (4, 1)))}), project, KEY))

        assert row['status'] == 'differs'
        assert [pair[0] for pair in row['extra_in_device']] == [4, 5]
        assert row['missing_in_device'] == []

    def test_missing_and_extra_links_are_reported_together(self):
        project = model(links=((1, GA1), (2, GA1)))

        row = run(scan_device(bus(**{'1_1_1': device(links=((1, 1), (3, 1)))}), project, KEY))

        assert (row['missing_in_device'], [p[0] for p in row['extra_in_device']]) == ([[2, GA1]], [3])

    def test_a_device_without_links_that_the_project_expects_differs(self):
        row = run(scan_device(bus(**{'1_1_1': device(links=())}), model(), KEY))

        assert (row['status'], row['device_links']) == ('differs', 0)


class TestScanDeviceFailures:
    def test_a_device_that_does_not_answer_becomes_an_error_row_without_raising(self):
        row = run(scan_device(bus(), model(), KEY))

        assert row['status'] == 'error'
        assert row['reason'] == 'no_response'
        assert row['error'].startswith('ManagementConnectionTimeout: ')
        assert row['mask'] is None

    def test_an_error_row_keeps_the_identity_of_the_device(self):
        row = run(scan_device(bus(), model(), KEY))

        assert (row['device_id'], row['address'], row['name']) == (KEY, '1.1.1', 'Dimmer')
        assert 'device_group_addresses' not in row and 'missing_in_device' not in row
        assert isinstance(row['seconds'], float) and row['scanned_at']

    def test_a_mask_without_tables_keeps_the_mask_and_reports_it_as_unsupported(self):
        row = run(scan_device(bus(**{'1_1_1': FakeDevice(mask=0x0900)}), model(), KEY))

        assert (row['status'], row['reason'], row['mask']) == ('error', 'unsupported', '0x0900')
        assert row['error'].startswith('UnsupportedMask: ')

    def test_an_error_text_names_the_error_class_and_its_message(self):
        class Failing:
            def connection(self, address):
                raise RuntimeError('boom')

        row = run(scan_device(Failing(), model(), KEY))

        assert (row['reason'], row['error']) == ('error', 'RuntimeError: boom')

    def test_a_failing_comparison_is_an_error_row_too(self):
        class Broken(FakeModel):
            def expected_tables(self, key):
                raise KeyError(key)

        project = Broken({KEY: '1.1.1'})

        row = run(scan_device(bus(**{'1_1_1': device()}), project, KEY))

        assert (row['status'], row['reason']) == ('error', 'error')
        assert row['mask'] == '0x0010'

    def test_a_cancelled_scan_is_not_swallowed(self):
        class Cancelling:
            def connection(self, address):
                raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            run(scan_device(Cancelling(), model(), KEY))

    def test_a_device_that_hangs_on_the_mask_runs_into_the_mask_timeout(self, monkeypatch):
        monkeypatch.setattr(scan, 'MASK_TIMEOUT_SECONDS', 0.01)

        row = run(scan_device(BusManagement({'1.1.1': Hanging()}), model(), KEY))

        assert (row['status'], row['reason'], row['mask']) == ('error', 'no_response', None)

    def test_a_device_that_hangs_on_the_tables_runs_into_the_table_timeout(self, monkeypatch):
        monkeypatch.setattr(scan, 'TABLE_TIMEOUT_SECONDS', 0.01)

        row = run(scan_device(BusManagement({'1.1.1': HangingAfterMask(mask=0x0010)}), model(), KEY))

        assert (row['status'], row['reason'], row['mask']) == ('error', 'no_response', '0x0010')

    def test_the_two_reads_wait_with_the_mask_and_the_table_timeout(self, monkeypatch):
        waits = []
        original = asyncio.wait_for

        async def recording(awaitable, timeout):
            waits.append(timeout)
            return await original(awaitable, timeout)

        monkeypatch.setattr(asyncio, 'wait_for', recording)

        run(scan_device(bus(**{'1_1_1': device()}), model(), KEY))

        assert waits == [scan.MASK_TIMEOUT_SECONDS, scan.TABLE_TIMEOUT_SECONDS]
        assert 0 < scan.MASK_TIMEOUT_SECONDS < scan.TABLE_TIMEOUT_SECONDS


class TestFindings:
    def project(self):
        return model(objects={(KEY, 3): 'Switch channel A'}, groups={GA1: 'Living room light'})

    def row(self, **changes):
        return {'device_id': KEY, 'missing_in_device': [], 'extra_in_device': []} | changes

    def test_a_missing_link_is_described_with_its_object_and_group_address(self):
        result = findings(self.project(), self.row(missing_in_device=[[3, GA1]]))

        assert result == [{'kind': 'missing', 'address': GA1, 'address_name': 'Living room light',
                           'object_number': 3, 'object_label': 'Switch channel A', 'object_in_project': True}]

    def test_an_extra_link_has_the_kind_extra(self):
        result = findings(self.project(), self.row(extra_in_device=[[3, GA1]]))

        assert [f['kind'] for f in result] == ['extra']

    def test_missing_links_come_before_extra_links_each_in_the_given_order(self):
        row = self.row(missing_in_device=[[9, GA2], [3, GA1]], extra_in_device=[[4, GA1], [1, GA2]])

        result = findings(self.project(), row)

        assert [(f['kind'], f['object_number']) for f in result] == [
            ('missing', 9), ('missing', 3), ('extra', 4), ('extra', 1)]

    def test_an_object_that_is_not_in_the_project_gets_a_numbered_label(self):
        [item] = findings(self.project(), self.row(extra_in_device=[[7, GA1]]))

        assert item['object_in_project'] is False
        assert translated(item['object_label']) and item['object_label'].values == {'number': 7}

    def test_a_group_address_that_is_not_in_the_project_has_no_name(self):
        [item] = findings(self.project(), self.row(extra_in_device=[[3, '9/7/200']]))

        assert (item['address'], item['address_name']) == ('9/7/200', None)

    def test_the_object_is_looked_up_for_the_device_of_the_row(self):
        [item] = findings(self.project(), self.row(device_id=OTHER, missing_in_device=[[3, GA1]]))

        assert item['object_in_project'] is False

    @pytest.mark.parametrize('row', cases({'device_id': KEY}, {'device_id': KEY, 'missing_in_device': []},
                                          {'device_id': KEY, 'extra_in_device': []}), ids=safe_id)
    def test_a_row_without_differences_has_no_findings(self, row):
        assert findings(self.project(), row.value) == []

    def test_a_row_with_only_one_kind_of_difference_still_lists_it(self):
        result = findings(self.project(), {'device_id': KEY, 'extra_in_device': [[3, GA1]]})

        assert [f['kind'] for f in result] == ['extra']
        assert [f['kind'] for f in findings(self.project(), {'device_id': KEY, 'missing_in_device': [[3, GA1]]})] == [
            'missing']


class TestServiceStart:
    def test_a_new_service_is_idle_and_empty(self):
        snapshot = ScanService(model()).snapshot()

        assert snapshot == {'state': 'idle', 'progress': {'done': 0, 'total': 0, 'current': None},
                            'finished': None, 'rows': []}

    def test_without_a_list_all_real_devices_are_scanned_in_project_order(self):
        project = FakeModel({KEY: '1.1.1', OTHER: '1.1.2', THIRD: '1.1.3'}, dummies={OTHER})
        management = bus(**{'1_1_1': device(), '1_1_3': device()})
        service = ScanService(project)

        scanned(service, management)

        assert management.opened == ['1.1.1', '1.1.3']
        assert service.snapshot()['progress'] == {'done': 2, 'total': 2, 'current': None}

    def test_an_empty_list_means_all_real_devices(self):
        management = bus(**{'1_1_1': device(), '1_1_2': device()})

        scanned(ScanService(model()), management, [])

        assert management.opened == ['1.1.1', '1.1.2']

    def test_a_chosen_list_is_scanned_in_its_own_order(self):
        management = bus(**{'1_1_1': device(), '1_1_2': device()})

        scanned(ScanService(model()), management, [OTHER, KEY])

        assert management.opened == ['1.1.2', '1.1.1']

    def test_a_device_that_is_no_project_device_is_refused_with_all_unknown_names(self):
        async def main():
            ScanService(model()).start(bus(), [KEY, 'x1', 'x2'])

        with refused() as caught:
            run(main())

        assert caught.value.args[0].values == {'devices': 'x1, x2'}

    def test_a_dummy_device_is_not_scannable(self):
        project = FakeModel({KEY: '1.1.1', OTHER: '1.1.2'}, dummies={OTHER})

        async def main():
            ScanService(project).start(bus(), [OTHER])

        with refused():
            run(main())

    def test_a_refused_start_starts_nothing(self):
        service = ScanService(model())
        management = bus()

        async def main():
            with pytest.raises(ValueError):
                service.start(management, ['nope'])
            return service.running, service.snapshot()['progress']

        assert run(main()) == (False, {'done': 0, 'total': 0, 'current': None})
        assert management.opened == []

    def test_the_total_of_the_progress_is_known_at_once(self):
        service = ScanService(model())

        async def main():
            service.start(BusManagement({'1.1.1': Hanging(), '1.1.2': Hanging()}))
            snapshot = service.snapshot()
            service.cancel()
            await settled(service)
            return snapshot

        snapshot = run(main())

        assert snapshot['state'] == 'running'
        assert snapshot['progress'] == {'done': 0, 'total': 2, 'current': None}

    def test_a_second_start_while_a_scan_runs_is_refused(self):
        service = ScanService(model())
        management = BusManagement({'1.1.1': Hanging(), '1.1.2': Hanging()})

        async def main():
            service.start(management)
            with pytest.raises(ScanBusy):
                service.start(management)
            service.cancel()
            await settled(service)

        run(main())

    def test_a_new_scan_can_start_when_the_last_one_ended(self):
        service = ScanService(model())
        management = bus(**{'1_1_1': device(), '1_1_2': device()})

        scanned(service, management)
        scanned(service, management, [KEY])

        assert management.opened == ['1.1.1', '1.1.2', '1.1.1']


class TestServiceRun:
    def test_every_scanned_device_becomes_a_row_with_the_end_time(self):
        service = ScanService(model())

        scanned(service, bus(**{'1_1_1': device(), '1_1_2': device(links=())}))

        snapshot = service.snapshot()
        assert [(r['device_id'], r['status']) for r in snapshot['rows']] == [(KEY, 'match'), (OTHER, 'differs')]
        assert datetime.fromisoformat(snapshot['finished']).utcoffset() == timedelta(0)
        assert snapshot['state'] == 'idle'

    def test_the_current_device_is_shown_while_it_is_read(self):
        service = ScanService(model())
        management = BusManagement({'1.1.1': Hanging()})

        async def main():
            service.start(management, [KEY])
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            current = service.snapshot()['progress']['current']
            service.cancel()
            await settled(service)
            return current, service.snapshot()['progress']

        assert run(main()) == (KEY, {'done': 0, 'total': 1, 'current': None})

    def test_a_silent_device_does_not_stop_the_scan(self):
        service = ScanService(model())

        scanned(service, bus(**{'1_1_2': device()}))

        statuses = {r['device_id']: r['status'] for r in service.snapshot()['rows']}
        assert statuses == {KEY: 'error', OTHER: 'match'}
        assert service.snapshot()['progress']['done'] == 2

    def test_an_unexpected_failure_ends_the_scan_but_keeps_the_rows_and_the_end_time(self, caplog):
        class Failing(FakeModel):
            def individual_address(self, key):
                if key == OTHER:
                    raise RuntimeError('broken project')
                return super().individual_address(key)

        service = ScanService(Failing({KEY: '1.1.1', OTHER: '1.1.2', THIRD: '1.1.3'}))
        management = bus(**{'1_1_1': device(), '1_1_3': device()})

        scanned(service, management)

        snapshot = service.snapshot()
        assert [r['device_id'] for r in snapshot['rows']] == [KEY]
        assert snapshot['finished'] is not None and snapshot['state'] == 'idle'
        assert snapshot['progress'] == {'done': 1, 'total': 3, 'current': None}
        assert any(record.name == 'knxplain' and record.exc_info for record in caplog.records)

    def test_cancelling_ends_the_scan_with_the_end_time_and_keeps_the_finished_rows(self):
        service = ScanService(model())
        management = BusManagement({'1.1.1': system1_device(), '1.1.2': Hanging()})

        async def main():
            service.start(management)
            for _ in range(20):
                await asyncio.sleep(0)
            service.cancel()
            await settled(service)

        run(main())

        snapshot = service.snapshot()
        assert [r['device_id'] for r in snapshot['rows']] == [KEY]
        assert snapshot['finished'] is not None
        assert snapshot['progress'] == {'done': 1, 'total': 2, 'current': None}

    def test_cancelling_without_a_scan_does_nothing(self):
        service = ScanService(model())

        service.cancel()

        assert service.snapshot()['state'] == 'idle'

    def test_a_scan_that_has_not_ended_has_no_end_time(self):
        service = ScanService(model())

        async def main():
            service.start(BusManagement({'1.1.1': Hanging()}), [KEY])
            finished = service.snapshot()['finished']
            service.cancel()
            await settled(service)
            return finished

        assert run(main()) is None


class TestSnapshot:
    def test_the_rows_follow_the_order_of_the_project_devices(self):
        service = ScanService(model())

        scanned(service, bus(**{'1_1_1': device(), '1_1_2': device()}), [OTHER, KEY])

        assert [r['device_id'] for r in service.snapshot()['rows']] == [KEY, OTHER]

    def test_a_row_of_a_device_that_left_the_project_comes_last(self, tmp_path):
        path = tmp_path / 'scan.json'
        scanned(ScanService(model(), path), bus(**{'1_1_1': device(), '1_1_2': device()}))
        smaller = FakeModel({OTHER: '1.1.2'})

        snapshot = ScanService(smaller, path).snapshot()

        assert [r['device_id'] for r in snapshot['rows']] == [OTHER, KEY]

    def test_every_row_carries_its_findings_without_changing_the_stored_row(self):
        service = ScanService(model(objects={(KEY, 3): 'Channel'}))

        scanned(service, bus(**{'1_1_1': device(links=((3, 1),)), '1_1_2': device()}))

        first = service.snapshot()['rows'][0]
        assert [(f['kind'], f['object_label']) for f in first['findings']] == [
            ('missing', first['findings'][0]['object_label']), ('extra', 'Channel')]
        assert 'findings' not in service._rows[KEY]

    def test_the_progress_of_a_snapshot_is_a_copy(self):
        service = ScanService(model())
        service.snapshot()['progress']['done'] = 99

        assert service.snapshot()['progress']['done'] == 0

    def test_a_rebound_project_is_used_for_the_findings_from_now_on(self):
        service = ScanService(model())
        scanned(service, bus(**{'1_1_1': device(links=((3, 1),)), '1_1_2': device()}))
        before = service.snapshot()['rows'][0]['findings']

        service.rebind(model(objects={(KEY, 3): 'Renamed'}))

        after = service.snapshot()['rows'][0]['findings']
        assert before[1]['object_in_project'] is False
        assert after[1]['object_label'] == 'Renamed'

    def test_a_rebound_project_is_scanned_from_now_on(self):
        service = ScanService(model())
        service.rebind(FakeModel({THIRD: '1.1.3'}))
        management = bus(**{'1_1_3': device()})

        scanned(service, management)

        assert management.opened == ['1.1.3']


class TestSavedScan:
    def test_the_rows_and_the_end_time_are_saved_after_a_scan(self, tmp_path):
        path = tmp_path / 'scan.json'
        service = ScanService(model(), path)

        scanned(service, bus(**{'1_1_1': device(), '1_1_2': device()}))

        saved = json.loads(path.read_text())
        assert (saved['format'], saved['version']) == ('knxplain-scan', 2)
        assert saved['finished'] == service.snapshot()['finished']
        assert [row['device_id'] for row in saved['rows']] == [KEY, OTHER]

    def test_the_saved_rows_do_not_hold_the_findings(self, tmp_path):
        path = tmp_path / 'scan.json'

        scanned(ScanService(model(), path), bus(**{'1_1_1': device(), '1_1_2': device()}))

        assert all('findings' not in row for row in json.loads(path.read_text())['rows'])

    def test_each_device_is_saved_as_soon_as_it_is_read(self, tmp_path):
        path = tmp_path / 'scan.json'
        service = ScanService(model(), path)
        management = BusManagement({'1.1.1': system1_device(), '1.1.2': Hanging()})

        async def main():
            service.start(management)
            for _ in range(20):
                await asyncio.sleep(0)
            saved = json.loads(path.read_text())
            service.cancel()
            await settled(service)
            return saved

        saved = run(main())

        assert [row['device_id'] for row in saved['rows']] == [KEY]
        assert saved['finished'] is None

    def test_a_new_service_loads_the_saved_scan(self, tmp_path):
        path = tmp_path / 'scan.json'
        first = ScanService(model(), path)
        scanned(first, bus(**{'1_1_1': device(), '1_1_2': device(links=())}))

        second = ScanService(model(), path)

        assert second.snapshot()['rows'] == first.snapshot()['rows']
        assert second.snapshot()['finished'] == first.snapshot()['finished']

    def test_the_folder_of_the_file_is_created(self, tmp_path):
        path = tmp_path / 'deep' / 'er' / 'scan.json'

        scanned(ScanService(model(), path), bus(**{'1_1_1': device(), '1_1_2': device()}))

        assert path.is_file()

    def test_no_temporary_file_stays_behind(self, tmp_path):
        path = tmp_path / 'scan.json'

        scanned(ScanService(model(), path), bus(**{'1_1_1': device(), '1_1_2': device()}))

        assert [p.name for p in tmp_path.iterdir()] == ['scan.json']

    def test_names_are_saved_as_they_are_written(self, tmp_path):
        path = tmp_path / 'scan.json'
        project = FakeModel({KEY: '1.1.1'}, names={KEY: 'Küche'})

        scanned(ScanService(project, path), bus(**{'1_1_1': device()}))

        assert 'Küche' in path.read_text(encoding='utf-8')

    def test_the_file_is_indented(self, tmp_path):
        path = tmp_path / 'scan.json'

        scanned(ScanService(model(), path), bus(**{'1_1_1': device(), '1_1_2': device()}))

        assert path.read_text().startswith('{\n "format"')

    def test_without_a_path_nothing_is_written(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        scanned(ScanService(model()), bus(**{'1_1_1': device(), '1_1_2': device()}))

        assert list(tmp_path.iterdir()) == []

    def test_a_path_without_a_file_gives_an_empty_service(self, tmp_path):
        assert ScanService(model(), tmp_path / 'none.json').snapshot()['rows'] == []

    def test_the_end_time_of_the_file_is_kept(self, tmp_path):
        path = tmp_path / 'scan.json'
        path.write_text(json.dumps({'format': 'knxplain-scan', 'version': 2, 'finished': 'then', 'rows': []}))

        assert ScanService(model(), path).snapshot()['finished'] == 'then'

    def test_a_file_without_an_end_time_loads(self, tmp_path):
        path = tmp_path / 'scan.json'
        path.write_text(json.dumps({'format': 'knxplain-scan', 'version': 2, 'rows': []}))

        assert ScanService(model(), path).snapshot()['finished'] is None


class TestUnsupportedFile:
    @pytest.mark.parametrize('content', cases(
        {'format': 'other', 'version': 2, 'rows': []}, {'format': 'knxplain-scan', 'version': 1, 'rows': []},
        {'format': 'knxplain-scan', 'version': 3, 'rows': []}, {'format': 'knxplain-scan', 'version': '2', 'rows': []},
        {'format': 'knxplain-scan', 'rows': []}, {'version': 2, 'rows': []},
        {'format': 'knxplain-scan', 'version': 2}, {'format': 'knxplain-scan', 'version': 2, 'rows': None},
        {'format': 'knxplain-scan', 'version': 2, 'rows': [{'address': '1.1.1'}]},
        {'format': 'knxplain-scan', 'version': 2, 'rows': ['text']},
        {'format': 'knxplain-scan', 'version': 2, 'rows': [{'device_id': '1.1.1'}]},
        {'format': 'knxplain-scan', 'version': 2, 'rows': [{'device_id': KEY.upper()}]},
        {'format': 'knxplain-scan', 'version': 2, 'rows': [{'device_id': 5}]},
        [], 'text', 5, None,
    ), ids=safe_id)
    def test_a_file_in_another_format_or_with_a_damaged_row_is_refused(self, tmp_path, content):
        path = tmp_path / 'scan.json'
        path.write_text(json.dumps(content.value))

        with refused() as caught:
            ScanService(model(), path)

        assert 'not supported or is damaged' in caught.value.args[0].source

    @pytest.mark.parametrize('content', cases(
        {'format': 'other', 'version': 2, 'rows': []}, {'format': 'knxplain-scan', 'version': 1, 'rows': []},
        [], 'text',
    ), ids=safe_id)
    def test_a_file_in_another_format_is_refused_for_its_format_first(self, tmp_path, content):
        path = tmp_path / 'scan.json'
        path.write_text(json.dumps(content.value))

        with refused() as caught:
            ScanService(model(), path)

        assert translated(caught.value.__cause__.args[0])
        assert 'format is not supported' in caught.value.__cause__.args[0].source

    @pytest.mark.parametrize('text', ['', '{', 'not json', '{"format": "knxplain-scan",'])
    def test_a_file_that_is_no_json_is_refused(self, tmp_path, text):
        path = tmp_path / 'scan.json'
        path.write_text(text)

        with refused() as caught:
            ScanService(model(), path)

        assert 'not supported or is damaged' in caught.value.args[0].source

    def test_the_rows_are_checked_by_device_id_before_the_service_is_used(self, tmp_path):
        path = tmp_path / 'scan.json'
        path.write_text(json.dumps({'format': 'knxplain-scan', 'version': 2,
                                    'rows': [{'device_id': KEY}, {'device_id': '1.1.2'}]}))

        with refused():
            ScanService(model(), path)

    def test_a_valid_file_with_rows_loads_them_by_device(self, tmp_path):
        path = tmp_path / 'scan.json'
        rows = [{'device_id': OTHER, 'status': 'match'}, {'device_id': KEY, 'status': 'differs'}]
        path.write_text(json.dumps({'format': 'knxplain-scan', 'version': 2, 'rows': rows}))

        snapshot = ScanService(model(), path).snapshot()

        assert [(r['device_id'], r['status']) for r in snapshot['rows']] == [(KEY, 'differs'), (OTHER, 'match')]
