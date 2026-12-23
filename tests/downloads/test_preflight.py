"""Read-only preflight of a restore candidate: diagnostics over a fake management connection, never a real bus."""
import asyncio
import copy
import math
import zipfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from xknx.exceptions import (CommunicationError, ManagementConnectionError, ManagementConnectionRefused,
                             ManagementConnectionTimeout)
from xknx.telegram import apci

from configuration.conftest import refused
from downloads.ids import safe_id
from downloads.preflight_fakes import (ENDPOINT, GATEWAY, MASK, PROGRAM_BYTES, TARGET, TUNNEL, FakeContext,
                                       FakeDevice, FakeLocalConnection, FakeManagement, candidate_contract,
                                       candidate_image, local_replies, prop, router_device, thaw)
from knxplain.configuration.image import IMAGE_VERSION
from knxplain.downloads import preflight
from knxplain.downloads.adapter.read_only import ReadOnlyManagementAdapter
from knxplain.downloads.engine import SimulationError
from knxplain.downloads.path import LocalPropertyProblem
from knxplain.downloads.preflight import (DownloadPreflight, PreflightMismatch, bounded_context, error_status,
                                          inspect_archive, observe_gateway_addresses, require_restore_candidate)
from knxplain.downloads.runtime import CapacityProbeStatus
from knxplain.transport.apdu import APDUCapacity, APDUError, PropertyAccessError, PropertyDescriptionProblem
from knxplain.transport.apdu import PropertyReadRefused


def make_engine(device=None, image=None, contract=None, request_timeout=1):
    device = FakeDevice() if device is None else device
    return DownloadPreflight(candidate_image() if image is None else image,
                             ReadOnlyManagementAdapter(device, device.address),
                             candidate_contract() if contract is None else contract, request_timeout)


def discovered(device=None, **options):
    """An engine after the shared discovery, like `inspect` leaves it before the rights check."""
    engine = make_engine(device, **options)
    asyncio.run(engine.discover(authorize_writes=False))
    return engine


def inspected(device=None, **options):
    engine = make_engine(device, **options)
    asyncio.run(engine.inspect())
    return engine


def with_properties(**changes):
    """A device whose property (object, pid) is replaced; keys are `p<object>_<pid>`, None removes the property."""
    device = FakeDevice()
    for key, value in changes.items():
        obj, pid = (int(part) for part in key[1:].split('_'))
        device.properties.pop((obj, pid), None)
        if value is not None:
            device.properties[obj, pid] = value
    return device


class OnNth:
    """A hook that runs `change(request, telegram)` at the n-th request that `selects` picks."""

    def __init__(self, selects, change, nth=1):
        self.selects, self.change, self.nth, self.seen = selects, change, nth, 0

    async def __call__(self, request, telegram):
        if self.selects(request):
            self.seen += 1
            if self.seen == self.nth:
                self.change(request, telegram)


def reads(pid, obj=None):
    return lambda r: type(r) is apci.PropertyValueRead and r.property_id == pid and obj in (None, r.object_index)


def describes(obj, pid):
    return lambda r: type(r) is apci.PropertyDescriptionRead and (r.object_index, r.property_id) == (obj, pid)


def descriptor(request):
    return type(request) is apci.DeviceDescriptorRead


def raising(error, selects):
    def fail(request, telegram):
        raise error
    return OnNth(selects, fail)


def set_data(data):
    def change(request, telegram):
        telegram.payload.data = data
    return change


@pytest.fixture
def archive(monkeypatch):
    """`inspect_archive` reads this candidate instead of a ZIP file. `engines` lists the workflows it creates."""
    state = SimpleNamespace(image=candidate_image(), contract=candidate_contract(), engines=[])
    monkeypatch.setattr(preflight, 'archive_input',
                        lambda raw: (copy.deepcopy(state.image), copy.deepcopy(state.contract)))
    original = preflight.DownloadPreflight

    class Recording(original):
        def __init__(self, *arguments):
            super().__init__(*arguments)
            state.engines.append(self)

    monkeypatch.setattr(preflight, 'DownloadPreflight', Recording)
    return state


def inspect(management=None, *, lock=None, **options):
    management = FakeManagement(FakeDevice()) if management is None else management
    return asyncio.run(inspect_archive(b'archive', management, bus_lock=asyncio.Lock() if lock is None else lock,
                                       **options))


def described(address=GATEWAY):
    async def read_description(timeout):
        read_description.timeouts.append(timeout)
        return {'status': 'present', 'individual_address': address}
    read_description.timeouts = []
    return read_description


def local_factory(connection=None, **options):
    def factory():
        return FakeContext(FakeLocalConnection() if connection is None else connection, **options)
    return factory


def local_path(**changes):
    options = {'local_management_factory': local_factory(),
               'gateway_endpoint': dict(ENDPOINT), 'connection_epoch': lambda: 'epoch-1',
               'tunnel_address': lambda: TUNNEL, 'description_reader': described()}
    return options | changes


class ContextManagement:
    """Opens a `FakeContext` per device address. An address in `slow` takes far too long to open."""

    def __init__(self, *devices, slow=()):
        self.devices, self.slow = {device.address: device for device in devices}, slow

    def connection(self, address):
        key = str(address)
        return FakeContext(self.devices[key], enter_delay=30 if key in self.slow else 0)


class Epoch:
    def __init__(self, value='epoch-1'):
        self.value = value

    def __call__(self):
        return self.value


class EpochChangingContext(FakeContext):
    """The local connection context; opening it changes the epoch of the gateway connection."""

    def __init__(self, epoch, **options):
        super().__init__(FakeLocalConnection(), **options)
        self.epoch = epoch

    async def __aenter__(self):
        self.epoch.value = 'epoch-2'
        return await super().__aenter__()


def change_epoch(epoch):
    def change(request, telegram):
        epoch.value = 'epoch-2'
    return change


class TestErrorStatus:
    @pytest.mark.parametrize('make,status', (
        (lambda: TimeoutError('x'), 'timeout'),
        (lambda: ManagementConnectionTimeout('x'), 'timeout'),
        (lambda: PropertyDescriptionProblem('x'), 'description_problem'),
        (lambda: LocalPropertyProblem('x'), 'property_problem'),
        (lambda: PropertyReadRefused('x'), 'read_refused'),
        (lambda: PropertyAccessError('x'), 'access_denied'),
        (lambda: PreflightMismatch('x'), 'mismatch'),
        (lambda: SimulationError('x'), 'mismatch'),
        (lambda: ConnectionError('x'), 'disconnected'),
        (lambda: ConnectionResetError('x'), 'disconnected'),
        (lambda: ManagementConnectionRefused('x'), 'disconnected'),
        (lambda: ManagementConnectionError('x'), 'management_error'),
        (lambda: CommunicationError('x'), 'communication_error'),
        (lambda: APDUError('x'), 'protocol_error'),
        (lambda: ValueError('x'), 'protocol_error'),
        (lambda: TypeError('x'), 'protocol_error'),
        (lambda: AttributeError('x'), 'protocol_error'),
        (lambda: KeyError('x'), 'error'),
        (lambda: RuntimeError('x'), 'error'),
        (lambda: OSError('x'), 'error'),
    ), ids=('timeout', 'management_timeout', 'description_problem', 'local_problem', 'read_refused',
            'access_denied', 'mismatch', 'simulation_error', 'connection_error', 'connection_reset', 'refused',
            'management_error', 'communication_error', 'apdu_error', 'value_error', 'type_error',
            'attribute_error', 'key_error', 'runtime_error', 'os_error'))
    def test_every_error_class_has_its_status(self, make, status):
        assert error_status(make()) == status

    def test_a_mismatch_is_a_protocol_error_class_but_keeps_its_own_status(self):
        assert issubclass(PreflightMismatch, APDUError)
        assert error_status(PreflightMismatch('x')) == 'mismatch'

    def test_a_simulation_error_is_a_value_error_but_keeps_its_own_status(self):
        assert issubclass(SimulationError, ValueError)
        assert error_status(SimulationError('x')) == 'mismatch'


def mcb_image():
    """A candidate whose plan writes a memory control block (PID 27) for object 3."""
    recipe = bytes([0, 0, 0, 100, 0, 0x15, 0, 0]) + b'\xaa\xbb'
    plan = [{'operation': 'LdCtrlRelSegment', 'index': 0, 'attributes': {'LsmIdx': '3', 'Size': '100'}},
            {'operation': 'LdCtrlWriteProp', 'index': 1, 'attributes': {'ObjIdx': '3'}, 'inline_data_hex': recipe.hex(),
             'property_request': {'object_index': 3, 'property_id': 27, 'start_index': 1, 'count': 1}},
            {'operation': 'LdCtrlLoadCompleted', 'index': 2, 'attributes': {'LsmIdx': '3'}}]
    return candidate_image(bound_load_plan={'operations': plan, 'blockers': [], 'bindings': []}), recipe


class TestPreflightStart:
    def test_the_report_starts_pending_read_only_and_incomplete(self):
        report = make_engine().report

        assert (report['format'], report['version'], report['status']) == ('knxplain-download-preflight', 1, 'pending')
        assert report['read_only'] is True
        assert report['complete'] is False
        assert report['identity_matches'] is False
        assert report['source_metadata_only'] is True
        assert (report['rights'], report['errors']) == ([], [])
        assert report['path_capacity'] == {'status': 'unresolved', 'local_interface': 'unqueried',
                                           'couplers': 'not_enumerated', 'target': None}
        assert report['session_access_level']['source'] == 'not_determined'
        assert report['session_access_level']['level'] is None
        assert set(report['session_access_level']) == {'source', 'level', 'note'}
        assert report['session_access_level']['note']
        assert len(report['limitations']) == 3 and all(report['limitations'])

    def test_the_report_keeps_the_workflow_fields_of_the_candidate(self):
        report = make_engine().report

        assert report['address'] == TARGET
        assert report['image_sha256'] == 'ab' * 32
        assert report['success'] is False
        assert report['mutation_attempted'] is False
        assert report['trace'] == []

    def test_the_session_level_is_unknown_and_a_second_program_is_only_observed(self):
        engine = make_engine()

        assert engine.session_level is None
        assert engine.observe_second_program is True

    def test_the_apdu_capacity_is_the_default_one(self):
        assert make_engine().capacity == APDUCapacity()

    def test_an_mcb_recipe_is_prepared_for_the_engine_but_not_in_the_candidate(self):
        image, recipe = mcb_image()
        before = copy.deepcopy(image)
        contract = candidate_contract(properties={(3, 27): {'pdt': 24, 'width': 8}})

        engine = make_engine(image=image, contract=contract)

        assert image == before
        assert engine.image['bound_load_plan']['operations'][1]['prepared_data_hex'] == recipe[:8].hex()

    def test_an_invalid_request_timeout_is_refused_by_the_workflow(self):
        with pytest.raises(SimulationError):
            make_engine(request_timeout=0)

    def test_running_the_load_plan_is_never_possible(self):
        with pytest.raises(PropertyAccessError):
            asyncio.run(make_engine().run())


class TestAuthorizeFree:
    def test_the_level_of_the_free_key_is_recorded_and_used(self):
        engine = make_engine(FakeDevice(authorize_level=3))

        asyncio.run(engine.authorize_free())

        assert engine.session_level == 3
        assert engine.report['session_access_level'] == {'source': 'a_authorize_free_key', 'level': 3,
                                                         'key': 'FFFFFFFF'}

    @pytest.mark.parametrize('level', (0, 1, 15))
    def test_every_level_of_zero_to_fifteen_is_valid(self, level):
        engine = make_engine(FakeDevice(authorize_level=level))

        asyncio.run(engine.authorize_free())

        assert engine.session_level == level
        assert engine.report['session_access_level']['level'] == level

    @pytest.mark.parametrize('level', (16, 255))
    def test_a_level_above_fifteen_is_refused_and_not_used(self, level):
        engine = make_engine(FakeDevice(authorize_level=level))

        with pytest.raises(APDUError):
            asyncio.run(engine.authorize_free())

        assert engine.session_level is None
        assert engine.report['session_access_level']['source'] == 'not_determined'

    def test_only_the_free_key_is_sent_and_only_once(self):
        device = FakeDevice()

        asyncio.run(make_engine(device).authorize_free())

        assert [(type(p).__name__, p.key) for p in device.sent] == [('AuthorizeRequest', 0xFFFFFFFF)]

    def test_a_missing_answer_leaves_the_level_unknown_and_records_it(self):
        engine = make_engine(FakeDevice(authorize_level=None))

        asyncio.run(engine.authorize_free())

        assert engine.session_level is None
        assert engine.report['session_access_level']['source'] == 'not_determined'
        assert engine.report['session_access_level']['level'] is None
        assert 'A_Authorize was not answered' in engine.report['session_access_level']['note']
        assert 'no A_Authorize response' in engine.report['session_access_level']['note']

    def test_another_error_is_not_swallowed(self):
        device = FakeDevice(hook=raising(ManagementConnectionRefused('gone'), lambda r: True))

        with pytest.raises(ConnectionError):
            asyncio.run(make_engine(device).authorize_free())


class TestCheckIdentity:
    def check(self, device=None, **options):
        engine = discovered(device, **options)
        asyncio.run(engine.check_identity())
        return engine

    def test_the_mask_and_the_program_of_the_candidate_match(self):
        self.check()

    def test_the_program_identity_is_manufacturer_number_and_version_in_order(self):
        snapshot = {'mask': f'0x{MASK:04X}', 'program': {'manufacturer': 0x0102, 'number': 0x0304, 'version': 5}}
        device = with_properties(p1_13=prop(21, bytes([1, 2, 3, 4, 5]), writable=True))

        self.check(device, image=candidate_image(source_snapshot=snapshot))

    @pytest.mark.parametrize('position', range(5))
    def test_any_other_byte_of_the_program_identity_is_a_mismatch(self, position):
        other = bytearray(PROGRAM_BYTES)
        other[position] ^= 1
        device = with_properties(p1_13=prop(21, bytes(other), writable=True))

        with refused(PreflightMismatch):
            self.check(device)

    def test_the_program_is_read_from_the_application_object_of_the_profile(self):
        device = with_properties(p2_13=prop(21, PROGRAM_BYTES), p1_13=prop(21, bytes(5), writable=True))

        with refused(PreflightMismatch):
            self.check(device)

    def test_another_mask_is_a_mismatch_before_the_program_is_read(self):
        engine = discovered(FakeDevice(mask=0x0705))
        before = len(engine.adapter.connection.connection.sent)

        with refused(PreflightMismatch):
            asyncio.run(engine.check_identity())

        sent = engine.adapter.connection.connection.sent
        assert [type(p) for p in sent[before:]] == [apci.DeviceDescriptorRead]

    def test_the_mask_of_the_candidate_is_compared_without_its_prefix(self):
        snapshot = {'mask': '0x0705', 'program': {'manufacturer': 0x64, 'number': 0x1841, 'version': 0x10}}

        self.check(FakeDevice(mask=0x0705), image=candidate_image(source_snapshot=snapshot))


class TestCheckRights:
    def refusal(self, device, *, level, pid):
        """The text with which the description of property `pid` of object 1 refuses a write at this level."""
        description = discovered(device).descriptions[1, pid]
        with pytest.raises(APDUError) as caught:
            description.authorize(1, 1, write=True, level=level)
        return str(caught.value)

    def rights(self, device=None, level=None, image=None):
        engine = discovered(device, image=image)
        engine.session_level = level
        engine.check_rights()
        return engine.report['rights']

    def test_each_written_property_gets_one_record_with_the_runtime_object(self):
        rights = self.rights()

        assert [(r['object_index'], r['property_id'], r['start_index'], r['count']) for r in rights] == [
            (1, 5, 1, 1), (2, 5, 1, 1), (1, 13, 1, 1)]

    def test_an_unknown_session_level_assumes_the_worst_case_for_rights(self):
        for record in self.rights(level=None):
            assert record['level'] == 15
            assert record['authorization'] == 'assumed_worst_case_level_15'
            assert record['status'] == 'permitted'

    @pytest.mark.parametrize('level', (0, 3, 15))
    def test_a_known_session_level_is_used_for_rights(self, level):
        for record in self.rights(level=level):
            assert record['level'] == level
            assert record['authorization'] == 'free_key_level_from_a_authorize'

    def test_a_level_of_zero_counts_as_known(self):
        assert self.rights(level=0)[0]['authorization'] == 'free_key_level_from_a_authorize'

    def test_a_property_that_needs_a_lower_level_than_the_session_has_is_denied(self):
        device = with_properties(p1_5=prop(2, b'\x01', writable=True, access=0xF3))

        denied, = [r for r in self.rights(device, level=4) if (r['object_index'], r['property_id']) == (1, 5)]

        assert denied['status'] == 'access_denied'
        assert denied['detail'] == self.refusal(device, level=4, pid=5)

    @pytest.mark.parametrize('level', (2, 3))
    def test_a_session_level_up_to_the_write_level_is_permitted(self, level):
        device = with_properties(p1_5=prop(2, b'\x01', writable=True, access=0xF3))

        record, = [r for r in self.rights(device, level=level) if (r['object_index'], r['property_id']) == (1, 5)]

        assert record['status'] == 'permitted'
        assert 'detail' not in record

    def test_the_read_level_does_not_decide_the_write_right(self):
        device = with_properties(p1_5=prop(2, b'\x01', writable=True, access=0x3F))

        record, = [r for r in self.rights(device, level=9) if (r['object_index'], r['property_id']) == (1, 5)]

        assert record['status'] == 'permitted'

    def test_a_property_that_is_not_writable_is_reported_as_such(self):
        device = with_properties(p1_5=prop(2, b'\x01', writable=False))

        record, = [r for r in self.rights(device, level=3) if (r['object_index'], r['property_id']) == (1, 5)]

        assert record['status'] == 'not_writable'
        assert record['detail'] == self.refusal(device, level=3, pid=5)

    def test_a_write_record_compares_the_bytes_of_the_candidate_with_the_described_width(self):
        record = self.rights()[2]

        assert (record['candidate_bytes'], record['described_bytes'], record['format_matches']) == (5, 5, True)

    def test_a_record_of_a_load_event_has_no_byte_comparison(self):
        record = self.rights()[0]

        assert 'candidate_bytes' not in record and 'format_matches' not in record

    def test_a_candidate_with_other_bytes_than_described_does_not_match(self):
        image = candidate_image()
        image['bound_load_plan']['operations'][2]['inline_data_hex'] = '00' * 4

        record = self.rights(image=image)[2]

        assert (record['candidate_bytes'], record['described_bytes'], record['format_matches']) == (4, 5, False)

    def test_the_prepared_bytes_win_over_the_inline_bytes(self):
        image = candidate_image()
        operation = image['bound_load_plan']['operations'][2]
        operation['prepared_data_hex'] = '00' * 5 + '11'

        assert self.rights(image=image)[2]['candidate_bytes'] == 6

    def test_prepared_bytes_alone_are_enough(self):
        image = candidate_image()
        operation = image['bound_load_plan']['operations'][2]
        operation['prepared_data_hex'] = operation.pop('inline_data_hex')

        assert self.rights(image=image)[2]['candidate_bytes'] == 5

    def test_a_write_of_several_elements_counts_the_width_per_element(self):
        device = with_properties(p1_13=prop(21, PROGRAM_BYTES * 2, writable=True, max_count=2))
        image = candidate_image()
        operation = image['bound_load_plan']['operations'][2]
        operation['inline_data_hex'] = (PROGRAM_BYTES * 2).hex()
        operation['property_request']['count'] = 2

        record = self.rights(device, image=image)[2]

        assert (record['count'], record['candidate_bytes'], record['described_bytes']) == (2, 10, 10)
        assert record['format_matches'] is True
        assert record['status'] == 'permitted'

    def test_a_write_beyond_the_described_capacity_is_reported_as_not_writable(self):
        engine = discovered()
        operation = engine.image['bound_load_plan']['operations'][2]
        operation['property_request']['count'] = 2
        operation['inline_data_hex'] = (PROGRAM_BYTES * 2).hex()

        engine.check_rights()

        record = engine.report['rights'][2]
        assert record['status'] == 'not_writable'
        assert record['described_bytes'] == 10

    def test_the_same_property_is_reported_only_once(self):
        image = candidate_image()
        plan = image['bound_load_plan']['operations']
        plan.append(dict(plan[0], index=3))
        plan.append(dict(plan[2], index=4))

        assert len(self.rights(image=image)) == 3

    def test_a_repeated_property_does_not_hide_the_properties_after_it(self):
        image = candidate_image()
        plan = image['bound_load_plan']['operations']
        image['bound_load_plan']['operations'] = [plan[0], dict(plan[0], index=7), plan[1], plan[2]]

        rights = self.rights(image=image)

        assert [(r['object_index'], r['property_id']) for r in rights] == [(1, 5), (2, 5), (1, 13)]

    def test_a_range_that_differs_in_its_start_is_reported_again(self):
        device = with_properties(p1_13=prop(21, PROGRAM_BYTES * 2, writable=True, max_count=2))
        image = candidate_image()
        plan = image['bound_load_plan']['operations']
        second = copy.deepcopy(plan[2])
        second['property_request']['start_index'] = 2
        plan.append(second)

        rights = self.rights(device, image=image)

        assert [r['start_index'] for r in rights if r['property_id'] == 13] == [1, 2]

    def test_operations_of_another_kind_are_skipped_without_ending_the_search(self):
        image = candidate_image()
        plan = image['bound_load_plan']['operations']
        other = {'operation': 'LdCtrlRelSegment', 'index': 9, 'attributes': {'LsmIdx': '4', 'Size': '10'}}
        image['bound_load_plan']['operations'] = [other, plan[0], other, plan[1], other, plan[2], other]

        assert len(self.rights(image=image)) == 3

    def test_a_write_to_another_operation_name_is_no_write_right(self):
        image = candidate_image()
        image['bound_load_plan']['operations'][2]['operation'] = 'LdCtrlWriteMem'

        assert len(self.rights(image=image)) == 2

    def test_a_plan_without_writes_has_no_rights(self):
        image = candidate_image()
        image['bound_load_plan']['operations'] = []

        assert self.rights(image=image) == []


class TestInspect:
    def test_a_matching_device_is_observed_with_blockers(self):
        engine = inspected()
        report = engine.report

        assert report['status'] == 'observed_with_blockers'
        assert report['complete'] is True
        assert report['identity_matches'] is True
        assert report['identity_observed_before'] is True
        assert report['path_capacity']['target'] == {'status': 'present', 'value': 15, 'detail': ''}
        assert report['session_access_level'] == {'source': 'a_authorize_free_key', 'level': 3, 'key': 'FFFFFFFF'}
        assert len(report['rights']) == 3

    def test_the_device_only_gets_read_requests(self):
        device = FakeDevice()

        inspected(device)

        assert {type(p) for p in device.sent} == {apci.DeviceDescriptorRead, apci.AuthorizeRequest,
                                                  apci.PropertyDescriptionRead, apci.PropertyValueRead}
        assert [p.key for p in device.sent if type(p) is apci.AuthorizeRequest] == [0xFFFFFFFF]

    def test_the_device_is_observed_twice_but_authorized_once(self):
        device = FakeDevice()

        inspected(device)

        assert sum(type(p) is apci.AuthorizeRequest for p in device.sent) == 1
        assert sum(type(p) is apci.DeviceDescriptorRead for p in device.sent) == 3

    def test_the_second_program_is_observed_even_when_it_is_not_loaded(self):
        device = with_properties(p2_5=prop(2, b'\x00', writable=True))

        engine = inspected(device)

        assert engine.report['complete'] is True
        assert {'object_index': 2, 'object_type': 4, 'state_hex': '00', 'required_loaded': False} in (
            engine.report['state_observations'])

    def test_the_first_program_must_be_loaded(self):
        device = with_properties(p1_5=prop(2, b'\x00', writable=True))

        with pytest.raises(SimulationError):
            inspected(device)

    def test_another_mask_stops_the_preflight_before_anything_else_is_asked(self):
        device = FakeDevice(mask=0x0705)

        with refused(PreflightMismatch):
            inspected(device)

        assert [type(p) for p in device.sent] == [apci.DeviceDescriptorRead]

    @pytest.mark.parametrize('nth', (1, 2, 3))
    def test_a_mask_that_differs_at_any_of_the_three_reads_is_a_mismatch(self, nth):
        device = FakeDevice(hook=OnNth(descriptor, lambda r, t: setattr(t.payload, 'value', 0x0705), nth))

        with refused(PreflightMismatch):
            inspected(device)

    @pytest.mark.parametrize('nth', (1, 2))
    def test_a_program_that_differs_at_either_read_is_a_mismatch(self, nth):
        device = FakeDevice(hook=OnNth(reads(13), set_data(bytes(5)), nth))

        with refused(PreflightMismatch):
            inspected(device)

    @pytest.mark.parametrize('make', (
        lambda: prop(4, b'\x00', writable=True), lambda: prop(2, b'\x00', writable=True),
        lambda: prop(51, b'\x00', writable=True, max_count=2), lambda: prop(17, b'\x00', writable=True, max_count=0)),
        ids=('wrong_type', 'other_type', 'two_elements', 'none'))
    def test_a_device_control_that_is_not_a_single_bit_set_is_refused(self, make):
        device = with_properties(p0_14=make())

        with pytest.raises(APDUError):
            inspected(device)

    @pytest.mark.parametrize('pdt', (17, 51))
    def test_both_datatypes_of_the_device_control_are_accepted(self, pdt):
        inspected(with_properties(p0_14=prop(pdt, b'\x00', writable=True)))

    @pytest.mark.parametrize('value', (b'\x04', b'\x05', b'\xff', b'\x84'))
    def test_an_active_verify_mode_is_a_mismatch(self, value):
        with refused(PreflightMismatch):
            inspected(with_properties(p0_14=prop(51, value, writable=True)))

    @pytest.mark.parametrize('value', (b'\x00', b'\x01', b'\x03', b'\xfb', b'\x08'))
    def test_other_device_control_bits_do_not_matter(self, value):
        assert inspected(with_properties(p0_14=prop(51, value, writable=True))).report['complete'] is True

    @pytest.mark.parametrize('key', ((0, 71), (0, 14), (1, 5), (1, 13), (2, 5)))
    def test_a_property_description_that_changes_during_the_preflight_is_a_mismatch(self, key):
        def change(request, telegram):
            telegram.payload.property_index = 9
        device = FakeDevice(hook=OnNth(describes(*key), change, nth=2))

        with refused(PreflightMismatch):
            inspected(device)

    def test_a_write_flag_that_changes_during_the_preflight_is_a_mismatch(self):
        def change(request, telegram):
            telegram.payload.type_ &= 0x7F
        device = FakeDevice(hook=OnNth(describes(1, 13), change, nth=2))

        with refused(PreflightMismatch):
            inspected(device)

    def test_a_device_control_value_that_changes_during_the_preflight_is_a_mismatch(self):
        device = FakeDevice(hook=OnNth(reads(14, 0), set_data(b'\x01'), nth=2))

        with refused(PreflightMismatch):
            inspected(device)

    def test_the_second_round_ends_the_preflight_only_when_everything_is_equal(self):
        engine = inspected()

        assert engine.report['status'] == 'observed_with_blockers'
        assert engine.report['complete'] is True
        assert engine.report['identity_matches'] is True

    # Factories: an OnNth hook counts its requests, and mutmut runs each test more than once in one process.
    @pytest.mark.parametrize('name,hook,status', (
        ('description', lambda: raising(ManagementConnectionError('boom'), describes(0, 56)), 'management_error'),
        ('value', lambda: raising(ManagementConnectionError('boom'), reads(56)), 'management_error'),
    ), ids=lambda value: value if isinstance(value, str) else '')
    def test_a_management_error_of_the_probe_is_reported_and_ends_the_observation(self, name, hook, status):
        engine = make_engine(FakeDevice(hook=hook()))

        asyncio.run(engine.inspect())

        report = engine.report
        assert report['status'] == status
        assert report['path_capacity']['target'] == {'status': 'management_error', 'detail': 'boom'}
        assert report['complete'] is False
        assert report['identity_matches'] is False

    @pytest.mark.parametrize('name,make,status', (
        ('no_description', lambda: with_properties(p0_56=None), 'description_problem'),
        ('access_denied', lambda: with_properties(p0_56=prop(4, b'\x00\x0f', access=0x00)), 'access_denied'),
        ('too_small', lambda: with_properties(p0_56=prop(4, b'\x00\x0e')), 'unsupported_value'),
        ('escape', lambda: with_properties(p0_56=prop(4, b'\x00\xff')), 'unsupported_value'),
        ('wrong_width', lambda: with_properties(p0_56=prop(4, b'\x0f')), 'protocol_error'),
        ('wrong_type', lambda: with_properties(p0_56=prop(2, b'\x0f')), 'protocol_error'),
        ('timeout', lambda: FakeDevice(hook=raising(ManagementConnectionTimeout('slow'), reads(56))), 'timeout'),
        ('refused', lambda: FakeDevice(hook=raising(ManagementConnectionRefused('gone'), reads(56))),
         'disconnected'),
    ), ids=lambda value: value if isinstance(value, str) else '')
    def test_a_probe_that_finds_no_capacity_names_its_status_and_gives_no_budget(self, name, make, status):
        engine = make_engine(make())

        asyncio.run(engine.inspect())

        report = engine.report
        assert report['status'] == status
        assert report['path_capacity']['target']['status'] == status
        assert report['complete'] is False
        assert report['identity_matches'] is False

    def test_the_probe_checks_the_session_level_and_an_unknown_level_does_not_deny(self):
        device = with_properties(p0_56=prop(4, b'\x00\x0f', access=0x00))
        device.authorize_level = None

        engine = inspected(device)

        assert engine.report['path_capacity']['target']['status'] == 'present'

    def test_a_capacity_at_the_lower_limit_is_present(self):
        engine = inspected(with_properties(p0_56=prop(4, b'\x00\x0f')))

        assert engine.report['path_capacity']['target']['value'] == 15

    def test_a_capacity_at_the_upper_limit_is_present(self):
        engine = inspected(with_properties(p0_56=prop(4, b'\x00\xfe')))

        assert engine.report['path_capacity']['target']['value'] == 254

    def test_a_probe_result_is_kept_with_the_workflow_probes(self):
        engine = inspected()

        assert [p['status'] for p in engine.report['target_capacity_probes']] == [CapacityProbeStatus.PRESENT]


class TestBoundedContext:
    def run(self, context, timeout=1, body=None):
        async def scenario():
            async with bounded_context(context, timeout) as value:
                if body:
                    body(value)
                return value
        return asyncio.run(scenario())

    def test_the_connection_of_the_context_is_given_to_the_body_and_closed_cleanly(self):
        context = FakeContext('connection')

        assert self.run(context) == 'connection'

        assert context.entered and context.exited
        assert context.exit_arguments == (None, None, None)

    def test_an_error_in_the_body_reaches_the_exit_and_is_raised_again(self):
        context = FakeContext('connection')

        def body(value):
            raise ValueError('inside')

        with pytest.raises(ValueError):
            self.run(context, body=body)

        assert context.exited
        assert context.exit_arguments[0] is ValueError
        assert str(context.exit_arguments[1]) == 'inside'

    def test_opening_is_bounded_by_the_timeout(self):
        context = FakeContext('connection', enter_delay=30)

        with pytest.raises(TimeoutError):
            self.run(context, timeout=0.01)

        assert not context.entered

    def test_closing_is_bounded_by_the_timeout(self):
        context = FakeContext('connection', exit_delay=30)

        with pytest.raises(TimeoutError):
            self.run(context, timeout=0.01)

        assert context.entered
        assert not context.exited

    def test_a_context_that_is_fast_enough_is_not_cut(self):
        context = FakeContext('connection', enter_delay=0.01, exit_delay=0.01)

        assert self.run(context, timeout=2) == 'connection'
        assert context.exited


class TestRequireRestoreCandidate:
    def test_an_unchanged_restore_candidate_with_a_contract_is_accepted(self):
        assert require_restore_candidate(candidate_image(), candidate_contract()) is None

    def require_refusal(self, image, contract):
        with refused() as caught:
            require_restore_candidate(image, contract)
        return caught.value.args[0].source

    def test_a_candidate_without_a_contract_is_refused(self):
        assert 'contract' in self.require_refusal(candidate_image(), None)

    @pytest.mark.parametrize('version', (IMAGE_VERSION - 1, IMAGE_VERSION + 1, 0, None))
    def test_another_image_version_is_refused(self, version):
        assert 'contract' in self.require_refusal(candidate_image(version=version), candidate_contract())

    @pytest.mark.parametrize('field', ('parameters', 'changes'))
    @pytest.mark.parametrize('value', ((('a', 1),), (1,)), ids=('dict', 'list'))
    def test_a_candidate_with_changes_is_refused_with_its_own_text(self, field, value):
        source = self.require_refusal(candidate_image(**{field: thaw(value)}), candidate_contract())

        assert 'unchanged' in source

    def test_a_missing_contract_is_named_before_the_changes(self):
        source = self.require_refusal(candidate_image(parameters={'a': 1}), None)

        assert 'contract' in source


class TestObserveGatewayAddresses:
    def observe(self, tunnel_address=None, description_reader=None, timeout=4):
        local = {}
        asyncio.run(observe_gateway_addresses(local, tunnel_address, description_reader, timeout))
        return local

    def test_a_tunnel_address_that_is_not_asked_for_is_missing_without_a_problem(self):
        local = self.observe()

        assert local['tunnel_address'] is None
        assert 'tunnel_address_problem' not in local

    def test_the_tunnel_address_of_the_session_is_recorded(self):
        assert self.observe(tunnel_address=lambda: TUNNEL)['tunnel_address'] == TUNNEL

    def test_a_failing_tunnel_address_is_recorded_as_a_missing_value_with_its_problem(self):
        def tunnel():
            raise RuntimeError('no session')

        local = self.observe(tunnel_address=tunnel)

        assert local['tunnel_address'] is None
        assert local['tunnel_address_problem'] == 'no session'
        assert local['knxnetip_description'] == {'status': 'not_requested'}

    def test_a_failing_tunnel_address_does_not_stop_the_description(self):
        def tunnel():
            raise RuntimeError('no session')
        reader = described()

        local = self.observe(tunnel_address=tunnel, description_reader=reader)

        assert local['knxnetip_description']['individual_address'] == GATEWAY

    def test_without_a_description_reader_the_description_is_not_requested(self):
        local = self.observe(tunnel_address=lambda: TUNNEL)

        assert local == {'tunnel_address': TUNNEL, 'knxnetip_description': {'status': 'not_requested'}}

    def test_the_description_of_the_gateway_is_read_with_the_timeout_and_recorded(self):
        reader = described()

        local = self.observe(description_reader=reader, timeout=4)

        assert local['knxnetip_description'] == {'status': 'present', 'individual_address': GATEWAY}
        assert reader.timeouts == [4]

    @pytest.mark.parametrize('make,status', (
        (lambda: TimeoutError('slow'), 'timeout'), (lambda: ConnectionError('gone'), 'disconnected'),
        (lambda: ValueError('bad'), 'protocol_error'), (lambda: RuntimeError('odd'), 'error')))
    def test_a_failing_description_is_recorded_with_its_status(self, make, status):
        error = make()

        async def failing(timeout):
            raise error

        local = self.observe(description_reader=failing)

        assert local['knxnetip_description'] == {'status': status, 'detail': str(error)}


class TestInspectionInput:
    """Every argument is checked before a lock is taken or a connection is opened."""

    def refuse(self, archive, error=ValueError, **options):
        management = FakeManagement(FakeDevice())
        lock = asyncio.Lock()
        runner = refused(error) if error is ValueError else pytest.raises(error)
        with runner:
            asyncio.run(inspect_archive(b'archive', management, bus_lock=options.pop('lock', lock), **options))
        assert management.attempted == []
        assert not lock.locked()

    @pytest.mark.parametrize('option', ('tunnel_address', 'description_reader'))
    @pytest.mark.parametrize('value', ('text', 5, (), (1,), True), ids=safe_id)
    def test_a_reader_that_is_not_callable_is_refused(self, archive, option, value):
        self.refuse(archive, **{option: thaw(value)})

    @pytest.mark.parametrize('option', ('timeout', 'request_timeout'))
    @pytest.mark.parametrize('value', (0, -1, -0.5, math.nan, math.inf, -math.inf, True, False, None, '3', 1j, (1,)),
                             ids=safe_id)
    def test_a_timeout_that_is_no_positive_finite_number_is_refused(self, archive, option, value):
        self.refuse(archive, **{option: value})

    @pytest.mark.parametrize('option', ('timeout', 'request_timeout'))
    @pytest.mark.parametrize('value', (1, 0.5, 120, 3.0))
    def test_a_positive_finite_number_is_a_valid_timeout(self, archive, option, value):
        assert inspect(**{option: value})['complete'] is True

    @pytest.mark.parametrize('lock', (None, 'lock', 5, object()), ids=('none', 'text', 'int', 'object'))
    def test_a_bus_lock_that_is_no_asyncio_lock_is_a_type_error(self, archive, lock):
        self.refuse(archive, error=TypeError, lock=lock)

    def test_a_semaphore_is_no_bus_lock(self, archive):
        self.refuse(archive, error=TypeError, lock=asyncio.Semaphore())

    def test_an_archive_that_is_no_zip_file_is_refused_with_a_translated_text(self, monkeypatch, archive):
        def broken(raw):
            raise zipfile.BadZipFile('bad')
        monkeypatch.setattr(preflight, 'archive_input', broken)

        with refused() as caught:
            inspect()

        assert isinstance(caught.value.__cause__, zipfile.BadZipFile)

    def test_bytes_that_are_no_archive_are_refused_with_a_translated_text(self):
        with refused():
            inspect()

    def test_a_candidate_without_contract_is_refused(self, archive):
        archive.contract = None

        self.refuse(archive)

    def test_a_candidate_with_changed_parameters_is_refused(self, archive):
        archive.image['parameters'] = {'1': 2}

        self.refuse(archive)

    def test_another_target_than_the_address_of_the_candidate_is_refused(self, archive):
        self.refuse(archive, address='1.1.8')

    @pytest.mark.parametrize('address', (None, TARGET))
    def test_the_address_of_the_candidate_or_no_address_is_accepted(self, archive, address):
        assert inspect(address=address)['complete'] is True

    @pytest.mark.parametrize('changes', (
        (('local_management_factory', 'x'),), (('connection_epoch', 'x'),), (('connection_epoch', None),),
        (('gateway_endpoint', None),), (('gateway_endpoint', 'x'),), (('gateway_endpoint', ()),),
        (('gateway_endpoint', (('host', ''), ('port', 3671))),),
        (('gateway_endpoint', (('host', None), ('port', 3671))),),
        (('gateway_endpoint', (('port', 3671),)),), (('gateway_endpoint', (('host', 'h'),)),),
        (('gateway_endpoint', (('host', 'h'), ('port', '3671'))),),
        (('gateway_endpoint', (('host', 'h'), ('port', 3671.0))),),
        (('gateway_endpoint', (('host', 'h'), ('port', True))),),
        (('gateway_endpoint', (('host', 'h'), ('port', 0))),),
        (('gateway_endpoint', (('host', 'h'), ('port', -1))),),
        (('gateway_endpoint', (('host', 'h'), ('port', 65536))),)), ids=safe_id)
    def test_a_local_capacity_without_a_valid_endpoint_and_epoch_is_refused(self, archive, changes):
        self.refuse(archive, **local_path(**thaw(changes)))

    @pytest.mark.parametrize('port', (1, 80, 3671, 65535))
    def test_a_port_in_range_is_valid(self, archive, port):
        report = inspect(**local_path(gateway_endpoint={'host': 'h', 'port': port}))

        assert report['complete'] is True

    def test_the_endpoint_and_epoch_are_not_checked_without_a_local_management(self, archive):
        report = inspect(gateway_endpoint='junk', connection_epoch='junk')

        assert report['complete'] is True
        assert report['path_capacity']['local_interface'] == 'unqueried'


class TestInspectArchive:
    def test_a_matching_device_gives_a_complete_report_and_releases_everything(self, archive):
        management, lock = FakeManagement(FakeDevice()), asyncio.Lock()

        report = inspect(management, lock=lock)

        assert report['status'] == 'observed_with_blockers'
        assert (report['complete'], report['identity_matches']) == (True, True)
        assert report['errors'] == []
        assert management.opened == management.closed == [TARGET]
        assert not lock.locked()

    def test_the_report_counts_its_read_requests(self, archive):
        report = inspect()

        assert report['request_count'] == len(report['trace']) > 0
        assert report['total_read_requests'] == report['request_count']
        assert report['path_capacity']['local_request_count'] == 0
        assert report['path_capacity']['router_request_count'] == 0

    def test_the_read_audit_lists_only_reads(self, archive):
        report = inspect()

        assert {row['type'] for row in report['read_audit']} == {
            'DeviceDescriptorRead', 'AuthorizeRequest', 'PropertyDescriptionRead', 'PropertyValueRead'}

    def test_the_path_is_stamped_with_the_time_of_the_observation(self, archive):
        before = datetime.now(timezone.utc)

        finished = datetime.fromisoformat(inspect()['path_capacity']['finished'])

        assert finished.tzinfo is not None
        assert before - timedelta(seconds=1) <= finished <= datetime.now(timezone.utc) + timedelta(seconds=1)

    def test_without_a_local_path_the_route_stays_unresolved(self, archive):
        path = inspect()['path_capacity']

        assert path['status'] == 'unresolved'
        assert path['route_verified'] is False
        assert path['usable_download_budget'] is None
        assert path['observed_minimum'] == 15
        assert path['target_address'] == TARGET
        assert path['local_interface'] == 'unqueried'
        assert 'session_consistent' not in path

    def test_the_observation_runs_under_the_bus_lock(self, archive):
        lock, held = asyncio.Lock(), []

        async def hook(request, telegram):
            held.append(lock.locked())

        inspect(FakeManagement(FakeDevice(hook=hook)), lock=lock)

        assert held and all(held)

    def test_a_busy_bus_lock_makes_the_preflight_time_out_without_a_connection(self, archive):
        management = FakeManagement(FakeDevice())

        async def scenario():
            lock = asyncio.Lock()
            await lock.acquire()
            return await inspect_archive(b'archive', management, bus_lock=lock, timeout=0.05)

        report = asyncio.run(scenario())

        assert report['status'] == 'timeout'
        assert report['complete'] is False
        assert report['errors'][0]['type'] == 'TimeoutError'
        assert management.attempted == []

    def test_a_cancelled_preflight_is_marked_cancelled_and_cleans_up(self, archive):
        management, lock, started = FakeManagement(FakeDevice(hook=None)), asyncio.Lock(), asyncio.Event()

        async def hang(request, telegram):
            started.set()
            await asyncio.sleep(30)
        management.devices[TARGET].hook = hang

        async def scenario():
            task = asyncio.ensure_future(inspect_archive(b'archive', management, bus_lock=lock))
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())

        report = archive.engines[0].report
        assert report['status'] == 'cancelled'
        assert report['complete'] is False
        assert management.closed == [TARGET]
        assert not lock.locked()

    @pytest.mark.parametrize('name,device,status,kind', (
        ('mismatch', lambda: FakeDevice(mask=0x0705), 'mismatch', 'PreflightMismatch'),
        ('timeout', lambda: FakeDevice(hook=raising(ManagementConnectionTimeout('slow'), descriptor)), 'timeout',
         'TimeoutError'),
        ('refused', lambda: FakeDevice(hook=raising(ManagementConnectionRefused('gone'), descriptor)),
         'disconnected', 'ConnectionError'),
        ('other', lambda: FakeDevice(hook=raising(RuntimeError('odd'), descriptor)), 'error', 'RuntimeError'),
        ('state', lambda: with_properties(p1_5=prop(2, b'\x00', writable=True)), 'mismatch', 'SimulationError'),
    ), ids=lambda value: value if isinstance(value, str) else '')
    def test_an_error_is_recorded_with_its_status_and_the_evidence_so_far(self, archive, name, device, status, kind):
        report = inspect(FakeManagement(device()))

        assert report['status'] == status
        assert report['complete'] is False
        assert report['errors'][0]['status'] == status
        assert report['errors'][0]['type'] == kind
        assert report['errors'][0]['message']
        assert report['read_audit']
        assert report['request_count'] == len(report['trace'])

    def test_the_error_keeps_the_partial_evidence_of_the_device(self, archive):
        report = inspect(FakeManagement(with_properties(p0_14=prop(51, b'\x04', writable=True))))

        assert report['status'] == 'mismatch'
        assert report['property_descriptions']
        assert report['identity_observed_before'] is True
        assert report['identity_matches'] is False
        assert len(report['errors']) == 1

    def test_a_target_that_cannot_be_reached_is_a_disconnection(self, archive):
        report = inspect(FakeManagement())

        assert report['status'] == 'disconnected'
        assert TARGET in report['errors'][0]['message']
        assert 'read_audit' not in report
        assert report['request_count'] == 0

    def test_opening_the_connection_is_bounded_by_the_request_timeout(self, archive):
        class Slow:
            def connection(self, address):
                return FakeContext(FakeDevice(), enter_delay=30)

        report = inspect(Slow(), request_timeout=0.01)

        assert report['status'] == 'timeout'
        assert report['complete'] is False

    def test_closing_the_connection_is_bounded_by_the_request_timeout(self, archive):
        class Slow:
            def connection(self, address):
                return FakeContext(FakeDevice(), exit_delay=30)

        report = inspect(Slow(), request_timeout=0.01)

        assert report['status'] == 'timeout'
        assert report['complete'] is False


class TestLocalPath:
    def test_a_target_on_the_line_of_the_gateway_is_a_verified_direct_line(self, archive):
        management, factory_calls = FakeManagement(FakeDevice()), []

        def factory():
            factory_calls.append(1)
            return FakeContext(FakeLocalConnection())

        report = inspect(management, **local_path(local_management_factory=factory))

        path = report['path_capacity']
        assert (report['status'], report['complete']) == ('observed_with_blockers', True)
        assert path['status'] == 'direct_line'
        assert path['route_verified'] is True
        assert path['usable_download_budget'] == path['observed_minimum'] == 15
        assert path['session_consistent'] is True
        assert path['couplers'] == 'address_candidates_only'
        assert path['candidates'] == [] and path['candidate_observations'] == []
        assert len(factory_calls) == 1
        assert management.opened == [TARGET]

    def test_the_local_interface_is_recorded_with_its_session_data(self, archive):
        report = inspect(**local_path(connection_epoch=lambda: 5))

        local = report['path_capacity']['local_interface']
        assert local['status'] == 'present'
        assert local['address'] == local['router_address'] == GATEWAY
        assert local['endpoint'] == ENDPOINT
        assert local['connection_epoch'] == '5'
        assert local['session_valid'] is True
        assert local['tunnel_address'] == TUNNEL
        assert local['knxnetip_description'] == {'status': 'present', 'individual_address': GATEWAY}
        assert local['device_capacity']['value'] == 100

    def test_the_local_interface_record_has_exactly_the_documented_fields(self, archive):
        local = inspect(**local_path())['path_capacity']['local_interface']

        assert set(local) == {'status', 'endpoint', 'connection_epoch', 'audit', 'address', 'router_address',
                              'identity_source', 'device_capacity', 'bus_access', 'own_management',
                              'tunnel_address', 'knxnetip_description', 'session_valid'}

    def test_the_gateway_description_is_read_with_the_request_timeout(self, archive):
        reader = described()

        inspect(**local_path(description_reader=reader), request_timeout=2.5)

        assert reader.timeouts == [2.5]

    def test_a_silent_local_interface_times_out_with_the_request_timeout(self, archive):
        class Silent:
            async def request(self, request, matches=None):
                await asyncio.sleep(30)

        report = inspect(**local_path(local_management_factory=local_factory(Silent())), request_timeout=0.05)

        local = report['path_capacity']['local_interface']
        assert local['status'] == 'timeout'
        assert local['audit'][0]['error'].startswith('TimeoutError')
        assert report['status'] == 'path_observation_incomplete'

    def test_the_endpoint_is_copied(self, archive):
        endpoint = dict(ENDPOINT)

        local = inspect(**local_path(gateway_endpoint=endpoint))['path_capacity']['local_interface']

        assert local['endpoint'] == endpoint
        assert local['endpoint'] is not endpoint

    def test_the_requests_of_the_local_interface_are_counted_in_the_total(self, archive):
        report = inspect(**local_path())

        path = report['path_capacity']
        assert path['local_request_count'] == 5
        assert path['router_request_count'] == 0
        assert report['total_read_requests'] == report['request_count'] + 5

    def test_the_local_interface_is_read_before_the_target(self, archive):
        order = []

        class Management(FakeManagement):
            def connection(self, address):
                order.append('target')
                return super().connection(address)

        def factory():
            order.append('local')
            return FakeContext(FakeLocalConnection())

        inspect(Management(FakeDevice()), **local_path(local_management_factory=factory))

        assert order == ['local', 'target']

    def test_a_failing_description_or_tunnel_keeps_the_line_open_but_not_the_report(self, archive):
        def tunnel():
            raise RuntimeError('no session')

        report = inspect(**local_path(tunnel_address=tunnel))

        path = report['path_capacity']
        assert report['complete'] is True
        assert path['local_interface']['tunnel_address'] is None
        assert path['status'] == 'unresolved'
        assert path['route_verified'] is False

    def test_a_description_with_another_router_address_is_a_conflict_and_no_direct_line(self, archive):
        path = inspect(**local_path(description_reader=described('1.1.9')))['path_capacity']

        assert path['address_conflict'] is True
        assert path['route_verified'] is False

    def test_a_missing_description_reader_keeps_the_line_closed(self, archive):
        path = inspect(**local_path(description_reader=None))['path_capacity']

        assert path['local_interface']['knxnetip_description'] == {'status': 'not_requested'}
        assert path['route_verified'] is False

    @pytest.mark.parametrize('name,replies,status', (
        ('unsupported', lambda: local_replies(((0, 56), (14).to_bytes(2, 'big'))), 'unsupported_value'),
        ('problem', lambda: local_replies(((0, 56), ('problem', 3))), 'property_problem'),
        ('wrong_width', lambda: local_replies(((0, 56), b'\x00')), 'protocol_error'),
        ('unknown_address', lambda: local_replies(((0, 57), b'\x00'), ((0, 58), b'\x00')), 'protocol_error'),
    ), ids=lambda value: value if isinstance(value, str) else '')
    def test_a_local_interface_without_capacity_ends_the_observation_incomplete(self, archive, name, replies, status):
        management = FakeManagement(FakeDevice())
        factory = local_factory(FakeLocalConnection(replies()))

        report = inspect(management, **local_path(local_management_factory=factory))

        local = report['path_capacity']['local_interface']
        assert local['status'] == status
        assert report['status'] == 'path_observation_incomplete'
        assert report['complete'] is False
        assert report['path_capacity']['route_verified'] is False
        assert report['path_capacity']['session_consistent'] is True
        assert report['identity_matches'] is True

    def test_a_local_read_error_is_recorded_without_failing_the_target_preflight(self, archive):
        def reply(frame, request):
            raise ManagementConnectionError('local gone')
        factory = local_factory(FakeLocalConnection(reply=reply))

        report = inspect(**local_path(local_management_factory=factory))

        local = report['path_capacity']['local_interface']
        assert local['status'] == 'management_error'
        assert local['detail'] == 'local gone'
        assert report['path_capacity']['local_request_count'] == 1
        assert report['errors'] == []
        assert report['status'] == 'path_observation_incomplete'
        assert report['path_capacity']['couplers'] == 'not_enumerated'

    def test_an_unreachable_local_interface_is_bounded_by_the_request_timeout(self, archive):
        factory = local_factory(enter_delay=30)

        report = inspect(**local_path(local_management_factory=factory), request_timeout=0.05)

        assert report['path_capacity']['local_interface']['status'] == 'timeout'
        assert report['status'] == 'path_observation_incomplete'

    def test_a_failing_target_keeps_the_local_evidence_but_proves_no_route(self, archive):
        report = inspect(FakeManagement(FakeDevice(mask=0x0705)), **local_path())

        path = report['path_capacity']
        assert report['status'] == 'mismatch'
        assert path['local_interface']['status'] == 'present'
        assert path['route_verified'] is False
        assert path['status'] == 'unresolved'
        assert 'session_consistent' not in path

    def test_an_incomplete_target_preflight_does_not_override_its_own_status(self, archive):
        factory = local_factory(FakeLocalConnection(local_replies(((0, 56), ('problem', 3)))))

        report = inspect(FakeManagement(with_properties(p0_56=None)), **local_path(local_management_factory=factory))

        assert report['status'] == 'description_problem'
        assert report['complete'] is False
        assert report['path_capacity']['couplers'] == 'not_enumerated'

    def test_the_local_address_is_named_only_by_a_complete_matching_preflight(self, archive):
        report = inspect(**local_path())

        assert report['path_capacity']['route_verified'] is True
        assert report['path_capacity']['status'] == 'direct_line'


class TestEpoch:
    def test_an_epoch_that_stays_the_same_keeps_the_session_valid(self, archive):
        report = inspect(**local_path())

        assert report['path_capacity']['session_consistent'] is True
        assert report['path_capacity']['local_interface']['session_valid'] is True
        assert report['identity_matches'] is True

    def test_an_unknown_epoch_at_the_start_is_a_mismatch_before_anything_is_read(self, archive):
        management = FakeManagement(FakeDevice())

        report = inspect(management, **local_path(connection_epoch=lambda: None))

        assert report['status'] == 'mismatch'
        assert report['identity_matches'] is False
        assert report['path_capacity']['session_consistent'] is False
        assert report['path_capacity']['local_interface'] == 'unqueried'
        assert management.attempted == []

    def test_an_epoch_that_changes_while_the_local_interface_is_read_is_a_mismatch(self, archive):
        epoch = Epoch()

        def factory():
            return EpochChangingContext(epoch)

        report = inspect(**local_path(connection_epoch=epoch, local_management_factory=factory))

        assert report['status'] == 'mismatch'
        assert report['complete'] is False
        assert report['identity_matches'] is False
        assert report['path_capacity']['session_consistent'] is False
        assert report['path_capacity']['local_interface']['session_valid'] is False
        assert report['path_capacity']['route_verified'] is False
        assert report['path_capacity']['usable_download_budget'] is None

    def test_an_epoch_that_changes_during_the_target_preflight_invalidates_the_whole_session(self, archive):
        epoch = Epoch()
        device = FakeDevice(hook=OnNth(descriptor, change_epoch(epoch), nth=1))

        report = inspect(FakeManagement(device), **local_path(connection_epoch=epoch))

        assert report['status'] == 'mismatch'
        assert report['complete'] is False
        assert report['identity_matches'] is False
        assert report['path_capacity']['session_consistent'] is False
        assert report['path_capacity']['local_interface']['session_valid'] is False

    def test_an_epoch_that_changes_after_the_last_read_is_a_mismatch(self, archive):
        epoch = Epoch()
        device = FakeDevice(hook=OnNth(descriptor, change_epoch(epoch), nth=3))

        report = inspect(FakeManagement(device), **local_path(connection_epoch=epoch))

        assert report['status'] == 'mismatch'
        assert report['identity_matches'] is False

    def test_an_epoch_that_changes_while_a_coupler_is_read_is_a_mismatch(self, archive):
        epoch = Epoch()
        archive.image['address'] = '1.2.7'
        router = router_device('1.1.0', mask=0x0910)
        router.hook = OnNth(descriptor, change_epoch(epoch))
        management = FakeManagement(FakeDevice('1.2.7'), router, router_device('1.2.0'))

        report = inspect(management, **local_path(connection_epoch=epoch))

        assert report['status'] == 'mismatch'
        assert report['path_capacity']['session_consistent'] is False
        assert report['path_capacity']['route_verified'] is False

    def test_the_epoch_is_ignored_without_a_local_management(self, archive):
        epoch = Epoch()
        device = FakeDevice(hook=OnNth(descriptor, change_epoch(epoch)))

        report = inspect(FakeManagement(device), connection_epoch=epoch)

        assert report['status'] == 'observed_with_blockers'
        assert report['identity_matches'] is True


class TestCouplers:
    def setup_target(self, archive, address='1.2.7'):
        archive.image['address'] = address

    def management(self, *routers, target='1.2.7'):
        return FakeManagement(FakeDevice(target), *routers)

    def test_a_target_behind_a_coupler_reads_every_candidate_and_stays_unresolved(self, archive):
        self.setup_target(archive)
        management = self.management(router_device('1.1.0', mask=0x0910), router_device('1.2.0', forwarding=40))

        report = inspect(management, **local_path())

        path = report['path_capacity']
        assert path['candidates'] == ['1.1.0', '1.2.0']
        assert [(o['address'], o['status'], o['value']) for o in path['candidate_observations']] == [
            ('1.1.0', 'standard_only', 15), ('1.2.0', 'present', 40)]
        assert all(o['route_membership'] == 'unverified' for o in path['candidate_observations'])
        assert path['couplers'] == 'address_candidates_only'
        assert path['status'] == 'unresolved'
        assert path['route_verified'] is False
        assert path['usable_download_budget'] is None
        assert path['observed_minimum'] == 15
        assert (report['status'], report['complete']) == ('observed_with_blockers', True)
        assert management.opened == ['1.2.7', '1.1.0', '1.2.0']

    def test_the_requests_of_the_routers_are_counted_in_the_total(self, archive):
        self.setup_target(archive)
        management = self.management(router_device('1.1.0', mask=0x0910), router_device('1.2.0'))

        report = inspect(management, **local_path())

        path = report['path_capacity']
        counts = [len(o['trace']) for o in path['candidate_observations']]
        assert all(counts) and path['router_request_count'] == sum(counts)
        assert report['total_read_requests'] == (report['request_count'] + path['local_request_count']
                                                 + path['router_request_count'])

    def test_a_router_that_cannot_be_reached_ends_the_path_observation(self, archive):
        self.setup_target(archive)
        management = self.management(router_device('1.2.0'))

        report = inspect(management, **local_path())

        observations = report['path_capacity']['candidate_observations']
        assert [o['address'] for o in observations] == ['1.1.0']
        assert observations[0]['status'] == 'disconnected'
        assert observations[0]['detail']
        assert (report['status'], report['complete']) == ('path_observation_incomplete', False)
        assert management.attempted == ['1.2.7', '1.1.0']
        assert report['path_capacity']['route_verified'] is False

    @pytest.mark.parametrize('name,forwarding,status', (
        ('unsupported', 255, 'unsupported_value'), ('too_small', 14, 'unsupported_value')))
    def test_a_router_with_an_unsupported_capacity_ends_the_path_observation(self, archive, name, forwarding, status):
        self.setup_target(archive)
        management = self.management(router_device('1.1.0', forwarding=forwarding), router_device('1.2.0'))

        report = inspect(management, **local_path())

        assert [o['status'] for o in report['path_capacity']['candidate_observations']] == [status]
        assert report['status'] == 'path_observation_incomplete'

    def test_a_router_without_a_router_object_ends_the_path_observation(self, archive):
        self.setup_target(archive)
        plain = router_device('1.1.0')
        plain.properties[0, 71] = prop(4, b'\x00\x00\x00\x03', max_count=8)
        management = self.management(plain, router_device('1.2.0'))

        report = inspect(management, **local_path())

        observation, = report['path_capacity']['candidate_observations']
        assert observation['status'] == 'router_object_unresolved'
        assert report['status'] == 'path_observation_incomplete'

    def test_a_router_that_does_not_open_in_time_ends_the_path_observation(self, archive):
        self.setup_target(archive)
        management = ContextManagement(FakeDevice('1.2.7'), router_device('1.1.0'), slow=('1.1.0',))

        report = inspect(management, request_timeout=0.05, **local_path())

        observation, = report['path_capacity']['candidate_observations']
        assert observation['status'] == 'timeout'
        assert report['status'] == 'path_observation_incomplete'

    def test_the_error_of_a_router_is_recorded_with_its_text(self, archive):
        self.setup_target(archive)

        report = inspect(self.management(router_device('1.2.0')), **local_path())

        assert '1.1.0' in report['path_capacity']['candidate_observations'][0]['detail']

    def test_a_cancelled_path_observation_is_marked_incomplete(self, archive):
        self.setup_target(archive)
        started = asyncio.Event()
        router = router_device('1.1.0')

        async def hang(request, telegram):
            started.set()
            await asyncio.sleep(30)
        router.hook = hang
        management = self.management(router, router_device('1.2.0'))

        async def scenario():
            task = asyncio.ensure_future(inspect_archive(b'archive', management, bus_lock=asyncio.Lock(),
                                                         **local_path()))
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())

        report = archive.engines[0].report
        assert report['status'] == 'cancelled'
        assert report['complete'] is False

    def test_the_trace_of_a_router_is_recorded_even_when_its_reading_fails(self, archive):
        self.setup_target(archive)
        broken = router_device('1.1.0')
        broken.hook = raising(ManagementConnectionTimeout('slow'), descriptor)
        management = self.management(broken)

        report = inspect(management, **local_path())

        observation, = report['path_capacity']['candidate_observations']
        assert observation['status'] == 'timeout'
        assert len(observation['trace']) == 1

    def test_a_present_router_and_a_standard_router_both_count_as_observed(self, archive):
        self.setup_target(archive)
        management = self.management(router_device('1.1.0'), router_device('1.2.0', mask=0x0911))

        report = inspect(management, **local_path())

        assert report['status'] == 'observed_with_blockers'
        assert [o['status'] for o in report['path_capacity']['candidate_observations']] == [
            'present', 'standard_only']

    def test_the_couplers_are_not_read_when_the_target_preflight_is_incomplete(self, archive):
        self.setup_target(archive)
        management = FakeManagement(FakeDevice('1.2.7', mask=0x0705), router_device('1.1.0'), router_device('1.2.0'))

        report = inspect(management, **local_path())

        assert report['status'] == 'mismatch'
        assert report['path_capacity']['couplers'] == 'not_enumerated'
        assert management.attempted == ['1.2.7']

    def test_the_couplers_are_not_read_when_the_local_interface_is_incomplete(self, archive):
        self.setup_target(archive)
        management = self.management(router_device('1.1.0'), router_device('1.2.0'))
        factory = local_factory(FakeLocalConnection(local_replies(((0, 56), (14).to_bytes(2, 'big')))))

        report = inspect(management, **local_path(local_management_factory=factory))

        assert report['status'] == 'path_observation_incomplete'
        assert management.attempted == ['1.2.7']


class TestEpochGuard:
    def guard(self, epoch, report=None):
        report = report or {'identity_matches': True, 'path_capacity': {'local_interface': {'session_valid': True}}}
        return preflight._EpochGuard(report, epoch), report

    def test_without_an_epoch_function_nothing_is_checked(self):
        guard, report = self.guard(None)

        guard.check()

        assert guard.epoch is None
        assert report['identity_matches'] is True

    def test_an_unchanged_epoch_passes_and_is_asked_again_each_time(self):
        epoch = Epoch()
        guard, _ = self.guard(epoch)

        guard.check()
        guard.check()

        assert guard.epoch == 'epoch-1'

    @pytest.mark.parametrize('value', ('epoch-2', None, 0, ''), ids=safe_id)
    def test_a_changed_epoch_invalidates_the_session(self, value):
        epoch = Epoch()
        guard, report = self.guard(epoch)
        epoch.value = value

        with refused(PreflightMismatch):
            guard.check()

        assert report['identity_matches'] is False
        assert report['path_capacity']['session_consistent'] is False
        assert report['path_capacity']['local_interface']['session_valid'] is False

    @pytest.mark.parametrize('value', (None, 0, ''), ids=safe_id)
    def test_an_epoch_that_was_unknown_at_the_start_never_passes(self, value):
        epoch = Epoch(value)
        guard, report = self.guard(epoch)

        if value is None:
            with refused(PreflightMismatch):
                guard.check()
            assert report['identity_matches'] is False
        else:
            guard.check()

    def test_a_local_interface_that_is_not_a_dictionary_is_left_alone(self):
        epoch = Epoch()
        report = {'identity_matches': True, 'path_capacity': {'local_interface': 'unqueried'}}
        guard, _ = self.guard(epoch, report)
        epoch.value = 'epoch-2'

        with refused(PreflightMismatch):
            guard.check()

        assert report['path_capacity']['local_interface'] == 'unqueried'
        assert report['path_capacity']['session_consistent'] is False


class TestFinishInspection:
    def report(self, **changes):
        base = {'trace': [1, 2, 3], 'complete': True, 'identity_matches': True,
                'path_capacity': {'local_interface': {'address': GATEWAY, 'audit': [1, 2]}}}
        return base | changes

    def finish(self, **changes):
        report = self.report(**changes)
        return preflight._finish_inspection(report, candidate_image())

    def test_the_counts_cover_the_trace_the_local_reads_and_the_router_reads(self):
        report = self.report()
        report['path_capacity']['candidate_observations'] = [{'trace': [1]}, {'trace': [1, 2]}, {}]

        finished = preflight._finish_inspection(report, candidate_image())

        assert finished is report
        assert report['request_count'] == 3
        assert report['path_capacity']['local_request_count'] == 2
        assert report['path_capacity']['router_request_count'] == 3
        assert report['total_read_requests'] == 8

    def test_a_local_interface_that_is_no_dictionary_has_no_local_reads(self):
        report = self.finish(path_capacity={'local_interface': 'unqueried'})

        assert report['path_capacity']['local_request_count'] == 0

    def test_a_local_interface_without_audit_has_no_local_reads(self):
        report = self.finish(path_capacity={'local_interface': {'address': GATEWAY}})

        assert report['path_capacity']['local_request_count'] == 0

    @pytest.mark.parametrize('complete,matches', ((True, False), (False, True), (False, False)))
    def test_the_gateway_address_is_proven_only_by_a_complete_and_matching_preflight(self, complete, matches):
        path = {'local_interface': {'status': 'present', 'address': GATEWAY, 'router_address': GATEWAY,
                                    'tunnel_address': TUNNEL, 'knxnetip_description': {'individual_address': GATEWAY},
                                    'device_capacity': {'status': 'present', 'value': 100},
                                    'bus_access': {'status': 'present', 'value': 96}},
                'target': {'status': 'present', 'value': 15}, 'session_consistent': True}

        report = self.finish(complete=complete, identity_matches=matches, path_capacity=path)

        assert report['path_capacity']['route_verified'] is False

    def test_a_complete_matching_preflight_can_prove_the_line(self):
        path = {'local_interface': {'status': 'present', 'address': GATEWAY, 'router_address': GATEWAY,
                                    'tunnel_address': TUNNEL, 'knxnetip_description': {'individual_address': GATEWAY},
                                    'device_capacity': {'status': 'present', 'value': 100},
                                    'bus_access': {'status': 'present', 'value': 96}},
                'target': {'status': 'present', 'value': 15}, 'session_consistent': True}

        report = self.finish(path_capacity=path)

        assert report['path_capacity']['route_verified'] is True
        assert report['path_capacity']['target_address'] == TARGET

    def test_the_path_gets_a_fresh_time_stamp(self):
        report = self.finish()

        assert datetime.fromisoformat(report['path_capacity']['finished']).tzinfo is not None
