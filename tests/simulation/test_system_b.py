"""The System B execution of an archive and the device model that is built from one product."""
import asyncio
import json

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.configuration.image import digest
from knxplain.downloads.engine import SimulationError
from knxplain.simulation import system_b
from knxplain.simulation.adapter.system_b import SystemBAdapter, SystemBCemiAdapter
from knxplain.simulation.system_b import SystemBCemiLink, SystemBDevice, SystemBExecution
from knxplain.transport.apdu import APDUError
from simulation.systemb_data import (Context, describe, data, fake_app, loading, read, run, start_loading,
                                     stored_archive, write)

PROGRAM = bytes.fromhex('0064184110')
ORIGINAL = {'application': 'M-0064_A-1', 'source_snapshot': {'mask': '0x07B0'}, 'parameters': {}, 'address': '1.1.7',
            'product_sha256': 'ab' * 32}


class Recorder:
    def __init__(self, result=None):
        self.calls, self.result = [], result

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.result


class TestSource:
    @pytest.fixture
    def stages(self, monkeypatch):
        self.verified = Recorder()
        self.products = []
        app = fake_app()
        monkeypatch.setattr(system_b, 'verify_archive', self.verified)
        monkeypatch.setattr(system_b, 'Application', type('Apps', (), {'from_archive': staticmethod(
            lambda archive, name: self.products.append((archive.namelist(), name)) or app)}))
        self.model = 'SystemB'
        monkeypatch.setattr(system_b, 'execution_model', lambda given: self.model if given is app else None)
        return app

    def test_the_verified_archive_gives_the_product_and_the_stored_image(self, stages):
        raw = stored_archive(ORIGINAL)

        app, original = SystemBExecution(raw).source()

        assert app is stages and original == ORIGINAL
        assert self.verified.calls == [((raw,), {})]
        assert self.products == [([], 'M-0064_A-1')]

    def test_another_management_model_is_refused(self, stages):
        self.model = 'System2'

        with pytest.raises(SimulationError):
            SystemBExecution(stored_archive(ORIGINAL)).source()


class Candidate:
    """Replaces the image builder; `image` is what it builds from the arguments that it saw."""

    def __init__(self, monkeypatch, blockers=()):
        self.seen = []
        self.blockers = list(blockers)
        monkeypatch.setattr(system_b, 'build_image', self)

    def __call__(self, app, snapshot, parameters, **options):
        self.seen.append((app, snapshot, parameters, options))
        return {'bound_load_plan': {'blockers': self.blockers}, 'sha256': 'old', 'parameters': parameters}


class TestCandidate:
    @pytest.fixture
    def source(self, monkeypatch):
        app = fake_app()
        monkeypatch.setattr(SystemBExecution, 'source', lambda self: (app, dict(ORIGINAL)))
        return app

    def test_the_image_is_built_from_the_stored_reading(self, monkeypatch, source):
        builder = Candidate(monkeypatch)

        SystemBExecution(b'raw', (('a', 1),)).candidate()

        app, snapshot, parameters, options = builder.seen[0]
        assert app is source and snapshot == ORIGINAL['source_snapshot'] and parameters == {'a': 1}
        assert options == {'address': '1.1.7', 'product_sha256': 'ab' * 32, 'load_context': None,
                           'table_configuration': None}

    def test_the_stored_load_context_and_tables_are_used(self, monkeypatch):
        original = {**ORIGINAL, 'load_context': 'context', 'table_configuration': 'tables'}
        monkeypatch.setattr(SystemBExecution, 'source', lambda self: (fake_app(), original))
        builder = Candidate(monkeypatch)

        SystemBExecution(b'raw').candidate()

        options = builder.seen[0][3]
        assert options['load_context'] == 'context' and options['table_configuration'] == 'tables'

    def test_the_digest_covers_the_image_without_the_old_digest(self, monkeypatch, source):
        Candidate(monkeypatch)

        image = SystemBExecution(b'raw').candidate()

        assert image['sha256'] == digest({k: v for k, v in image.items() if k != 'sha256'})

    def test_a_blocked_recipe_is_refused(self, monkeypatch, source):
        Candidate(monkeypatch, blockers=['unsupported'])

        with pytest.raises(SimulationError):
            SystemBExecution(b'raw').candidate()

    def test_the_contract_is_typed_from_the_candidate(self, monkeypatch, source):
        typed = Recorder('contract')
        monkeypatch.setattr(system_b, 'typed_contract', typed)
        monkeypatch.setattr(SystemBExecution, 'candidate', lambda self: 'image')

        assert SystemBExecution(b'raw').contract() == 'contract'
        assert typed.calls == [((source, 'image'), {})]


class TestExpectedIdentity:
    @pytest.mark.parametrize('app, identity', [
        (fake_app(), '07b00064184110'),
        (fake_app('M-0083_A-00B0-32-0DFC', mask=0x091A, number='176', version='50'), '091a008300b032'),
        (fake_app('M-1083_A-0001-01-0000', number='1', version='1'), '07b01083000101')], ids=safe_id)
    def test_the_mask_and_program_of_the_product(self, monkeypatch, app, identity):
        monkeypatch.setattr(SystemBExecution, 'source', lambda self: (app, {}))

        assert SystemBExecution(b'raw').expected_identity() == bytes.fromhex(identity)


class TestValidate:
    @pytest.fixture
    def native(self, monkeypatch):
        monkeypatch.setattr(SystemBExecution, 'candidate', lambda self: 'image')
        monkeypatch.setattr(SystemBExecution, 'contract', lambda self: 'contract')
        monkeypatch.setattr(SystemBExecution, 'expected_identity', lambda self: b'identity')
        device = SystemBDevice(Context(archive=b'raw'))
        return SystemBAdapter(device)

    def test_the_local_adapter_with_the_same_context_is_accepted(self, native):
        assert SystemBExecution(b'raw').validate('image', native, 'contract') == b'identity'

    def test_the_local_cemi_adapter_is_accepted(self, native):
        adapter = SystemBCemiAdapter(SystemBCemiLink(native.device))

        assert SystemBExecution(b'raw').validate('image', adapter, 'contract') == b'identity'

    def test_a_subclass_of_a_local_adapter_is_refused(self, native):
        adapter = type('Other', (SystemBAdapter,), {})(native.device)

        with pytest.raises(SimulationError):
            SystemBExecution(b'raw').validate('image', adapter, 'contract')

    def test_an_adapter_over_another_device_is_refused(self, native):
        native.device = object()

        with pytest.raises(SimulationError):
            SystemBExecution(b'raw').validate('image', native, 'contract')

    @pytest.mark.parametrize('archive, image, contract', [
        (b'other', 'image', 'contract'), (b'raw', 'changed', 'contract'), (b'raw', 'image', 'changed')], ids=safe_id)
    def test_a_changed_context_is_refused(self, native, archive, image, contract):
        with pytest.raises(SimulationError):
            SystemBExecution(archive).validate(image, native, contract)


class TestExecutionSteps:
    def test_the_class_names_the_native_profile(self):
        execution = SystemBExecution(b'raw')

        assert (execution.native_profile_kind, execution.memory_mapped, execution.coupled_lsms,
                execution.device_control, execution.parameters) == ('system_b', False, None, True, ())

    def test_a_load_event_is_sent_to_the_load_control_of_its_object(self):
        calls = []

        class Engine:
            objects = {4: 6}

            async def call(self, service, **fields):
                calls.append((service, fields))
                return b'\x02'

        op = {'load_event': {'data_hex': '01' + '00' * 9}, 'attributes': {'LsmIdx': '4'}}

        assert run(SystemBExecution(b'raw').event(Engine(), op)) == b'\x02'
        assert calls == [('LoadEvent', {'object_index': 6, 'property_id': 5, 'start_index': 1, 'count': 1,
                                        'data': b'\x01' + bytes(9)})]

    def test_the_state_is_the_load_control_property(self):
        class Engine:
            async def prop(self, obj, pid):
                return obj, pid

        assert run(SystemBExecution(b'raw').state(Engine(), 3)) == (3, 5)

    def test_there_is_no_load_data(self):
        assert run(SystemBExecution(b'raw').load_data(None, 0)) is None

    def test_no_group_objects_and_no_baseline_are_compared(self):
        execution = SystemBExecution(b'raw')

        assert execution.check_group_objects({}, {}) is None
        assert execution.difference_baseline({}, device_id='x') is None

    def test_the_compared_regions_are_the_captured_segments(self, monkeypatch):
        regions = Recorder([(0, 1, '00')])
        monkeypatch.setattr('knxplain.configuration.captured_regions.memory_regions', regions)

        assert SystemBExecution(b'raw').snapshot_regions('source', 'expected') == [(0, 1, '00')]
        assert regions.calls == [(('source', ('segments', 'table_segments')), {})]


def device(**options):
    built = SystemBDevice(Context(**{k: v for k, v in options.items() if k != 'object_indices'}),
                          object_indices=options.get('object_indices'))
    built.connected = True
    return built


class TestDeviceFromProduct:
    def test_the_product_and_the_captured_identity_are_kept(self):
        context = Context()

        built = SystemBDevice(context)

        assert built.archive == b'archive' and built.original is context.original
        assert built.mask_version == 0x07B0 and built.identity == bytes.fromhex('07b0') + PROGRAM
        assert built.bases == {ref: ref * 0x10000 for ref in range(1, 6)}
        assert built.properties[4, 13, 1] == PROGRAM
        assert built.properties[0, 12, 1] == b'\x00\x64' and built.descriptions[0, 12] == (4, False, 1, 255)

    def test_an_absent_second_program_is_empty(self):
        assert device().properties[5, 13, 1] == bytes(5)

    def test_an_expected_second_program_is_taken_from_the_product(self):
        app = fake_app(expected_ap2={'manufacturer': 0x83, 'number': 0x0102, 'version': 9})

        assert device(app=app).properties[5, 13, 1] == bytes.fromhex('0083010209')

    def test_the_program_of_the_captured_device_replaces_the_fixture_program(self):
        built = device(program={'manufacturer': 0x83, 'number': 0x0102, 'version': 7},
                       object_indices={1: 1, 2: 2, 3: 3, 4: 5, 5: 4})

        assert built.properties[5, 13, 1] == bytes.fromhex('0083010207')
        assert built.identity == bytes.fromhex('07b00083010207')
        assert data(built, 'Identity') == built.identity

    def test_the_identity_answers_the_program_of_the_runtime_application_object(self):
        built = device(object_indices={1: 1, 2: 2, 3: 3, 4: 5, 5: 4})

        assert data(built, 'Identity') == bytes.fromhex('07b0') + PROGRAM
        assert built.runtime(4) == 5 and built.runtime(0) == 0

    def test_the_identity_needs_a_connection(self):
        built = device()
        built.connected = False

        with pytest.raises(SimulationError):
            data(built, 'Identity')


class TestCapturedObjects:
    STANDARD = [0, 1, 2, 9, 3, 4]

    def test_further_captured_objects_answer_their_type(self):
        built = device(io_list=self.STANDARD + [50002, 7])

        assert built.object_types == {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4, 6: 50002, 7: 7}
        assert built.descriptions[0, 71] == (4, False, 8, 255)
        assert read(built, 0, 71, start=7) == (50002).to_bytes(2, 'big')

    @pytest.mark.parametrize('io_list', [None, [], [0, 1, 2], [0, 1, 2, 9, 3, 4], [0, 2, 1, 9, 3, 4, 7]],
                             ids=safe_id)
    def test_another_list_leaves_the_standard_objects(self, io_list):
        built = device(io_list=io_list)

        assert len(built.object_types) == 6 and built.descriptions[0, 71] == (4, False, 6, 255)


class TestStandardProperties:
    PROPERTIES = {(0, 51): {'pdt': 2, 'width': 1}, (4, 16): {'pdt': 2, 'width': 1},
                  (0, 85): {'pdt': 4, 'width': 2}, (4, 99): {'pdt': 2, 'width': 1}}

    def built(self):
        return device(properties=self.PROPERTIES)

    def test_the_standard_entries_of_the_contract_become_writable_zero_properties(self):
        built = self.built()

        assert built.standard >= {(0, 51), (4, 16), (0, 85)} and (4, 99) not in built.standard
        assert describe(built, 0, 85) == bytes([0, 85, 1, 4 | 128, 0, 1, 255])
        assert read(built, 0, 85) == bytes(2)
        assert (4, 99) not in built.descriptions

    def test_the_count_of_a_standard_property_is_one(self):
        assert read(self.built(), 0, 85, start=0) == b'\x00\x01'

    def test_a_write_needs_the_first_application_object_to_load(self):
        built = self.built()
        start_loading(built, 5)

        with pytest.raises(SimulationError):
            write(built, 0, 51, b'\x01')

    def test_a_standard_property_that_the_device_declares_read_only_is_not_written(self):
        built = self.built()
        built.descriptions[0, 51] = (2, False, 1, 255)
        start_loading(built, 4)
        start_loading(built, 5)

        with pytest.raises(APDUError):
            write(built, 0, 51, b'\x01')

    def test_a_write_needs_the_application_objects_to_load(self):
        built = self.built()
        start_loading(built, 4)

        with pytest.raises(SimulationError):
            write(built, 0, 51, b'\x01')
        start_loading(built, 5)
        assert write(built, 0, 51, b'\x01') == b'\x01'
        assert read(built, 0, 51) == b'\x01'

    @pytest.mark.parametrize('raw, start, count', [(b'\x01\x02', 1, 1), (b'\x01', 0, 1), (b'\x01\x02', 1, 2)],
                             ids=safe_id)
    def test_a_standard_write_is_one_element_of_the_declared_width(self, raw, start, count):
        built = self.built()
        start_loading(built, 4)
        start_loading(built, 5)

        with pytest.raises((SimulationError, APDUError)):
            write(built, 0, 51, raw, start=start, count=count)

    def test_a_standard_property_needs_a_connection(self):
        built = self.built()
        built.connected = False

        with pytest.raises(SimulationError):
            read(built, 0, 51)

    def test_the_moved_object_holds_its_standard_property(self):
        built = device(properties={(4, 16): {'pdt': 2, 'width': 1}}, object_indices={1: 1, 2: 2, 3: 3, 4: 5, 5: 4})

        assert read(built, 5, 16) == b'\x00'

    def test_other_services_and_properties_follow_the_base_model(self):
        built = self.built()

        assert read(built, 0, 56) == b'\x00\x0f' and data(built, 'ObjectType', object_index=1) == b'\x00\x01'


def write_prop(obj, start=None, pid='27'):
    attributes = {'ObjIdx': str(obj), 'PropId': pid}
    if start is not None:
        attributes['StartElement'] = str(start)
    return {'operation': 'LdCtrlWriteProp', 'attributes': attributes,
            'property_request': {'object_index': obj, 'property_id': int(pid)}}


def image_prop(ref, pid=27):
    return {'operation': 'LdCtrlLoadImageProp', 'attributes': {},
            'property_request': {'object_index': ref, 'property_id': pid}}


def stamp(ref, count=1, raw=None, **extra):
    record = {'object_index': ref, 'property_id': 27, 'count': count,
              'data_hex': (raw if raw is not None else bytes(range(8 * count))).hex(), **extra}
    return {'before': record, 'after': dict(record)}


class TestMemoryDescriptorModel:
    def test_the_written_elements_raise_the_maximum_of_the_descriptor(self):
        built = device(operations=[write_prop(4, 12), write_prop(4, 2)])

        assert built.descriptions[4, 27] == (24, True, 12, 255)

    def test_a_write_step_without_a_property_request_does_not_count_as_a_descriptor(self):
        bare = {'operation': 'LdCtrlWriteProp', 'attributes': {'PropId': '13'}}

        built = device(operations=[bare, image_prop(4)], load_properties=[stamp(4)])

        assert built.properties[4, 27, 1] == bytes(range(6)) + bytes(2)

    def test_a_write_without_start_element_counts_one(self):
        built = device(operations=[write_prop(1)])

        assert built.descriptions[1, 27] == (24, False, 1, 255)

    def test_the_maximum_follows_the_runtime_object(self):
        built = device(operations=[write_prop(4, 9)], object_indices={1: 1, 2: 2, 3: 3, 4: 5, 5: 4})

        assert built.descriptions[5, 27][2] == 9 and built.descriptions[4, 13][2] == 1

    def test_a_write_of_another_property_changes_nothing(self):
        built = device(operations=[write_prop(4, 20, pid='13')])

        assert built.descriptions[4, 27][2] == 8

    def test_an_image_property_takes_the_stable_captured_stamp(self):
        raw = bytes(range(16))

        built = device(operations=[image_prop(4)], load_properties=[stamp(4, 2, raw)])

        assert built.descriptions[4, 27] == (24, False, 2, 255)
        assert built.properties[4, 27, 1] == raw[:6] + bytes(2)
        assert built.properties[4, 27, 2] == raw[8:14] + bytes(2)

    def test_the_stamp_names_its_profile_reference(self):
        record = stamp(9, object_reference=4)

        built = device(operations=[image_prop(4)], load_properties=[record],
                       object_indices={1: 1, 2: 2, 3: 3, 4: 5, 5: 4})

        assert built.properties[5, 27, 1] == bytes(range(6)) + bytes(2)

    @pytest.mark.parametrize('records', [
        [], [stamp(4), stamp(4)], [stamp(5)], [{'before': stamp(4)['before'], 'after': stamp(5)['before']}],
        [{'before': {**stamp(4)['before'], 'property_id': 13}, 'after': {**stamp(4)['before'], 'property_id': 13}}]],
        ids=['none', 'two', 'other object', 'unstable', 'other property'])
    def test_exactly_one_stable_stamp_is_needed(self, records):
        with pytest.raises(SimulationError):
            device(operations=[image_prop(4)], load_properties=records)

    def test_a_stamp_of_the_wrong_width_is_refused(self):
        with pytest.raises(SimulationError):
            device(operations=[image_prop(4)], load_properties=[stamp(4, 2, bytes(8))])

    def test_other_stamps_do_not_disturb(self):
        built = device(operations=[image_prop(4)], load_properties=[stamp(5), stamp(4)])

        assert built.descriptions[4, 27][2] == 1

    def test_a_table_object_needs_no_stamp(self):
        built = device(operations=[image_prop(1)])

        assert (1, 27, 1) not in built.properties

    def test_a_written_descriptor_needs_no_stamp(self):
        built = device(operations=[write_prop(4), image_prop(4)])

        assert (4, 27, 1) not in built.properties

    @pytest.mark.parametrize('other', [write_prop(3), write_prop(4, pid='13'), image_prop(3, pid=13)], ids=safe_id)
    def test_a_write_elsewhere_does_not_replace_the_stamp(self, other):
        with pytest.raises(SimulationError):
            device(operations=[other, image_prop(4)])

    def test_an_image_property_of_another_property_id_needs_no_stamp(self):
        assert device(operations=[image_prop(4, pid=13)]).descriptions[4, 27][2] == 8

    def test_the_stamps_continue_after_a_skipped_object(self):
        built = device(operations=[image_prop(1), write_prop(3), image_prop(3), image_prop(4)],
                       load_properties=[stamp(4)])

        assert built.properties[4, 27, 1] == bytes(range(6)) + bytes(2)

    def test_a_context_without_captured_stamps_is_refused(self):
        context = Context(operations=[image_prop(4)])
        del context.original['load_properties']

        with pytest.raises(SimulationError):
            SystemBDevice(context)


class TestSecondProgramDescriptor:
    def test_a_recipe_for_the_second_program_builds_a_model(self):
        built = device(operations=[write_prop(5)])

        assert built.descriptions[5, 27] == (24, True, 1, 255)  # like the recipe target object 4, one element


class TestCompletion:
    def test_a_resource_without_recipe_gets_no_descriptor(self):
        built = device()
        built.properties.pop((4, 27, 1), None)
        loading(built, 4, 4)

        data(built, 'LoadEvent', object_index=4, property_id=5, start_index=1, count=1, data=b'\x02' + bytes(9))

        assert (4, 27, 1) not in built.properties and built.states[4] == 1

    def test_a_resource_with_recipe_gets_its_checksum(self):
        built = device(operations=[image_prop(4)], load_properties=[stamp(4, 1, (4).to_bytes(4, 'big') + bytes(4))])
        loading(built, 4, 4, mode=1, fill=5)

        data(built, 'LoadEvent', object_index=4, property_id=5, start_index=1, count=1, data=b'\x02' + bytes(9))

        assert built.properties[4, 27, 1][6:] != bytes(2)

    def test_a_table_always_gets_its_descriptor(self):
        built = device()
        loading(built, 1, 4)

        data(built, 'LoadEvent', object_index=1, property_id=5, start_index=1, count=1, data=b'\x02' + bytes(9))

        assert built.properties[1, 27, 1][:4] == (4).to_bytes(4, 'big')


class TestLink:
    def test_only_the_native_device_is_accepted(self):
        with pytest.raises(SimulationError):
            SystemBCemiLink(object())

    def test_a_subclass_of_the_native_device_is_refused(self):
        other = type('Other', (SystemBDevice,), {})(Context())

        with pytest.raises(SimulationError):
            SystemBCemiLink(other)

    def test_the_link_holds_the_device(self):
        built = SystemBDevice(Context())

        assert SystemBCemiLink(built).device is built
