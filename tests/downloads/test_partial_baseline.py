"""Bounded read-only observations before a partial download. No bus: the management, the reader and the property
reads are fakes with a device in memory."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import hashlib

import pytest

from downloads.ids import safe_id
from knxplain.downloads import partial_baseline
from knxplain.downloads.partial_baseline import collect_partial_baseline, metadata, now

CONTRACT = {'types': {4: 3, 5: 4}}
IDENTITY_4 = bytes.fromhex('0083' '0b5e' '0b')
IDENTITY_5 = bytes.fromhex('0083' '0b5f' '02')
REFERENCE_4 = bytes.fromhex('00000100')
REFERENCE_5 = bytes.fromhex('00000200')
OBJECT_LIST = [0, 9, 3, 4]  # the runtime object index is the position: type 3 at index 2, type 4 at index 3
ADDRESS = '1.1.5'


def run(coroutine):
    return asyncio.run(coroutine)


def device_values(io=None, **changes):
    """(object, property) -> bytes of the device; the interface object list is served from `io`."""
    values = {(2, 1): (3).to_bytes(2, 'big'), (3, 1): (4).to_bytes(2, 'big'),
              (2, 5): b'\x03', (2, 7): REFERENCE_4, (2, 13): IDENTITY_4,
              (3, 5): b'\x01', (3, 7): REFERENCE_5, (3, 13): IDENTITY_5}
    return values | changes


class Management:
    """Hands out one connection; remembers who was addressed."""

    def __init__(self, fail=None):
        self.addressed, self.fail = [], fail

    @asynccontextmanager
    async def connection(self, address):
        self.addressed.append(address)
        if self.fail:
            raise self.fail
        yield 'connection'


class Device:
    """Fake of `dmp_interface_object_read_r` with the memory of a device. `log` holds (object, pid, count, start)."""

    def __init__(self, monkeypatch, *, io=OBJECT_LIST, values=None, mask=0x07B0, mask_error=None):
        self.io, self.values, self.log, self.mask = list(io), values or device_values(), [], mask
        self.readers, self.mask_error, self.asked_by = [], mask_error, []
        monkeypatch.setattr(partial_baseline, 'ReadOnlyConnection', self.reader)
        monkeypatch.setattr(partial_baseline, 'read_device_mask', self.read_mask)
        monkeypatch.setattr(partial_baseline, 'dmp_interface_object_read_r', self.read)

    def reader(self, connection):
        reader = type('Reader', (), {'audit': [], 'connection': connection})()
        self.readers.append(reader)
        return reader

    async def read_mask(self, reader):
        self.asked_by.append(reader)
        if self.mask_error:
            raise self.mask_error
        return self.mask

    async def read(self, reader, obj, pid, count, start):
        self.asked_by.append(reader)
        self.log.append((obj, pid, count, start))
        if (obj, pid) == (0, 71):
            if start == 0:
                return len(self.io).to_bytes(2, 'big')
            return b''.join(kind.to_bytes(2, 'big') for kind in self.io[start - 1:start - 1 + count])
        return self.values[obj, pid]


class TestNow:
    def test_the_time_is_an_iso_stamp_in_utc(self):
        stamp = datetime.fromisoformat(now())

        assert stamp.utcoffset() == timedelta(0)

    def test_the_time_is_the_present_one(self):
        stamp = datetime.fromisoformat(now())

        assert abs(datetime.now(stamp.tzinfo) - stamp) < timedelta(seconds=5)


class TestMetadata:
    def test_a_stable_device_gives_a_complete_observation(self, monkeypatch):
        Device(monkeypatch)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['complete'] is True
        assert 'error' not in result
        assert result['mask'] == 0x07B0
        assert result['mapping'] == {4: 2, 5: 3}

    def test_the_properties_are_keyed_by_reference_and_property_with_their_hex(self, monkeypatch):
        Device(monkeypatch)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['properties'] == {'4/5': '03', '4/7': '00000100', '4/13': '00830b5e0b',
                                        '5/5': '01', '5/7': '00000200', '5/13': '00830b5f02'}

    def test_the_audit_of_the_read_only_connection_is_part_of_the_result(self, monkeypatch):
        device = Device(monkeypatch)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['audit'] is device.readers[0].audit

    def test_the_observation_is_stamped_with_start_and_end(self, monkeypatch):
        Device(monkeypatch)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert datetime.fromisoformat(result['started']) <= datetime.fromisoformat(result['finished'])

    def test_the_device_is_addressed_by_its_individual_address(self, monkeypatch):
        Device(monkeypatch)
        management = Management()

        run(metadata(management, ADDRESS, CONTRACT))

        [address] = management.addressed
        assert str(address) == ADDRESS

    def test_the_reader_wraps_the_connection(self, monkeypatch):
        device = Device(monkeypatch)

        run(metadata(Management(), ADDRESS, CONTRACT))

        assert device.readers[0].connection == 'connection'

    def test_every_read_goes_through_the_read_only_reader(self, monkeypatch):
        device = Device(monkeypatch)

        run(metadata(Management(), ADDRESS, CONTRACT))

        [reader] = device.readers
        assert device.asked_by and all(asked is reader for asked in device.asked_by)

    def test_an_object_that_is_neither_program_has_no_identity_read(self, monkeypatch):
        values = device_values() | {(1, 1): (9).to_bytes(2, 'big'), (1, 5): b'\x07', (1, 7): b'\x00\x00\x00\x09'}
        Device(monkeypatch, values=values)

        result = run(metadata(Management(), ADDRESS, {'types': {4: 3, 5: 4, 3: 9}}))

        assert result['complete'] is True
        assert sorted(k for k in result['properties'] if k.startswith('3/')) == ['3/5', '3/7']

    def test_the_object_list_is_read_in_blocks_of_four(self, monkeypatch):
        io = [0, 9, 3, 4, 1, 2, 5, 6, 7]
        device = Device(monkeypatch, io=io)

        run(metadata(Management(), ADDRESS, {'types': {}}))

        reads = [(c, s) for o, p, c, s in device.log if (o, p) == (0, 71)]
        assert reads == [(1, 0), (4, 1), (4, 5), (1, 9)]

    def test_a_list_of_exactly_four_is_one_block(self, monkeypatch):
        device = Device(monkeypatch)

        run(metadata(Management(), ADDRESS, CONTRACT))

        assert [(c, s) for o, p, c, s in device.log if (o, p) == (0, 71)] == [(1, 0), (4, 1)]

    def test_a_list_of_five_has_a_second_block_of_one(self, monkeypatch):
        device = Device(monkeypatch, io=[0, 9, 3, 4, 1])

        run(metadata(Management(), ADDRESS, {'types': {}}))

        assert [(c, s) for o, p, c, s in device.log if (o, p) == (0, 71)] == [(1, 0), (4, 1), (1, 5)]

    def test_the_kinds_of_all_blocks_are_joined_in_order(self, monkeypatch):
        io = [0, 9, 1, 2, 3, 4]
        Device(monkeypatch, io=io)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['mapping'] == {4: 4, 5: 5}

    def test_the_reads_use_the_argument_order_of_the_procedure(self, monkeypatch):
        device = Device(monkeypatch)

        run(metadata(Management(), ADDRESS, CONTRACT))

        assert device.log[0] == (0, 71, 1, 0)
        assert (2, 13, 1, 1) in device.log

    @pytest.mark.parametrize('count', [1, 256])
    def test_the_bounds_of_the_object_count_are_allowed(self, monkeypatch, count):
        Device(monkeypatch, io=[7] * count)

        result = run(metadata(Management(), ADDRESS, {'types': {}}))

        assert result['complete'] is True

    @pytest.mark.parametrize('count', [0, 257])
    def test_an_invalid_object_count_is_an_error_without_any_further_read(self, monkeypatch, count):
        device = Device(monkeypatch, io=[7] * count)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['complete'] is False
        assert result['error']['type'] == 'ValueError'
        assert device.log == [(0, 71, 1, 0)]
        assert 'mapping' not in result

    def test_a_block_of_the_wrong_length_is_an_error(self, monkeypatch):
        device = Device(monkeypatch)
        original = device.read

        async def short(reader, obj, pid, count, start):
            raw = await original(reader, obj, pid, count, start)
            return raw[:-1] if (obj, pid, start) == (0, 71, 1) else raw

        monkeypatch.setattr(partial_baseline, 'dmp_interface_object_read_r', short)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['complete'] is False
        assert result['error']['type'] == 'ValueError'

    @pytest.mark.parametrize('io', [[0, 9, 3], [0, 9, 3, 3, 4], [0, 9, 4, 4, 3, 3]], ids=safe_id)
    def test_a_type_that_is_not_unique_in_the_list_is_an_error(self, monkeypatch, io):
        Device(monkeypatch, io=io)

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['complete'] is False
        assert result['error']['type'] == 'ValueError'
        assert 'properties' not in result

    def test_a_type_that_occurs_once_is_unique(self, monkeypatch):
        Device(monkeypatch, io=[3, 4, 9, 9])

        assert run(metadata(Management(), ADDRESS, CONTRACT))['mapping'] == {4: 0, 5: 1}

    def test_an_object_that_changed_its_type_is_an_error(self, monkeypatch):
        Device(monkeypatch, values=device_values() | {(3, 1): (9).to_bytes(2, 'big')})

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['complete'] is False
        assert result['error']['type'] == 'ValueError'
        assert result['properties'] == {k: v for k, v in result['properties'].items() if k.startswith('4/')}

    @pytest.mark.parametrize(('key', 'raw'), [((2, 5), b'\x01\x02'), ((2, 5), b''), ((2, 7), b'\x00\x00\x01'),
                                              ((2, 7), b'\x00\x00\x00\x00\x01'), ((2, 13), b'\x00\x83\x0b\x5e'),
                                              ((3, 13), b'\x00\x83\x0b\x5e\x0b\x00')], ids=safe_id)
    def test_a_property_of_the_wrong_width_is_an_error(self, monkeypatch, key, raw):
        Device(monkeypatch, values=device_values() | {key: raw})

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['complete'] is False
        assert result['error']['type'] == 'ValueError'

    def test_an_error_keeps_what_was_read_until_then(self, monkeypatch):
        Device(monkeypatch, values=device_values() | {(2, 13): b'\x01'})

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['properties'] == {'4/5': '03', '4/7': '00000100'}
        assert result['mapping'] == {4: 2, 5: 3}

    def test_a_failure_of_the_connection_is_an_error_of_the_observation(self, monkeypatch):
        Device(monkeypatch)

        result = run(metadata(Management(fail=RuntimeError('no gateway')), ADDRESS, CONTRACT))

        assert result['complete'] is False
        assert result['error'] == {'type': 'RuntimeError', 'message': 'no gateway'}
        assert result['audit'] == []
        assert 'finished' in result

    def test_a_failed_mask_read_is_an_error_with_the_audit_so_far(self, monkeypatch):
        device = Device(monkeypatch, mask_error=OSError('mask'))

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert result['error'] == {'type': 'OSError', 'message': 'mask'}
        assert result['audit'] is device.readers[0].audit
        assert 'mask' not in result

    def test_a_cancellation_is_not_swallowed(self, monkeypatch):
        Device(monkeypatch, mask_error=asyncio.CancelledError())

        with pytest.raises(asyncio.CancelledError):
            run(metadata(Management(), ADDRESS, CONTRACT))

    def test_the_observation_of_a_failure_is_still_stamped(self, monkeypatch):
        Device(monkeypatch, mask_error=OSError('mask'))

        result = run(metadata(Management(), ADDRESS, CONTRACT))

        assert datetime.fromisoformat(result['started']) <= datetime.fromisoformat(result['finished'])

    def test_an_empty_contract_needs_no_object(self, monkeypatch):
        Device(monkeypatch)

        result = run(metadata(Management(), ADDRESS, {'types': {}}))

        assert (result['complete'], result['mapping'], result['properties']) == (True, {}, {})


class TestErrorReasons:
    """The reason of a refused observation is a readable text, never empty and never the text of `None`."""

    def short_block(self, device):
        original = device.read

        async def short(reader, obj, pid, count, start):
            raw = await original(reader, obj, pid, count, start)
            return raw[:-1] if (obj, pid, start) == (0, 71, 1) else raw

        return {'dmp_interface_object_read_r': short}

    @pytest.mark.parametrize('case', ['count-0', 'count-257', 'short-block', 'not-unique', 'type-changed', 'width'])
    def test_every_refusal_has_a_text(self, monkeypatch, case):
        io = {'count-0': [], 'count-257': [7] * 257, 'not-unique': [0, 9, 3, 3, 4]}.get(case, OBJECT_LIST)
        values = {'type-changed': device_values() | {(3, 1): (9).to_bytes(2, 'big')},
                  'width': device_values() | {(2, 5): b'\x01\x02'}}.get(case)
        device = Device(monkeypatch, io=io, values=values)
        if case == 'short-block':
            monkeypatch.setattr(partial_baseline, 'dmp_interface_object_read_r', self.short_block(device)[
                'dmp_interface_object_read_r'])

        error = run(metadata(Management(), ADDRESS, CONTRACT))['error']

        assert error['type'] == 'ValueError'
        assert error['message'] not in ('', 'None')
        assert len(error['message']) > 10

    def test_a_device_that_changed_during_the_read_has_a_text(self, monkeypatch):
        Collection(monkeypatch, observations=[observation(), observation(mask=0x0705)])

        message = collect()['error']['message']

        assert message not in ('', 'None')
        assert len(message) > 10


class FakeExecution:
    """`PartialExecution` of the baseline: the source of the archive is faked."""
    instances = []

    def __init__(self, raw, mode):
        self.raw, self.mode = raw, mode
        FakeExecution.instances.append(self)

    def source(self):
        return APP, original_image(), CONTRACT


class App:
    mask_version = 0x07B0


APP = App()


def original_image(data='01020304'):
    return {'address': ADDRESS, 'product_sha256': 'cd' * 32,
            'source_snapshot': {'segments': [{'id': 'seg', 'size': 4, 'data_hex': data}]}}


def snapshot_of(data='01020304'):
    return {'segments': [{'id': 'seg', 'size': 4, 'data_hex': data}], 'complete': True}


def observation(*, complete=True, mask=0x07B0, mapping=None, properties=None, **extra):
    return {'complete': complete, 'mask': mask, 'mapping': {4: 2, 5: 3} if mapping is None else mapping,
            'properties': {'4/5': '03', '4/7': '00000100', '4/13': '00830b5e0b',
                           '5/5': '01', '5/7': '00000200', '5/13': '00830b5f02'} if properties is None
            else properties, 'audit': [], 'started': 't0', 'finished': 't1'} | extra


class Collection:
    """Fakes of the observation, the configuration read and the compiler; every call is recorded."""

    def __init__(self, monkeypatch, *, observations=None, snapshot=None, read_error=None, plan=None):
        FakeExecution.instances = []
        self.observations = list(observations if observations is not None else [observation(), observation()])
        self.calls, self.read_error = [], read_error
        self.snapshot = snapshot_of() if snapshot is None else snapshot
        self.plan = plan if plan is not None else {'blockers': [], 'resource_binding_complete': True}
        monkeypatch.setattr(partial_baseline, 'PartialExecution', FakeExecution)
        monkeypatch.setattr(partial_baseline, 'metadata', self.metadata)
        monkeypatch.setattr(partial_baseline, 'read_configuration', self.read_configuration)
        monkeypatch.setattr(partial_baseline, 'compile_partial_download', self.compile)

    async def metadata(self, management, address, contract):
        self.calls.append(('metadata', management, address, contract))
        return self.observations.pop(0)

    async def read_configuration(self, management, address, app, product_sha256):
        self.calls.append(('read_configuration', management, address, app, product_sha256))
        if self.read_error:
            raise self.read_error
        return self.snapshot

    def compile(self, app, image, **options):
        self.calls.append(('compile', app, image, options))
        return self.plan


RAW = b'archive-bytes'


def collect(**options):
    return run(collect_partial_baseline(RAW, 'management', **options))


class TestCollectReport:
    def test_the_report_names_the_archive_and_the_device_and_claims_nothing(self, monkeypatch):
        Collection(monkeypatch)

        report = collect()

        assert report['format'] == 'knxplain-partial-baseline'
        assert report['version'] == 1
        assert report['address'] == ADDRESS
        assert report['archive_sha256'] == hashlib.sha256(RAW).hexdigest()
        assert (report['read_only'], report['written']) == (True, False)
        assert (report['download_ready'], report['hardware_verified'], report['atomic_snapshot']) == (
            False, False, False)

    def test_the_execution_context_is_the_parameter_mode_of_the_archive(self, monkeypatch):
        Collection(monkeypatch)

        collect()

        [execution] = FakeExecution.instances
        assert (execution.raw, execution.mode) == (RAW, 'par')

    def test_a_complete_acquisition_is_marked_complete_with_its_scope(self, monkeypatch):
        Collection(monkeypatch)

        report = collect()

        assert report['complete'] is True
        assert report['acquisition_scope'] == (
            'stable metadata around supported configuration read; not an atomic hardware snapshot')
        assert 'error' not in report

    def test_the_report_is_stamped_with_start_and_end(self, monkeypatch):
        Collection(monkeypatch)

        report = collect()

        assert datetime.fromisoformat(report['started']) <= datetime.fromisoformat(report['finished'])

    def test_the_observations_around_the_read_and_the_snapshot_are_kept(self, monkeypatch):
        fake = Collection(monkeypatch)
        before, after = fake.observations

        report = collect()

        assert report['observations'] == [before, after]
        assert report['snapshot'] == fake.snapshot

    def test_the_device_is_observed_by_the_address_of_the_image_with_the_contract(self, monkeypatch):
        fake = Collection(monkeypatch)

        collect()

        assert fake.calls[0] == ('metadata', 'management', ADDRESS, CONTRACT)
        assert fake.calls[2] == ('metadata', 'management', ADDRESS, CONTRACT)

    def test_the_configuration_is_read_between_the_two_observations(self, monkeypatch):
        fake = Collection(monkeypatch)

        collect()

        assert [c[0] for c in fake.calls] == ['metadata', 'read_configuration', 'metadata', 'compile']
        assert fake.calls[1] == ('read_configuration', 'management', ADDRESS, APP, 'cd' * 32)

    def test_the_compiler_gets_the_observations_and_the_references_as_bytes(self, monkeypatch):
        fake = Collection(monkeypatch)

        report = collect()

        _, app, image, options = fake.calls[3]
        assert app is APP
        assert image['address'] == ADDRESS
        assert options['mode'] == 'par'
        assert options['baseline'] == {4: REFERENCE_4, 5: REFERENCE_5}
        assert options['observations'] == {
            'mask_compatible': True,
            'ap1_state': 3, 'ap1': {'manufacturer': 0x0083, 'number': 0x0b5e, 'version': 0x0b},
            'ap2_state': 1, 'ap2': {'manufacturer': 0x0083, 'number': 0x0b5f, 'version': 2}}
        assert report['observations_for_compiler'] == options['observations']

    def test_the_references_for_the_reviewer_are_hex_texts_by_reference_text(self, monkeypatch):
        Collection(monkeypatch)

        report = collect()

        assert report['baseline_for_compiler'] == {'4': '00000100', '5': '00000200'}

    def test_the_states_are_read_as_hex(self, monkeypatch):
        props = observation()['properties'] | {'4/5': 'ff', '5/5': '10'}
        Collection(monkeypatch, observations=[observation(properties=props), observation(properties=props)])

        report = collect()

        assert (report['observations_for_compiler']['ap1_state'],
                report['observations_for_compiler']['ap2_state']) == (255, 16)

    def test_the_identity_is_read_big_endian(self, monkeypatch):
        props = observation()['properties'] | {'4/13': '0102030405'}
        Collection(monkeypatch, observations=[observation(properties=props), observation(properties=props)])

        ap1 = collect()['observations_for_compiler']['ap1']

        assert ap1 == {'manufacturer': 0x0102, 'number': 0x0304, 'version': 5}

    @pytest.mark.parametrize(('mask', 'compatible'), [(0x07B0, True), (0x07B1, False), (None, False)])
    def test_the_mask_must_be_the_mask_of_the_product(self, monkeypatch, mask, compatible):
        Collection(monkeypatch, observations=[observation(mask=mask), observation(mask=mask)])

        assert collect()['observations_for_compiler']['mask_compatible'] is compatible

    def test_the_plan_is_the_one_of_the_compiler(self, monkeypatch):
        Collection(monkeypatch, plan={'blockers': [], 'resource_binding_complete': True, 'marker': 1})

        assert collect()['partial_plan']['marker'] == 1

    def test_a_matching_payload_is_reported_and_leaves_the_plan_open(self, monkeypatch):
        Collection(monkeypatch)

        report = collect()

        assert report['archive_parameter_payload_matches'] is True
        assert report['partial_plan']['blockers'] == []
        assert report['partial_plan']['resource_binding_complete'] is True

    def test_a_payload_that_differs_from_the_archive_blocks_the_plan(self, monkeypatch):
        Collection(monkeypatch, snapshot=snapshot_of('01020399'))

        report = collect()

        assert report['archive_parameter_payload_matches'] is False
        assert report['partial_plan']['blockers'] == [{'code': 'fresh_parameter_payload_differs_from_archive'}]
        assert report['partial_plan']['resource_binding_complete'] is False
        assert report['complete'] is True

    def test_a_payload_of_another_size_is_a_difference(self, monkeypatch):
        snapshot = {'segments': [{'id': 'seg', 'size': 5, 'data_hex': '0102030400'}]}
        Collection(monkeypatch, snapshot=snapshot)

        assert collect()['archive_parameter_payload_matches'] is False

    def test_a_payload_in_another_segment_is_a_difference(self, monkeypatch):
        snapshot = {'segments': [{'id': 'other', 'size': 4, 'data_hex': '01020304'}]}
        Collection(monkeypatch, snapshot=snapshot)

        assert collect()['archive_parameter_payload_matches'] is False

    def test_an_extra_segment_in_the_fresh_read_is_a_difference(self, monkeypatch):
        snapshot = snapshot_of()
        snapshot['segments'].append({'id': 'more', 'size': 1, 'data_hex': '00'})
        Collection(monkeypatch, snapshot=snapshot)

        assert collect()['archive_parameter_payload_matches'] is False


class TestCollectRefusals:
    def test_an_incomplete_first_observation_ends_the_acquisition_early(self, monkeypatch):
        fake = Collection(monkeypatch, observations=[observation(complete=False, error={'type': 'X'})])

        report = collect()

        assert report['complete'] is False
        assert len(report['observations']) == 1
        assert 'snapshot' not in report and 'partial_plan' not in report
        assert [c[0] for c in fake.calls] == ['metadata']
        assert 'error' not in report

    def test_an_early_end_is_still_stamped(self, monkeypatch):
        Collection(monkeypatch, observations=[observation(complete=False)])

        report = collect()

        assert datetime.fromisoformat(report['started']) <= datetime.fromisoformat(report['finished'])

    def test_an_incomplete_second_observation_is_an_error(self, monkeypatch):
        Collection(monkeypatch, observations=[observation(), observation(complete=False)])

        report = collect()

        assert report['complete'] is False
        assert report['error']['type'] == 'ValueError'
        assert len(report['observations']) == 2
        assert 'partial_plan' not in report

    @pytest.mark.parametrize('field', ['mask', 'mapping', 'properties'])
    def test_a_device_that_changed_during_the_read_is_an_error(self, monkeypatch, field):
        changed = {'mask': 0x0705, 'mapping': {4: 3, 5: 2}, 'properties': {'4/5': '09'}}
        Collection(monkeypatch, observations=[observation(), observation(**{field: changed[field]})])

        report = collect()

        assert report['complete'] is False
        assert report['error']['type'] == 'ValueError'
        assert 'partial_plan' not in report

    def test_a_difference_in_stamps_and_audit_alone_is_no_change(self, monkeypatch):
        Collection(monkeypatch, observations=[observation(), observation(started='t9', finished='t9',
                                                                        audit=[{'type': 'x'}])])

        assert collect()['complete'] is True

    def test_a_failed_read_of_the_configuration_is_an_error_of_the_report(self, monkeypatch):
        Collection(monkeypatch, read_error=OSError('gateway lost'))

        report = collect()

        assert report['complete'] is False
        assert report['error'] == {'type': 'OSError', 'message': 'gateway lost'}
        assert len(report['observations']) == 1
        assert 'partial_snapshot' not in report
        assert 'finished' in report

    def test_the_snapshot_of_a_failed_read_is_kept_for_the_review(self, monkeypatch):
        error = OSError('partial')
        error.snapshot = {'segments': ['half']}
        Collection(monkeypatch, read_error=error)

        report = collect()

        assert report['partial_snapshot'] == {'segments': ['half']}

    def test_an_error_without_snapshot_leaves_none(self, monkeypatch):
        error = OSError('partial')
        error.snapshot = None
        Collection(monkeypatch, read_error=error)

        assert 'partial_snapshot' not in collect()

    def test_an_empty_snapshot_of_an_error_is_still_kept(self, monkeypatch):
        error = OSError('partial')
        error.snapshot = {}
        Collection(monkeypatch, read_error=error)

        assert collect()['partial_snapshot'] == {}

    def test_a_cancellation_is_not_swallowed(self, monkeypatch):
        Collection(monkeypatch, read_error=asyncio.CancelledError())

        with pytest.raises(asyncio.CancelledError):
            collect()

    def test_the_compiler_is_not_asked_after_a_changed_device(self, monkeypatch):
        fake = Collection(monkeypatch, observations=[observation(), observation(mask=0x0705)])

        collect()

        assert 'compile' not in [c[0] for c in fake.calls]

    def test_a_slow_acquisition_ends_with_the_timeout_as_error(self, monkeypatch):
        fake = Collection(monkeypatch)

        async def slow(management, address, contract):
            await asyncio.sleep(5)

        monkeypatch.setattr(partial_baseline, 'metadata', slow)

        report = collect(timeout=0.05)

        assert report['complete'] is False
        assert report['error']['type'] == 'TimeoutError'
        assert 'finished' in report
        assert fake.calls == []

    def test_the_default_timeout_is_three_minutes(self, monkeypatch):
        Collection(monkeypatch)
        seen = []
        real = asyncio.timeout

        def recording(delay):
            seen.append(delay)
            return real(delay)

        monkeypatch.setattr(partial_baseline.asyncio, 'timeout', recording)

        collect()

        assert seen == [180]

    def test_the_timeout_of_the_caller_is_used(self, monkeypatch):
        Collection(monkeypatch)
        seen = []
        real = asyncio.timeout

        def recording(delay):
            seen.append(delay)
            return real(delay)

        monkeypatch.setattr(partial_baseline.asyncio, 'timeout', recording)

        collect(timeout=7)

        assert seen == [7]

    def test_a_missing_segment_list_in_the_snapshot_is_an_error_of_the_report(self, monkeypatch):
        Collection(monkeypatch, snapshot={})

        report = collect()

        assert report['error']['type'] == 'KeyError'
        assert report['complete'] is False
