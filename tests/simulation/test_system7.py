"""The local System 7 (M112) rehearsal: event and resource rules, the execution over an archive and the device model.

Every archive is synthetic (`system7_data`). Nothing here reaches a bus.
"""
import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from configuration.conftest import NS, refused, translated
from configuration.image_snapshots import Product, ref
from downloads.ids import safe_id
from knxplain.configuration import decoding
from knxplain.configuration.image import digest
from knxplain.downloads.engine import SimulationError
from knxplain.downloads.markers import DownloadMarker
from knxplain.simulation import system7
from knxplain.simulation.adapter.system7 import System7Adapter, System7CemiAdapter
from knxplain.simulation.system7 import (System7CemiLink, System7Device, System7Execution, _control_location,
                                         _memory_resources, _pointer_widths, control_space, mask_configuration,
                                         memory_control, unknown_description_text)
from simulation.system7_data import (ADDRESS, ADDRESS_AT, ADDRESS_TABLE, ASSOCIATION_AT, ASSOCIATION_TABLE,
                                     HARDWARE, OBJECTS_AT, PARAMETERS_AT, PRODUCT_STYLE, SYSTEM7_PROCEDURE, archive,
                                     base_reading, lsm, mcb, memory, procedure, product, segment, system1_archive,
                                     system7_archive, with_mcb)

PROPERTY_MASK = '2705'
ARCHIVE_PROGRAM = {'manufacturer': 131, 'number': 176, 'version': 11}
PROGRAM_BYTES = bytes.fromhex('008300b00b')


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


def execution(mask='0705', **options):
    return System7Execution(system7_archive(mask), **options)


def device(mask='0705', *, connect=True):
    model = System7Device(execution(mask))
    if connect:
        model.execute({'service': 'Connect'})
    return model


def original_of(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        return json.loads(outer.read('offline-image.json'))


def node(name='Resource', *children, **attributes):
    element = ElementTree.Element(f'{{{NS}}}{name}', {key: str(value) for key, value in attributes.items()})
    element.extend(children)
    return element


def resource(flavour=None, space=None, start=None, ref_=None, pid=None, *, name='x', access='remote',
             location=True, resource_type=True):
    children = []
    if location:
        values = {'AddressSpace': space, 'StartAddress': start, 'InterfaceObjectRef': ref_, 'PropertyID': pid}
        children.append(node('Location', **{k: v for k, v in values.items() if v is not None}))
    if resource_type:
        children.append(node('ResourceType', **({'Flavour': flavour} if flavour else {})))
    return node('Resource', *children, Name=name, Access=access)


def mask_app(*configurations):
    """An application stub whose mask definition holds the given HawkConfigurationData elements."""
    return SimpleNamespace(mask_definition=node('MaskVersion', *configurations))


def configuration(*resources, **attributes):
    return node('HawkConfigurationData', node('Resources', *resources), **attributes)


def status(kind, **options):
    return resource('LoadControl_M112', 'StandardMemory', 0xB6E9 + kind, **options)


def m112_control(**options):
    return resource('LoadControl_M112', 'StandardMemory', 0x104, **options)


def bcu2(kind, **options):
    return resource('LoadControl_Bcu2', 'SystemProperty', ref_=kind, pid=5, **options)


NAMES = ('GroupAddressTable', 'GroupAssociationTable', 'Application')


def named(element, name):
    element.set('Name', name)
    return element


def controls(control=lambda kind: m112_control(), state=status):
    return [named(build(kind), name + suffix)
            for kind, name in enumerate(NAMES, 1)
            for suffix, build in (('LoadControl', control), ('LoadStatus', state))]


class TestUnknownDescriptionText:
    def test_the_text_is_translated(self):
        assert translated(unknown_description_text())


class TestMemoryControl:
    @pytest.mark.parametrize('command', [1, 2, 4])
    @pytest.mark.parametrize('kind', [1, 2, 3, 4])
    def test_a_state_command_is_the_type_and_command_in_one_byte_and_ten_zeros(self, command, kind):
        event = bytes([command]) + bytes(9)

        assert memory_control(event, kind) == bytes([kind * 16 + command]) + bytes(10)

    def test_a_segment_event_keeps_its_data_behind_a_zero_segment_id(self):
        event = bytes([3, 2, 10, 11, 12, 13, 14, 15, 16, 17])

        assert memory_control(event, 2) == bytes([0x23, 2, 0, 10, 11, 12, 13, 14, 15, 16, 17])

    @pytest.mark.parametrize(('event', 'kind'), [
        (bytearray(10), 1), ('0' * 10, 1), (bytes([1]) + bytes(8), 1), (bytes([1]) + bytes(10), 1),
        (bytes([1]) + bytes(9), 0), (bytes([1]) + bytes(9), 5), (bytes([1]) + bytes(9), True),
        (bytes([1]) + bytes(9), 1.0), (bytes([1]) + bytes(9), '1'),
    ], ids=safe_id)
    def test_an_invalid_event_or_type_is_refused(self, event, kind):
        with refused() as caught:
            memory_control(event, kind)

        assert caught.value.args[0].source == 'Invalid System7 event'

    @pytest.mark.parametrize('command', [0, 5, 255])
    def test_an_unknown_command_is_refused(self, command):
        with refused() as caught:
            memory_control(bytes([command]) + bytes(9), 1)

        assert caught.value.args[0].source == 'Unsupported System7 event'

    @pytest.mark.parametrize('position', [1, 9])
    def test_a_state_command_with_data_is_refused(self, position):
        event = bytearray([1]) + bytearray(9)
        event[position] = 1

        with refused() as caught:
            memory_control(bytes(event), 1)

        assert caught.value.args[0].source == 'Reserved System7 event data'


class TestControlLocation:
    @pytest.mark.parametrize('suffix', ['LoadControl', 'LoadStatus', 'Other'])
    def test_a_resource_without_location_has_no_space(self, suffix):
        assert _control_location(resource('LoadControl_M112', location=False), 1, suffix) is None

    def test_the_status_of_its_own_type_is_memory(self):
        assert _control_location(status(2), 2, 'LoadStatus') == 'memory'

    def test_the_status_of_another_type_is_refused(self):
        assert _control_location(status(2), 3, 'LoadStatus') is None

    def test_a_status_address_is_no_control_byte_block(self):
        assert _control_location(status(2), 2, 'LoadControl') is None

    def test_the_control_block_at_0104_is_memory(self):
        assert _control_location(m112_control(), 1, 'LoadControl') == 'memory'

    @pytest.mark.parametrize(('element', 'suffix'), [
        (lambda: m112_control(), 'LoadStatus'),
        (lambda: resource('LoadControl_M112', 'StandardMemory', 0x105), 'LoadControl'),
        (lambda: resource('LoadControl_M112', 'SystemProperty', 0x104), 'LoadControl'),
        (lambda: resource('LoadControl_Bcu2', 'StandardMemory', 0x104), 'LoadControl'),
        (lambda: resource(None, 'StandardMemory', 0x104), 'LoadControl'),
        (lambda: resource('LoadControl_M112', 'StandardMemory', 0x104, resource_type=False), 'LoadControl'),
        (lambda: resource('LoadControl_Bcu2', 'StandardMemory', ref_=1, pid=5), 'LoadControl'),
        (lambda: resource('LoadControl_Bcu2', 'SystemProperty', ref_=2, pid=5), 'LoadControl'),
        (lambda: resource('LoadControl_Bcu2', 'SystemProperty', ref_=1, pid=6), 'LoadControl'),
        (lambda: resource('LoadControl_M112', 'SystemProperty', ref_=1, pid=5), 'LoadControl'),
    ], ids=safe_id)
    def test_anything_else_is_unverified(self, element, suffix):
        assert _control_location(element(), 1, suffix) is None

    @pytest.mark.parametrize('suffix', ['LoadControl', 'LoadStatus'])
    def test_pid_5_of_the_own_object_is_a_property(self, suffix):
        assert _control_location(bcu2(3), 3, suffix) == 'property'


class TestMaskConfiguration:
    def test_the_current_configuration_is_chosen_beside_a_legacy_one(self):
        current, legacy = configuration(), configuration(LegacyVersion=1)

        assert mask_configuration(mask_app(legacy, current)) is current

    @pytest.mark.parametrize('configurations', [
        lambda: (), lambda: (configuration(LegacyVersion=1),), lambda: (configuration(), configuration()),
    ], ids=safe_id)
    def test_not_exactly_one_current_configuration_is_refused(self, configurations):
        with refused() as caught:
            mask_configuration(mask_app(*configurations()))

        assert caught.value.args[0].source == 'Ambiguous System7 configuration'


class TestControlSpace:
    def test_memory_mapped_controls(self):
        assert control_space(mask_app(configuration(*controls()))) == 'memory'

    def test_property_load_controls(self):
        assert control_space(mask_app(configuration(*controls(bcu2, bcu2)))) == 'property'

    def refused_space(self, *resources):
        with refused() as caught:
            control_space(mask_app(configuration(*resources)))
        assert caught.value.args[0].source == 'Unverified System7 control/status resource'

    def test_mixed_spaces_are_refused(self):
        self.refused_space(*controls(state=bcu2))

    def test_an_unverified_resource_is_refused_even_if_all_are_alike(self):
        def other(kind):
            return resource('Other', 'StandardMemory', 1)

        self.refused_space(*controls(other, other))

    def test_a_missing_resource_is_refused(self):
        self.refused_space(*controls()[1:])

    def test_a_resource_that_is_declared_twice_is_refused(self):
        self.refused_space(*controls(), named(m112_control(), 'ApplicationLoadControl'))

    def test_a_resource_without_remote_access_does_not_count(self):
        local = named(m112_control(access='local1 local2'), 'ApplicationLoadControl')

        assert control_space(mask_app(configuration(*controls(), local))) == 'memory'

    def test_a_resource_without_access_does_not_count(self):
        silent = node('Resource', Name='ApplicationLoadControl')

        assert control_space(mask_app(configuration(*controls(), silent))) == 'memory'


class TestExecutionSource:
    def test_the_application_and_the_image_of_the_archive(self):
        app, original = execution().source()

        assert app.mask_version == 0x0705
        assert original == original_of(system7_archive())

    def test_an_archive_of_another_management_model_is_refused(self):
        with pytest.raises(ValueError):
            System7Execution(system1_archive()).source()

    def test_an_archive_that_fails_verification_is_refused(self):
        with refused():
            System7Execution(b'no zip').source()

    def test_the_local_types(self):
        assert execution().local_types() == (System7Device, (System7Adapter, System7CemiAdapter))

    def test_the_captured_memory_of_the_snapshot_regions(self):
        source = original_of(system7_archive())['source_snapshot']

        regions = execution().snapshot_regions(source, None)

        assert [(a, s) for a, s, _ in regions] == [(PARAMETERS_AT, 22), (OBJECTS_AT, 16), (ADDRESS_AT, 16),
                                                   (ASSOCIATION_AT, 16)]
        assert regions[0][2] == memory(PARAMETERS_AT, 22).hex()

    def test_there_is_no_own_group_object_check_and_no_difference_baseline(self):
        context = execution()

        assert context.check_group_objects({}, {'other': 1}) is None
        assert context.difference_baseline({}, device_id='d') is None

    @pytest.mark.parametrize(('mask', 'mapped', 'kind'), [
        ('0705', True, 'memory_mapped_m112'), ('0701', True, 'memory_mapped_m112'),
        (PROPERTY_MASK, False, 'm112_property_lsms'),
    ])
    def test_the_control_space_of_the_mask_file_names_the_profile(self, mask, mapped, kind):
        context = execution(mask)

        assert context.memory_mapped is mapped and context.native_profile_kind == kind

    def test_the_family_settings(self):
        assert System7Execution.MODEL == 'BimM112'
        assert System7Execution.SNAPSHOT_KINDS == ('segments', 'table_segments')
        assert System7Execution.coupled_lsms is None and System7Execution.device_control is True


class TestCandidate:
    def test_without_parameters_the_candidate_is_the_image_of_the_archive(self):
        image = execution().candidate()

        assert image == original_of(system7_archive())
        assert image['sha256'] == digest({k: v for k, v in image.items() if k != 'sha256'})

    def test_parameters_change_the_candidate(self):
        context = execution(parameters=((ref('byte'), '42'),))

        data = context.candidate()['segments'][0]['data_hex']

        assert data == '2a' + memory(PARAMETERS_AT, 22).hex()[2:]

    def test_the_stored_load_context_is_used(self):
        item = product('MV-0705', SYSTEM7_PROCEDURE)
        raw, image = archive(item, with_mcb(base_reading(item, '0x0705')), load_context={'text_encoding': 'utf-8'})

        assert System7Execution(raw).candidate() == image

    def test_the_stored_table_configuration_is_used(self):
        item = product('MV-0705', SYSTEM7_PROCEDURE)
        raw, image = archive(item, with_mcb(base_reading(item, '0x0705')),
                             table_configuration={'links': [], 'flags': {}})

        candidate = System7Execution(raw).candidate()

        assert candidate == image and candidate['table_configuration'] == {'links': [], 'flags': {}}

    def test_an_explicit_load_context_wins_over_the_stored_one(self):
        context = execution(load_context_json=json.dumps({'text_encoding': 'ascii'}))

        assert context.candidate()['load_context'] == {'text_encoding': 'ascii'}

    def test_a_blocked_recipe_is_refused(self):
        item = product('MV-0705', SYSTEM7_PROCEDURE, program=PRODUCT_STYLE.replace('ProductProcedure',
                                                                                   'DefaultProcedure'))
        raw, image = archive(item, with_mcb(base_reading(item, '0x0705')))
        assert image['bound_load_plan']['blockers']

        with refused() as caught:
            System7Execution(raw).candidate()

        assert caught.value.args[0].source == 'Native System7 recipe remains blocked: {blockers}'


class TestContract:
    def test_memory_mapped_masks_have_no_property_load_controls(self):
        context = execution()

        contract = context.contract()

        assert contract == {
            'types': {0: 0, 1: 1, 2: 2, 3: 3}, 'lsms': [1, 2, 3],
            'properties': {(0, 1): {'pdt': 4, 'width': 2}, (1, 1): {'pdt': 4, 'width': 2},
                           (2, 1): {'pdt': 4, 'width': 2}, (3, 1): {'pdt': 4, 'width': 2},
                           (0, 78): {'pdt': 22, 'width': 6}, (3, 27): {'pdt': 24, 'width': 8}},
            'master_data_sha256': context.source()[0].master_data_sha256}

    def test_property_load_controls_add_pid_5_of_the_three_machines(self):
        properties = execution(PROPERTY_MASK).contract()['properties']

        assert [properties[(n, 5)] for n in (1, 2, 3)] == [{'pdt': 0, 'width': 1}] * 3
        assert (0, 5) not in properties

    def with_candidate(self, monkeypatch, operations):
        context = execution()
        monkeypatch.setattr(System7Execution, 'candidate',
                            lambda self: {'bound_load_plan': {'operations': operations}})
        return context.contract()['properties']

    def test_the_task_identity_property_of_a_task_context_request(self, monkeypatch):
        properties = self.with_candidate(monkeypatch, [
            {'task_context_request': {'object_index': 3, 'property_id': 13}}])

        assert properties[(3, 13)] == {'pdt': 21, 'width': 5}

    def test_an_operation_without_a_request_adds_nothing(self, monkeypatch):
        assert len(self.with_candidate(monkeypatch, [{'operation': 'LdCtrlConnect'}])) == 4

    def test_an_unsupported_property_resource_is_refused(self, monkeypatch):
        with pytest.raises(SimulationError):
            self.with_candidate(monkeypatch, [{'property_request': {'object_index': 3, 'property_id': 28}}])


class TestValidate:
    def setup_method(self):
        self.context = execution()
        self.model = System7Device(self.context)
        self.adapter = System7Adapter(self.model)
        self.image, self.contract = self.context.candidate(), self.context.contract()

    def test_the_identity_is_mask_manufacturer_number_and_version(self):
        assert self.context.validate(self.image, self.adapter, self.contract) == bytes.fromhex('0705') + PROGRAM_BYTES

    def test_the_cemi_adapter_is_accepted(self):
        adapter = System7CemiAdapter(System7CemiLink(self.model))

        assert self.context.validate(self.image, adapter, self.contract)[:2] == b'\x07\x05'

    @pytest.mark.parametrize('adapter', [
        lambda model: SimpleNamespace(device=model), lambda model: System7Adapter.__new__(System7Adapter)])
    def test_only_the_local_adapter_over_the_local_model_is_accepted(self, adapter):
        other = adapter(self.model)
        if not hasattr(other, 'device'):
            other.device = SimpleNamespace(archive=self.context.archive)

        with pytest.raises(SimulationError):
            self.context.validate(self.image, other, self.contract)

    @pytest.mark.parametrize('change', ['archive', 'image', 'contract'])
    def test_another_archive_image_or_contract_is_refused(self, change):
        image, contract = self.image, self.contract
        if change == 'archive':
            self.model.archive = b'other'
        elif change == 'image':
            image = {**image, 'address': '9.9.9'}
        else:
            contract = {**contract, 'lsms': [1]}

        with pytest.raises(SimulationError):
            self.context.validate(image, self.adapter, contract)


class FakeEngine:
    """Records the calls of the execution hooks and answers with queued values."""

    def __init__(self, *answers, objects=None, types=None, operations=(), transfers=(), identity=None, chunk=64):
        self.calls, self.answers = [], list(answers)
        self.objects = objects or {1: 1, 2: 2, 3: 3}
        self.contract = {'types': types or {0: 0, 1: 1, 2: 2, 3: 3}}
        self.image = {'bound_load_plan': {'operations': list(operations), 'absolute_transfers': list(transfers)}}
        self.runtime_task_events, self.report, self.absolute_requests = {}, {}, []
        self.identity = identity or bytes.fromhex('0705') + PROGRAM_BYTES
        self.capacity = SimpleNamespace(memory_chunk_size=lambda service: {'MemoryWrite': chunk}[service])
        self.masked = []

    async def call(self, service, expected=None, **values):
        self.calls.append((service, expected, values))
        return self.answers.pop(0) if self.answers else b''

    async def prop(self, obj, pid):
        self.calls.append(('prop', obj, pid))
        return self.answers.pop(0)

    async def write_masked_memory(self, request, **options):
        self.masked.append((request, options))
        return [request['address']]


def event_operation(index=4, lsm_index='2', data='01000000000000000000', **more):
    return {'index': index, 'attributes': {'LsmIdx': lsm_index}, 'load_event': {'data_hex': data}, **more}


class TestEvent:
    def test_a_property_mask_writes_the_event_to_pid_5_of_the_object(self):
        engine = FakeEngine(b'\x02', objects={2: 7})

        state = asyncio.run(execution(PROPERTY_MASK).event(engine, event_operation()))

        assert state == b'\x02'
        assert engine.calls == [('LoadEvent', None, {'object_index': 7, 'property_id': 5, 'start_index': 1,
                                                     'count': 1, 'data': bytes([1]) + bytes(9)})]

    def test_a_memory_mask_writes_the_control_block_and_reads_the_state(self):
        engine = FakeEngine(b'', b'\x02', types={2: 3}, objects={2: 2, 3: 3})

        state = asyncio.run(execution().event(engine, event_operation()))

        assert state == b'\x02'
        assert engine.calls == [
            ('MemoryWrite', b'', {'address': 0x104, 'count': 11, 'data': bytes([0x31]) + bytes(10)}),
            ('MemoryRead', None, {'address': 0xB6E9 + 3, 'count': 1})]

    def test_the_prepared_attributes_and_event_win(self):
        engine = FakeEngine(b'', b'\x00')
        operation = event_operation(lsm_index='9', prepared_attributes={'LsmIdx': '1'},
                                    prepared_load_event={'data_hex': '04000000000000000000'})

        asyncio.run(execution().event(engine, operation))

        assert engine.calls[0][2]['data'] == bytes([0x14]) + bytes(10)

    def test_the_runtime_task_event_wins_over_the_prepared_one(self):
        engine = FakeEngine(b'', b'\x00')
        engine.runtime_task_events[4] = {'data_hex': '02000000000000000000'}

        asyncio.run(execution().event(engine, event_operation(prepared_load_event={'data_hex': 'ff'})))

        assert engine.calls[0][2]['data'] == bytes([0x22]) + bytes(10)

    def test_an_operation_without_an_event_is_refused(self):
        with pytest.raises(SimulationError):
            asyncio.run(execution().event(FakeEngine(), {'index': 1, 'attributes': {'LsmIdx': '1'}}))


class TestState:
    def test_a_property_mask_reads_pid_5(self):
        engine = FakeEngine(b'\x01')

        assert asyncio.run(execution(PROPERTY_MASK).state(engine, 3)) == b'\x01'
        assert engine.calls == [('prop', 3, 5)]

    def test_a_memory_mask_reads_the_status_byte_of_the_lsm_of_the_object(self):
        engine = FakeEngine(b'\x01', objects={1: 4, 3: 6}, types={1: 1, 3: 4})

        asyncio.run(execution().state(engine, 6))

        assert engine.calls == [('MemoryRead', None, {'address': 0xB6E9 + 4, 'count': 1})]


def transfer(before, address, data, **more):
    return {'before_operation': before, 'address': address, 'data_hex': data, **more}


class TestLoadData:
    def loaded(self, transfers, index=5, **options):
        engine = FakeEngine(transfers=transfers, **options)
        asyncio.run(execution().load_data(engine, index))
        return engine

    def test_only_the_transfers_before_this_operation_are_written(self):
        engine = self.loaded([transfer(4, 0x100, 'aa'), transfer(5, 0x200, 'bb'), transfer(6, 0x300, 'cc')])

        assert [r['address'] for r, _ in engine.masked] == [0x200]
        assert engine.absolute_requests == [0x200]

    def test_a_transfer_goes_out_in_parts_of_six_bytes_with_its_mask(self):
        data, mask = bytes(range(14)), 'ff' * 13 + '0f'

        engine = self.loaded([transfer(5, 0x100, data.hex(), write_mask_hex=mask)])

        assert engine.masked == [
            ({'service': 'MemoryWrite', 'address': 0x100 + offset, 'count': len(data[offset:offset + 6]),
              'data_hex': data[offset:offset + 6].hex(), 'write_mask_hex': mask[offset * 2:(offset + 6) * 2]},
             {'option': 1}) for offset in (0, 6, 12)]

    def test_without_a_mask_every_bit_is_written(self):
        engine = self.loaded([transfer(5, 0x100, 'aabb')])

        assert engine.masked[0][0]['write_mask_hex'] == 'ffff'

    def test_a_smaller_capacity_makes_smaller_parts(self):
        engine = self.loaded([transfer(5, 0x100, '00' * 9)], chunk=4)

        assert [(r['address'], r['count']) for r, _ in engine.masked] == [(0x100, 4), (0x104, 4), (0x108, 1)]

    def test_the_write_option_of_the_transfer_is_used(self):
        engine = self.loaded([transfer(5, 0x100, 'aa', write_option=2), transfer(5, 0x200, 'bb', write_option=3)])

        assert [o for _, o in engine.masked] == [{'option': 2}, {'option': 3}]


def task_operation(index=2, obj=3, event='0302aaaa00ffff000b00', **more):
    return {'index': index, 'task_context_request': {'object_index': obj, 'property_id': 13},
            'prepared_load_event': {'data_hex': event, 'target': 'x'}, **more}


class TestPrepareOnline:
    OBSERVED = bytes.fromhex('0083123401')

    @pytest.fixture(autouse=True)
    def known_manufacturer(self, monkeypatch):
        """The product file holds no master data; give its application the manufacturer groups."""
        original_source = System7Execution.source

        def source(context):
            app, original = original_source(context)
            app.manufacturer_compatibility = {0x83: None, 0x183: None, 0x99: 'group', 0x9a: 'group'}
            return app, original

        monkeypatch.setattr(System7Execution, 'source', source)

    def prepare(self, *operations, answers=None, **options):
        engine = FakeEngine(*(answers if answers is not None else [self.OBSERVED]), operations=operations, **options)
        asyncio.run(execution().prepare_online(engine))
        return engine

    def test_the_task_event_gets_the_manufacturer_of_the_device(self):
        operation = task_operation()
        engine = self.prepare({'index': 0, 'operation': 'LdCtrlConnect'}, operation, objects={3: 9})

        assert engine.calls == [('prop', 9, 13)]
        assert engine.runtime_task_events == {2: {'data_hex': '0302aaaa000083000b00', 'target': 'x'}}
        assert operation['prepared_load_event']['data_hex'] == '0302aaaa00ffff000b00'

    def test_the_report_names_the_fresh_read(self):
        engine = self.prepare(task_operation())

        app = execution().source()[0]
        [record] = engine.report['online_task_context']
        assert record == {
            'operation_index': 2, 'data_hex': self.OBSERVED.hex(), 'fresh_model_read': True,
            'compatibility_authority': record['compatibility_authority'],
            'master_data_sha256': app.master_data_sha256, 'product_equivalence_proven': False}
        assert record['compatibility_authority']

    def test_each_request_is_reported(self):
        engine = self.prepare(task_operation(1), {'index': 2}, task_operation(3),
                              answers=[self.OBSERVED, self.OBSERVED])

        assert [r['operation_index'] for r in engine.report['online_task_context']] == [1, 3]
        assert sorted(engine.runtime_task_events) == [1, 3]

    def test_the_expected_identity_must_be_the_observed_one(self):
        self.prepare(task_operation(expected_online_task_identity_hex=self.OBSERVED.hex()))

        with pytest.raises(SimulationError):
            self.prepare(task_operation(expected_online_task_identity_hex='0083123402'))

    @pytest.mark.parametrize('observed', [b'\x00\x83\x12\x34', b'\x00\x83\x12\x34\x01\x00'], ids=safe_id)
    def test_an_identity_of_another_length_is_refused(self, observed):
        with pytest.raises(SimulationError):
            self.prepare(task_operation(), answers=[observed])

    def test_another_manufacturer_is_refused(self):
        with pytest.raises(SimulationError):
            self.prepare(task_operation(), answers=[bytes.fromhex('0002123401')])

    def test_both_bytes_of_the_device_manufacturer_count(self):
        engine = self.prepare(task_operation(), identity=bytes.fromhex('0705') + bytes.fromhex('018300b00b'),
                              answers=[bytes.fromhex('0183123401')])

        assert engine.runtime_task_events[2]['data_hex'] == '0302aaaa000183000b00'

    def test_the_product_manufacturer_is_read_from_the_device_identity(self):
        with pytest.raises(SimulationError):
            self.prepare(task_operation(), identity=bytes.fromhex('0705') + bytes.fromhex('000200b00b'))


class TestMemoryResources:
    SNAPSHOT = {'program': ARCHIVE_PROGRAM, 'tables': {'association_location': 0x4040}}

    def pointer(self, name='GroupAssociationTablePtr', start=0xB6F8, length=2, access='remote', style=None,
                space='StandardMemory', **options):
        element = node('Resource', Name=name, Access=access, **({'MgmtStyle': style} if style else {}))
        if options.get('location', True):
            element.append(node('Location', AddressSpace=space, StartAddress=start))
        if options.get('resource_type', True):
            element.append(node('ResourceType', Length=length))
        return element

    def resources(self, *elements):
        return _memory_resources(mask_app(configuration(*elements)), self.SNAPSHOT)

    def test_the_application_id_and_the_association_pointer_by_address(self):
        found = self.resources(self.pointer('ApplicationId', 0xB6E5, 5), self.pointer())

        assert found == {0xB6E5: PROGRAM_BYTES, 0xB6F8: b'\x40\x40'}

    def test_the_pointer_has_the_length_of_the_mask_file(self):
        assert self.resources(self.pointer(length=4)) == {0xB6F8: b'\x00\x00\x40\x40'}

    def test_a_resource_without_a_captured_value_is_left_out(self):
        assert self.resources(self.pointer('GroupAddressTable'), self.pointer()) == {0xB6F8: b'\x40\x40'}

    @pytest.mark.parametrize('change', [
        {'location': False}, {'resource_type': False}, {'space': 'SystemProperty'}, {'access': 'local1'},
        {'style': 'simple'}], ids=safe_id)
    def test_a_resource_that_is_no_remote_memory_value_is_skipped(self, change):
        found = self.resources(self.pointer('ApplicationId', 0x10, 5, **change), self.pointer())

        assert found == {0xB6F8: b'\x40\x40'}

    def test_a_resource_without_access_is_skipped(self):
        element = self.pointer('ApplicationId', 0x10, 5)
        del element.attrib['Access']

        assert self.resources(element, self.pointer()) == {0xB6F8: b'\x40\x40'}

    def test_an_lsm_style_resource_counts(self):
        assert self.resources(self.pointer(style='lsm')) == {0xB6F8: b'\x40\x40'}

    def test_a_mask_without_a_configuration_has_no_resources(self):
        assert _memory_resources(mask_app(), self.SNAPSHOT) == {}


class TestPointerWidths:
    def pointer(self, name='GroupAddressTablePtr', ref_=1, length='2', access='remote', space='SystemProperty',
                pid='7', location=True, resource_type=True):
        element = node('Resource', Name=name, Access=access)
        if location:
            element.append(node('Location', AddressSpace=space, InterfaceObjectRef=ref_, PropertyID=pid))
        if resource_type:
            element.append(node('ResourceType', Length=length))
        return element

    def widths(self, *elements):
        return _pointer_widths(mask_app(configuration(*elements)))

    def test_the_width_of_each_pointer_object(self):
        found = self.widths(self.pointer(), self.pointer('GroupAssociationTablePtr', 2, '4'))

        assert found == {1: 2, 2: 4}

    @pytest.mark.parametrize('change', [
        {'name': 'GroupObjectTablePtr'}, {'location': False}, {'resource_type': False}, {'space': 'StandardMemory'},
        {'pid': '6'}, {'access': 'local1'}, {'length': '3'}], ids=safe_id)
    def test_other_resources_keep_the_default_width(self, change):
        assert self.widths(self.pointer(**change)) == {}

    def test_a_resource_without_access_keeps_the_default_width(self):
        element = self.pointer()
        del element.attrib['Access']

        assert self.widths(element) == {}

    def test_a_mask_without_a_configuration_has_no_widths(self):
        assert _pointer_widths(mask_app()) == {}


class TestDeviceStart:
    def test_the_memory_holds_the_captured_segments_and_tables(self):
        model = device()

        held = bytes(model.memory.memory[ADDRESS_AT + i] for i in range(16))

        assert held == memory(ADDRESS_AT, 16)
        assert model.memory.memory[PARAMETERS_AT] == memory(PARAMETERS_AT, 1)[0]

    def test_the_machines_start_loaded_and_the_peer_disconnected(self):
        model = device(connect=False)

        assert model.states == {1: 1, 2: 1, 3: 1} and model.connected is False
        assert model.mask_version == 0x0705 and model.archive == system7_archive()

    def test_the_hardware_type_comes_from_the_compare_step_if_the_capture_has_none(self):
        assert device().hardware == bytes.fromhex(HARDWARE)

    def test_the_mcb_of_the_application_object_is_the_stable_capture(self):
        model = device()

        assert model.mcbs == {3: mcb(memory(PARAMETERS_AT, 22)) + mcb(memory(OBJECTS_AT, 16))}


def with_snapshot(monkeypatch, change):
    """A device over the archive of 0705 whose captured snapshot (and load properties) `change` edits."""
    original_source = System7Execution.source

    def source(self):
        app, original = original_source(self)
        change(original)
        return app, original

    monkeypatch.setattr(System7Execution, 'source', source)
    image = execution_candidate()
    monkeypatch.setattr(System7Execution, 'candidate', lambda self: image)
    return System7Device(System7Execution(system7_archive()))


def execution_candidate():
    return original_of(system7_archive())


def captured(obj=4, pid=50, data_type=2, count=3, data='010203'):
    return {'object_index': obj, 'property_id': pid, 'data_type': data_type, 'count': count, 'data_hex': data}


class TestCapturedFixtures:
    def device_with(self, monkeypatch, **keys):
        return with_snapshot(monkeypatch, lambda original: original['source_snapshot'].update(keys))

    def test_every_kind_of_initial_segment_fills_the_memory(self, monkeypatch):
        model = self.device_with(monkeypatch,
                                 supplemental_segments=[{'address': 0x600, 'data_hex': '0102'}],
                                 procedure_segments=[{'address': 0x700, 'data_hex': '03'}])

        assert [model.memory.memory[a] for a in (0x600, 0x601, 0x700)] == [1, 2, 3]

    def test_a_snapshot_without_optional_segments_and_properties(self, monkeypatch):
        def strip(original):
            for key in ('table_segments', 'supplemental_segments', 'procedure_segments', 'properties'):
                original['source_snapshot'].pop(key, None)

        model = with_snapshot(monkeypatch, strip)

        assert ADDRESS_AT not in model.memory.memory and model.captured_properties == {}

    def test_the_captured_hardware_type_wins(self, monkeypatch):
        hardware = captured(0, 78, 22, 1, '0a0b0c0d0e0f')

        model = self.device_with(monkeypatch, properties=[hardware, captured()])

        assert model.hardware == bytes.fromhex('0a0b0c0d0e0f')
        assert list(model.captured_properties) == [(4, 50)]

    def test_a_hardware_type_of_another_length_is_refused(self, monkeypatch):
        with pytest.raises(SimulationError):
            self.device_with(monkeypatch, properties=[captured(0, 78, 22, 1, '0a0b0c0d0e')])

    def test_a_captured_property_keeps_type_width_count_and_bytes(self, monkeypatch):
        model = self.device_with(monkeypatch, properties=[captured(data_type=4, count=2, data='01020304')])

        assert model.captured_properties == {(4, 50): (4, 2, 2, b'\x01\x02\x03\x04')}

    @pytest.mark.parametrize('pid', [1, 5, 7, 13, 14, 27, 56, 71, 78])
    def test_a_capture_of_a_standard_property_is_refused(self, monkeypatch, pid):
        with pytest.raises(SimulationError):
            self.device_with(monkeypatch, properties=[captured(obj=4, pid=pid)])

    def test_a_property_captured_twice_is_refused(self, monkeypatch):
        with pytest.raises(SimulationError):
            self.device_with(monkeypatch, properties=[captured(), captured()])

    @pytest.mark.parametrize(('data_type', 'count', 'data'), [
        (47, 1, '01'), (0, 1, ''), (4, 2, '010203'), (4, 1, '010203')], ids=safe_id)
    def test_an_extent_that_does_not_fit_the_data_type_is_refused(self, monkeypatch, data_type, count, data):
        with pytest.raises((SimulationError, ValueError)):
            self.device_with(monkeypatch, properties=[captured(data_type=data_type, count=count, data=data)])

    def stable(self, original):
        return original['load_properties'][0]

    @pytest.mark.parametrize('change', ['unstable', 'other object', 'twice'])
    def test_the_mcb_needs_exactly_one_stable_descriptor(self, monkeypatch, change):
        def edit(original):
            record = original['load_properties'][0]
            if change == 'unstable':
                record['after'] = {**record['after'], 'data_hex': '00' * 16}
            elif change == 'other object':
                record['before'] = record['after'] = {**record['before'], 'object_index': 4}
            else:
                original['load_properties'].append(record)

        with pytest.raises(SimulationError):
            with_snapshot(monkeypatch, edit)


class TestConnection:
    def test_connect_twice_is_refused(self):
        model = device()

        with pytest.raises(SimulationError):
            model.execute({'service': 'Connect'})

    def test_connect_and_disconnect(self):
        model = device(connect=False)

        assert model.execute({'service': 'Connect'}) == b'' and model.connected is True
        assert model.execute({'service': 'Disconnect'}) == b'' and model.connected is False

    def test_disconnect_leaves_an_unfinished_load_alone(self):
        model = device()
        model.states[2] = 2

        assert model.execute({'service': 'Disconnect'}) == b''

    def test_a_restart_disconnects(self):
        model = device()

        assert model.execute({'service': 'Restart'}) == b'' and model.connected is False

    @pytest.mark.parametrize('state', [0, 2])
    def test_a_restart_before_every_machine_is_loaded_is_refused(self, state):
        model = device()
        model.states[2] = state

        with pytest.raises(SimulationError):
            model.execute({'service': 'Restart'})

        assert model.connected is True

    def test_a_service_without_a_connection_is_refused(self):
        with pytest.raises(SimulationError):
            device(connect=False).execute({'service': 'Identity'})


class TestRestartMarkers:
    MARKER = DownloadMarker('APP', 'seg', PARAMETERS_AT, 2, '0101', '0001', 'test')
    OTHER = DownloadMarker('OTHER', 'seg', PARAMETERS_AT + 4, 1, '07', '00', 'test')

    def restarted(self, monkeypatch, written, application='APP'):
        monkeypatch.setattr(system7, 'MARKERS', (self.OTHER, self.MARKER))
        model = device()
        model.image = {**model.image, 'application': application}
        model.memory.memory.update({PARAMETERS_AT + i: b for i, b in enumerate(written)})
        model.execute({'service': 'Restart'})
        return bytes(model.memory.memory[PARAMETERS_AT + i] for i in range(len(written)))

    def test_a_written_marker_is_reset_by_the_restart(self, monkeypatch):
        assert self.restarted(monkeypatch, b'\x01\x01\x09') == b'\x00\x01\x09'

    def test_another_value_stays(self, monkeypatch):
        assert self.restarted(monkeypatch, b'\x01\x02') == b'\x01\x02'

    def test_a_marker_of_another_application_stays(self, monkeypatch):
        assert self.restarted(monkeypatch, b'\x01\x01', application='NONE') == b'\x01\x01'

    def test_a_disconnect_resets_nothing(self, monkeypatch):
        monkeypatch.setattr(system7, 'MARKERS', (self.MARKER,))
        model = device()
        model.image = {**model.image, 'application': 'APP'}
        model.memory.memory.update({PARAMETERS_AT: 1, PARAMETERS_AT + 1: 1})

        model.execute({'service': 'Disconnect'})

        assert model.memory.memory[PARAMETERS_AT] == 1


def described(model, obj, pid):
    return model.execute({'service': 'Description', 'object_index': obj, 'property_id': pid})


def read(model, obj, pid, start=1, count=1):
    return model.execute({'service': 'ReadProperty', 'object_index': obj, 'property_id': pid, 'start_index': start,
                          'count': count})


class TestStandardProperties:
    def test_the_identity_is_the_mask_and_the_program(self):
        assert device().execute({'service': 'Identity'}) == b'\x07\x05' + PROGRAM_BYTES

    @pytest.mark.parametrize(('obj', 'pid', 'pdt', 'count', 'data'), [
        (0, 1, 4, 1, '0000'), (2, 1, 4, 1, '0002'), (0, 71, 4, 4, '0000000100020003'), (0, 78, 22, 1, HARDWARE),
        (0, 14, 51, 1, '00'), (0, 56, 4, 1, '000f'), (1, 5, 0, 1, '01'), (3, 13, 21, 1, PROGRAM_BYTES.hex()),
    ])
    def test_description_and_value(self, obj, pid, pdt, count, data):
        model = device()

        assert described(model, obj, pid) == bytes([obj, pid, 1, pdt, 0, count, 0xff])
        assert read(model, obj, pid, 1, count) == bytes.fromhex(data)
        assert read(model, obj, pid, 0) == count.to_bytes(2, 'big')

    def test_a_read_gives_the_requested_elements(self):
        assert read(device(), 0, 71, 2, 2) == bytes.fromhex('00010002')

    def test_the_mcb_of_the_application_object(self):
        model = device()

        assert described(model, 3, 27) == bytes([3, 27, 1, 24, 0, 2, 0xff])
        assert read(model, 3, 27, 2) == mcb(memory(OBJECTS_AT, 16))

    @pytest.mark.parametrize(('obj', 'at'), [(1, ADDRESS_AT), (2, ASSOCIATION_AT)])
    def test_the_table_pointer_is_four_bytes_without_a_mask_resource_of_the_width(self, obj, at):
        model = device()
        model.pointer_widths = {}

        assert described(model, obj, 7)[3] == 9
        assert read(model, obj, 7) == at.to_bytes(4, 'big')

    def test_the_pointer_widths_of_the_mask_file_are_used(self):
        model = device()

        assert model.pointer_widths == _pointer_widths(execution().source()[0])
        assert read(model, 2, 7) == ASSOCIATION_AT.to_bytes(model.pointer_widths.get(2, 4), 'big')

    @pytest.mark.parametrize('address', [0xB6E9, 0xB6E9 + 4])
    def test_only_the_three_status_bytes_are_load_states(self, address):
        model = device()
        model.memory.memory[address] = 0x77

        assert model.execute({'service': 'MemoryRead', 'address': address, 'count': 1}) == b'\x77'

    def test_a_two_byte_table_pointer(self):
        model = device()
        model.pointer_widths = {1: 2}

        assert described(model, 1, 7)[3] == 4
        assert read(model, 1, 7) == ADDRESS_AT.to_bytes(2, 'big')
        assert read(model, 2, 7) == ASSOCIATION_AT.to_bytes(4, 'big')

    @pytest.mark.parametrize(('obj', 'pid'), [
        (3, 7), (0, 7), (1, 27), (4, 5), (1, 71), (1, 78), (1, 14), (1, 56), (2, 13), (3, 14)])
    def test_an_unknown_property_is_refused_with_the_absent_text(self, obj, pid):
        model = device()

        with refused() as caught:
            described(model, obj, pid)

        assert caught.value.args[0].source == 'Unknown model property description'

    def test_reading_an_unknown_property_is_refused(self):
        with refused() as caught:
            read(device(), 4, 50)

        assert caught.value.args[0].source == 'Unknown model property'

    def test_without_a_hardware_type_pid_78_is_unknown(self):
        model = device()
        model.hardware = None

        with refused():
            described(model, 0, 78)

    def test_a_loading_state_shows_in_pid_5(self):
        model = device()
        model.states[1] = 2

        assert read(model, 1, 5) == b'\x02'

    def test_only_the_property_load_controls_are_writable(self):
        model = device(PROPERTY_MASK)

        assert described(model, 1, 5)[3] == 0x80
        assert described(model, 1, 1)[3] == 4
        assert described(model, 3, 27)[3] == 24

    def test_memory_load_controls_are_not_writable(self):
        assert described(device(), 1, 5)[3] == 0

    def test_a_description_count_beyond_one_byte(self):
        model = device()
        model.captured_properties[(4, 50)] = (2, 1, 300, bytes(300))

        assert described(model, 4, 50) == bytes([4, 50, 1, 2, 1, 44, 0xff])


class TestCapturedPropertyReads:
    def model(self):
        model = device()
        model.captured_properties[(4, 50)] = (4, 2, 3, bytes.fromhex('000100020003'))
        return model

    @pytest.mark.parametrize(('start', 'count', 'data'), [
        (0, 1, '0003'), (1, 1, '0001'), (3, 1, '0003'), (1, 3, '000100020003'), (2, 2, '00020003')])
    def test_reads_inside_the_extent(self, start, count, data):
        assert read(self.model(), 4, 50, start, count) == bytes.fromhex(data)

    @pytest.mark.parametrize(('start', 'count'), [(0, 0), (0, 2), (1, 0), (1, 4), (3, 2), (4, 1)])
    def test_reads_outside_the_extent_are_refused(self, start, count):
        with pytest.raises(SimulationError):
            read(self.model(), 4, 50, start, count)

    def test_the_description_of_a_captured_property(self):
        assert described(self.model(), 4, 50) == bytes([4, 50, 1, 4, 0, 3, 0xff])


def control_write(model, data):
    return model.execute({'service': 'MemoryWrite', 'address': 0x104, 'count': len(data), 'data': data})


def state_byte(model, kind, count=1):
    return model.execute({'service': 'MemoryRead', 'address': 0xB6E9 + kind, 'count': count})


def event(kind, command, segment=0):
    return bytes([kind * 16 + command, segment]) + bytes(9)


class TestMemoryLoadControls:
    @pytest.mark.parametrize('kind', [1, 2, 3])
    def test_unload_load_segment_and_completion(self, kind):
        model = device()
        model.mcbs = {}

        states = []
        for command, segment_ in ((4, 0), (1, 0), (3, 5), (2, 0)):
            assert control_write(model, event(kind, command, segment_)) == b''
            states.append(state_byte(model, kind))

        assert states == [b'\x00', b'\x02', b'\x02', b'\x01']

    def test_each_status_byte_belongs_to_its_machine(self):
        model = device()
        model.states.update({1: 0, 2: 2, 3: 1})

        assert [state_byte(model, n) for n in (1, 2, 3)] == [b'\x00', b'\x02', b'\x01']

    def test_a_state_read_of_more_than_one_byte_is_refused(self):
        with pytest.raises(SimulationError):
            state_byte(device(), 1, 2)

    @pytest.mark.parametrize(('state', 'command', 'segment_'), [
        (1, 1, 0), (2, 1, 0), (0, 3, 0), (1, 3, 0), (2, 3, 6), (0, 2, 0), (1, 2, 0)])
    def test_a_command_in_the_wrong_state_is_refused(self, state, command, segment_):
        model = device()
        model.states[1] = state

        with pytest.raises(SimulationError):
            control_write(model, event(1, command, segment_))

    def test_an_unknown_command_is_refused(self):
        with refused() as caught:
            control_write(device(), event(1, 5))

        assert caught.value.args[0].source == 'Unsupported System7 command'

    def test_an_unknown_machine_is_refused(self):
        with pytest.raises(SimulationError):
            control_write(device(), event(4, 4))

    @pytest.mark.parametrize('data', [event(1, 4)[:10], event(1, 4) + b'\x00', b'\x14\x00\x01' + bytes(8)],
                             ids=safe_id)
    def test_a_control_block_of_another_form_is_refused(self, data):
        with pytest.raises(SimulationError):
            control_write(device(), data)

    @pytest.mark.parametrize('service', ['LoadEvent', 'WriteProperty'])
    def test_pid_5_is_refused_for_memory_controls(self, service):
        with pytest.raises(SimulationError) as caught:
            device().execute({'service': service, 'object_index': 1, 'property_id': 5, 'data': event(1, 4)[:10]})

        assert translated(caught.value.args[0])


class TestPropertyLoadControls:
    def write(self, model, service='LoadEvent', obj=1, pid=5, data=bytes([4]) + bytes(9)):
        return model.execute({'service': service, 'object_index': obj, 'property_id': pid, 'data': data})

    @pytest.mark.parametrize('service', ['LoadEvent', 'WriteProperty'])
    def test_an_event_changes_the_state_and_returns_it(self, service):
        model = device(PROPERTY_MASK)

        assert self.write(model, service, obj=2) == b'\x00'
        assert model.states == {1: 1, 2: 0, 3: 1}
        assert self.write(model, service, obj=2, data=bytes([1]) + bytes(9)) == b'\x02'

    @pytest.mark.parametrize(('pid', 'length'), [(6, 10), (5, 9), (5, 11)])
    def test_another_property_write_is_refused(self, pid, length):
        with pytest.raises(SimulationError):
            self.write(device(PROPERTY_MASK), pid=pid, data=bytes([4]) + bytes(length - 1))

    def test_the_segment_number_of_the_event_is_checked(self):
        model = device(PROPERTY_MASK)
        model.states[1] = 2

        assert self.write(model, data=bytes([3, 5]) + bytes(8)) == b'\x02'
        with pytest.raises(SimulationError):
            self.write(model, data=bytes([3, 6]) + bytes(8))


class TestCompletion:
    def completed(self, change=None, kind=3):
        model = device()
        model.states[kind] = 2
        if change:
            change(model)
        control_write(model, event(kind, 2))
        return model

    def test_the_device_computes_the_crc_of_each_allocation(self):
        def write(model):
            model.memory.memory[PARAMETERS_AT] = 0x99

        model = self.completed(write)

        first = bytes([0x99]) + memory(PARAMETERS_AT, 22)[1:]
        assert model.mcbs[3] == mcb(first) + mcb(memory(OBJECTS_AT, 16))

    def test_control_and_access_bytes_of_the_record_stay(self):
        def mark(model):
            record = bytearray(model.mcbs[3])
            record[4:6], record[12:14] = b'\x01\x02', b'\x03\x04'
            model.mcbs[3] = bytes(record)

        model = self.completed(mark)

        assert model.mcbs[3][4:6] == b'\x01\x02' and model.mcbs[3][12:14] == b'\x03\x04'

    def test_allocations_without_the_checksum_flag_do_not_count(self):
        def add(model):
            model.image['bound_load_plan']['operations'] += [
                {'operation': 'LdCtrlAbsSegment',
                 'attributes': {'LsmIdx': '3', 'SegFlags': '0', 'Address': '0', 'Size': '1'}},
                {'operation': 'LdCtrlAbsSegment',
                 'attributes': {'LsmIdx': '2', 'SegFlags': '128', 'Address': '0', 'Size': '1'}},
                {'operation': 'LdCtrlTaskSegment',
                 'attributes': {'LsmIdx': '3', 'SegFlags': '128', 'Address': '0', 'Size': '1'}},
                {'operation': 'LdCtrlAbsSegment', 'attributes': {'SegFlags': '128', 'Address': '0', 'Size': '1'}}]

        assert len(self.completed(add).mcbs[3]) == 16

    def test_a_record_count_that_differs_from_the_allocations_is_refused(self):
        def shorten(model):
            model.mcbs[3] = model.mcbs[3][:8]

        with pytest.raises(SimulationError):
            self.completed(shorten)

    def test_a_record_of_another_size_is_refused(self):
        def resize(model):
            model.mcbs[3] = b'\x00\x00\x00\x17' + model.mcbs[3][4:]

        with pytest.raises(SimulationError):
            self.completed(resize)

    def test_a_machine_without_mcb_just_completes(self):
        model = self.completed(kind=1)

        assert model.states[1] == 1 and list(model.mcbs) == [3]


def write(model, address, data):
    return model.execute({'service': 'MemoryWrite', 'address': address, 'count': len(data), 'data': data})


def read_memory(model, address, count):
    return model.execute({'service': 'MemoryRead', 'address': address, 'count': count})


class TestPayload:
    def loading(self, *kinds):
        model = device()
        for kind in kinds:
            model.states[kind] = 2
        return model

    @pytest.mark.parametrize(('address', 'data', 'kind'), [
        (ADDRESS_AT, bytes(16), 1), (ADDRESS_AT + 15, b'\x07', 1), (ASSOCIATION_AT + 2, b'\x01\x02', 2),
        (PARAMETERS_AT, bytes(22), 3), (OBJECTS_AT, b'\x05', 3)], ids=safe_id)
    def test_a_write_inside_the_allocation_of_a_loading_machine_is_kept(self, address, data, kind):
        model = self.loading(kind)

        assert write(model, address, data) == b''
        assert read_memory(model, address, len(data)) == data

    @pytest.mark.parametrize(('address', 'count'), [
        (ADDRESS_AT - 1, 1), (ADDRESS_AT + 16, 1), (ADDRESS_AT + 15, 2), (ADDRESS_AT - 1, 2), (PARAMETERS_AT, 23),
        (0x2000, 1)])
    def test_a_write_outside_every_allocation_is_refused(self, address, count):
        with pytest.raises(SimulationError):
            write(self.loading(1, 2, 3), address, bytes(count))

    def test_a_write_while_the_owner_is_not_loading_is_refused(self):
        with pytest.raises(SimulationError):
            write(self.loading(2), ADDRESS_AT, b'\x00')

    def test_a_memory_read_returns_the_captured_bytes(self):
        assert read_memory(device(), ASSOCIATION_AT, 5) == ASSOCIATION_TABLE

    def test_a_mask_resource_is_read_whole(self):
        model = device()
        model.resources = {0x9000: b'\x01\x02'}

        assert read_memory(model, 0x9000, 2) == b'\x01\x02'
        with pytest.raises(SimulationError):
            read_memory(model, 0x9000, 1)

    def test_an_unknown_service_is_refused(self):
        with refused() as caught:
            device().execute({'service': 'Authorize', 'address': 0})

        assert caught.value.args[0].source == 'Unsupported System7 service'

    def test_the_lsm_of_an_image_is_the_device_object_of_the_same_number(self):
        assert device()._lsm_object(3) == 3


class TestReader:
    def request(self, payload, model=None):
        async def run():
            async with (model or device(connect=False)).connection(ADDRESS) as reader:
                return await reader.request(payload)
        return asyncio.run(run()).payload

    def test_the_connection_opens_and_closes_the_peer(self):
        model = device(connect=False)

        async def run():
            async with model.connection(ADDRESS):
                return model.connected

        assert asyncio.run(run()) is True and model.connected is False

    def test_the_connection_closes_after_an_error(self):
        model = device(connect=False)

        async def run():
            async with model.connection(ADDRESS):
                raise KeyError('x')

        with pytest.raises(KeyError):
            asyncio.run(run())
        assert model.connected is False

    def test_another_address_is_refused(self):
        async def run():
            async with device(connect=False).connection('1.1.6'):
                pass

        with pytest.raises(SimulationError):
            asyncio.run(run())

    def test_the_descriptor(self):
        reply = self.request(apci.DeviceDescriptorRead(descriptor=0))

        assert (reply.descriptor, reply.value) == (0, 0x0705)

    def test_memory(self):
        reply = self.request(apci.MemoryRead(address=ADDRESS_AT, count=3))

        assert (reply.address, reply.data) == (ADDRESS_AT, ADDRESS_TABLE[:3])

    def test_a_property_description(self):
        reply = self.request(apci.PropertyDescriptionRead(object_index=3, property_id=27, property_index=0))

        assert (reply.object_index, reply.property_id, reply.type_, reply.max_count) == (3, 27, 24, 2)

    def test_a_description_count_beyond_one_byte(self):
        model = device(connect=False)
        model.captured_properties[(4, 50)] = (2, 1, 300, bytes(300))

        reply = self.request(apci.PropertyDescriptionRead(object_index=4, property_id=50, property_index=0), model)

        assert reply.max_count == 300

    def test_a_property_value(self):
        reply = self.request(apci.PropertyValueRead(object_index=0, property_id=71, start_index=2, count=2))

        assert (reply.data, reply.count) == (bytes.fromhex('00010002'), 2)

    def test_an_absent_property_is_a_management_connection_error(self):
        with pytest.raises(ManagementConnectionError):
            self.request(apci.PropertyDescriptionRead(object_index=4, property_id=50, property_index=0))

    def test_another_refusal_of_a_description_stays(self, monkeypatch):
        def fail(self, request):
            if request['service'] == 'Description':
                raise ValueError('other')
            return b''

        model = device(connect=False)
        monkeypatch.setattr(System7Device, 'execute', fail)

        with pytest.raises(ValueError, match='other'):
            self.request(apci.PropertyDescriptionRead(object_index=4, property_id=50, property_index=0), model)

    def test_a_write_payload_is_refused(self):
        with refused() as caught:
            self.request(apci.MemoryWrite(address=1, data=b'\x00'))

        assert caught.value.args[0].source == 'Only read payloads accepted by System7 capture bridge'


class TestPropertyModeMemoryAt0104:
    def test_a_payload_write_at_0104_is_no_control_block_for_property_controls(self):
        model = device(PROPERTY_MASK)
        model.states[3] = 2

        assert write(model, 0x104, b'\x00\x07') == b''


class TestCemiLink:
    def test_only_the_local_device_is_accepted(self):
        with pytest.raises(SimulationError):
            System7CemiLink(SimpleNamespace(mask_version=1805))

    def test_the_link_keeps_the_model(self):
        model = device(connect=False)

        link = System7CemiLink(model)

        assert link.model is model and link.device.mask_version == 0x0705
        assert link.device.capacity == system7.wire.APDUCapacity()

    def test_a_restart_of_the_peer_is_the_restart_of_the_model(self):
        model = device()
        link = System7CemiLink(model)

        asyncio.run(link.device.exchange({'service': 'RestartModel'}))

        assert model.connected is False

    def test_another_request_passes_unchanged(self):
        link = System7CemiLink(device(connect=False))

        response = asyncio.run(link.device.exchange({'service': 'Connect'}))

        assert response == {'service': 'Connect', 'data': b''} and link.model.connected

    def test_closing_the_peer_disconnects_the_model(self):
        model = device()

        System7CemiLink(model).device.close_connection()

        assert model.connected is False
