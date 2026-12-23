"""The local System 2 (BCU2) rehearsal: property load machines, direct writes of the mask procedure and coupled LSMs.

Every archive is synthetic (`system7_data`). The bundled mask file 0025 has no management styles, so a fixture gives
it the ETS form (`styled_definition`). Nothing here reaches a bus.
"""
import asyncio
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from configuration.conftest import NS, refused
from configuration.image_snapshots import ref
from knxplain.configuration import decoding
from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.products import application
from knxplain.simulation import system2
from knxplain.simulation.adapter.system2 import System2Adapter
from knxplain.simulation.system2 import (System2Device, System2Execution, _pointer, coupled_lsms, direct_writes,
                                         lsm_pointers, procedure_writes, remote_resource, span_inside,
                                         writable_segments, zero_uncaptured)
from simulation.system7_data import styled_definition, system2_archive, system7_archive


@pytest.fixture(autouse=True)
def ets_mask_file(monkeypatch):
    decoding._CACHE.clear()
    monkeypatch.setattr(application, 'bundled_mask_definition',
                        styled_definition(application.bundled_mask_definition))


def execution(parameters=()):
    return System2Execution(system2_archive(), parameters)


def device(*, connect=True):
    model = System2Device(execution())
    if connect:
        model.execute({'service': 'Connect'})
    return model


def write(model, address, data):
    return model.execute({'service': 'MemoryWrite', 'address': address, 'count': len(data), 'data': data})


def node(name, *children, **attributes):
    element = ElementTree.Element(f'{{{NS}}}{name}', {key: str(value) for key, value in attributes.items()})
    element.extend(children)
    return element


def resource(name, *, access='remote local2', style=None, space='SystemProperty', ref_=1, pid=7, start=0,
             length=2, flavour=None, location=True):
    children = [node('Location', AddressSpace=space, InterfaceObjectRef=ref_, PropertyID=pid,
                     StartAddress=start)] if location else []
    children.append(node('ResourceType', Length=length, **({'Flavour': flavour} if flavour else {})))
    return node('Resource', *children, Name=name, Access=access, **({'MgmtStyle': style} if style else {}))


def mask_app(*resources, segments=()):
    configuration = node('HawkConfigurationData', node('Resources', *resources), node('MemorySegments', *segments))
    return SimpleNamespace(mask_definition=node('MaskVersion', configuration))


class TestRemoteResource:
    def test_the_one_remote_resource_of_the_name(self):
        wanted = resource('A')

        assert remote_resource(mask_app(wanted, resource('B')), 'A') is wanted

    def test_resources_without_remote_access_do_not_count(self):
        wanted = resource('A')

        app = mask_app(resource('A', access='local1'), wanted, node('Resource', Name='A'))

        assert remote_resource(app, 'A') is wanted

    def test_two_or_none_give_nothing(self):
        assert remote_resource(mask_app(resource('A'), resource('A')), 'A') is None
        assert remote_resource(mask_app(resource('B')), 'A') is None

    def test_a_style_selects_between_two_of_one_name(self):
        simple, lsm = resource('A', style='simple'), resource('A', style='lsm')

        assert remote_resource(mask_app(simple, lsm), 'A', 'lsm') is lsm
        assert remote_resource(mask_app(simple, lsm), 'A', 'simple') is simple

    def test_a_mask_without_configuration_has_no_resource(self):
        app = SimpleNamespace(mask_definition=node('MaskVersion'))

        assert remote_resource(app, 'A') is None


def lsm_controls(**changes):
    names = {'GroupAddressTableLoadControl': 4, 'GroupAssociationTableLoadControl': 5, 'ApplicationLoadControl': 6}
    return [resource(name, style='lsm', ref_=index, pid=5, **changes.get(name, {})) for name, index in names.items()]


class TestCoupledLsms:
    def test_the_application_completes_both_table_machines(self):
        assert coupled_lsms(mask_app(*lsm_controls())) == {6: (4, 5)}

    @pytest.mark.parametrize('name', [
        'GroupAddressTableLoadControl', 'GroupAssociationTableLoadControl', 'ApplicationLoadControl'])
    @pytest.mark.parametrize('change', [{'location': False}, {'space': 'StandardMemory'}, {'style': 'simple'}],
                             ids=['no-location', 'memory', 'simple-style'])
    def test_each_control_must_be_a_property_of_the_lsm_style(self, name, change):
        resources = [r for r in lsm_controls() if r.get('Name') != name]
        arguments = {'style': 'lsm', 'ref_': 1, 'pid': 5, **change}
        resources.append(resource(name, **arguments))

        with refused() as caught:
            coupled_lsms(mask_app(*resources))

        assert caught.value.args[0].source == 'BCU2 load control {name} is missing in the mask file.'

    def test_a_missing_control_is_refused(self):
        with refused():
            coupled_lsms(mask_app(*lsm_controls()[:2]))


def segment(start, length, *, space='StandardMemory', write='Configuration', location=True, rights=True):
    children = []
    if location:
        children.append(node('Location', AddressSpace=space, StartAddress=start))
    if rights:
        children.append(node('AccessRights', Read='Configuration', Write=write))
    return node('MemorySegment', *children, Length=length)


class TestWritableSegments:
    def test_start_and_length_of_the_configuration_segments_in_standard_memory(self):
        app = mask_app(segments=(segment(256, 8), segment(512, 4)))

        assert writable_segments(app) == [(256, 8), (512, 4)]

    @pytest.mark.parametrize('change', [
        {'location': False}, {'rights': False}, {'space': 'UserMemory'}, {'write': 'Runtime'}],
        ids=['no-location', 'no-rights', 'other-space', 'other-rights'])
    def test_other_segments_are_not_writable(self, change):
        app = mask_app(segments=(segment(100, 1, **change), segment(256, 8)))

        assert writable_segments(app) == [(256, 8)]


class TestZeroUncaptured:
    def test_every_missing_byte_of_each_segment_becomes_zero(self):
        memory = {11: 7}

        zero_uncaptured(memory, [(10, 3), (20, 1)])

        assert memory == {10: 0, 11: 7, 12: 0, 20: 0}


def write_operation(address, size, **more):
    return {'operation': 'LdCtrlWriteMem', 'attributes': {'Address': str(address), 'Size': str(size)}, **more}


class TestProcedureWrites:
    def test_the_ranges_and_inline_bytes_in_order(self):
        operations = [write_operation(10, 2), {'operation': 'LdCtrlWriteProp', 'attributes': {}},
                      write_operation(30, 1, inline_data_hex='ff')]

        assert procedure_writes(operations) == [(10, 12, None), (30, 31, b'\xff')]

    def test_the_prepared_attributes_win(self):
        operation = write_operation(10, 2, prepared_attributes={'Address': '40', 'Size': '3'})

        assert procedure_writes([operation]) == [(40, 43, None)]


def completed(lsm):
    return {'operation': 'LdCtrlLoadCompleted', 'attributes': {'LsmIdx': str(lsm)}}


class TestDirectWrites:
    def plan(self, *operations):
        return {'operations': [dict(o, index=i) for i, o in enumerate(operations)]}

    def test_only_the_writes_after_the_completion_of_the_application(self):
        plan = self.plan(write_operation(1, 1), completed(3), write_operation(2, 1), completed(1),
                         write_operation(3, 1))

        assert direct_writes(plan, 3) == [(2, 3), (3, 4)]

    def test_the_last_completion_counts(self):
        plan = self.plan(completed(3), write_operation(2, 1), completed(3), write_operation(3, 1))

        assert direct_writes(plan, 3) == [(3, 4)]

    def test_without_completion_of_the_application_there_is_none(self):
        plan = self.plan(completed(1), write_operation(2, 1), {'operation': 'LdCtrlLoad', 'attributes': {}})

        assert direct_writes(plan, 3) == []


class TestSpanInside:
    @pytest.mark.parametrize(('span', 'inside'), [
        ((10, 20), True), ((10, 11), True), ((19, 20), True), ((9, 20), False), ((10, 21), False), ((9, 11), False),
        ((30, 31), True), ((20, 30), False)])
    def test_the_span_must_lie_in_one_range(self, span, inside):
        assert span_inside(span, [(10, 20), (30, 40)]) is inside


class TestPointer:
    def reader(self, **options):
        return _pointer(resource('P', **options))

    def test_a_constant_pointer_is_its_start_address(self):
        assert self.reader(space='Constant', start=278)({}) == 278

    def test_a_pointer_byte_counts_from_0x100(self):
        read = self.reader(space='StandardMemory', start=273, flavour='Ptr_StandardMemory100')

        assert read({273: 0x50}) == 0x150

    @pytest.mark.parametrize(('space', 'flavour'), [
        ('StandardMemory', 'Ptr_StandardMemory'), ('SystemProperty', 'Ptr_StandardMemory100')])
    def test_other_pointers_have_no_reader(self, space, flavour):
        assert self.reader(space=space, flavour=flavour, start=1) is None


def lsm_pointer(name='P', **options):
    return resource(name, style='lsm', **options)


def simple_pointer(name='P', start=278):
    return resource(name, style='simple', space='Constant', start=start)


class TestLsmPointers:
    def test_width_and_reader_of_the_simple_resource_of_the_same_name(self):
        app = mask_app(lsm_pointer(ref_=2, length=2), simple_pointer())

        ((ref_, (width, reader)),) = lsm_pointers(app).items()

        assert (ref_, width, reader({})) == (2, 2, 278)

    @pytest.mark.parametrize('change', [
        {'location': False}, {'space': 'StandardMemory'}, {'pid': 6}, {'access': 'local2'}],
        ids=['no-location', 'memory', 'other-pid', 'not-remote'])
    def test_other_resources_give_no_pointer(self, change):
        app = mask_app(lsm_pointer('Q', **change), simple_pointer('Q'), lsm_pointer(ref_=2), simple_pointer())

        assert list(lsm_pointers(app)) == [2]

    def test_a_resource_without_access_is_no_pointer(self):
        silent = lsm_pointer('Q')
        del silent.attrib['Access']

        assert list(lsm_pointers(mask_app(silent, simple_pointer('Q'), lsm_pointer(ref_=2), simple_pointer()))) == [2]

    def test_a_resource_without_the_lsm_style_is_no_pointer(self):
        app = mask_app(resource('P', ref_=1), simple_pointer())

        assert lsm_pointers(app) == {}

    def test_without_a_simple_resource_or_reader_there_is_no_pointer(self):
        app = mask_app(lsm_pointer('A', ref_=1), lsm_pointer('B', ref_=2),
                       resource('B', style='simple', space='SystemProperty'), lsm_pointer(ref_=3), simple_pointer())

        assert list(lsm_pointers(app)) == [3]

    def test_a_mask_without_configuration_has_no_pointer(self):
        assert lsm_pointers(SimpleNamespace(mask_definition=node('MaskVersion'))) == {}


class TestExecution:
    def test_the_family_settings(self):
        context = execution()

        assert context.MODEL == 'Bcu2'
        assert context.SNAPSHOT_KINDS == ('segments', 'table_segments', 'procedure_segments')
        assert context.native_profile_kind == 'bcu2_property_lsms'
        assert context.memory_mapped is False and context.device_control is True

    def test_the_application_machine_completes_the_tables(self):
        assert execution().coupled_lsms == {3: (1, 2)}

    def test_the_local_types(self):
        assert execution().local_types() == (System2Device, (System2Adapter,))

    def test_an_archive_of_another_model_is_refused(self):
        with pytest.raises(ValueError):
            System2Execution(system7_archive()).source()

    def test_the_whole_download_succeeds_and_changes_the_parameter(self):
        context = execution(((ref('byte'), '42'),))
        model = System2Device(context)
        engine = DownloadWorkflow(context.candidate(), System2Adapter(model), .25, contract=context.contract(),
                                  archive_context=context)

        report = asyncio.run(engine.run())

        assert report['success'], report.get('error')
        assert model.memory.memory[0x100] == 42 and model.states == {1: 1, 2: 1, 3: 1}


class TestAdapter:
    def test_only_the_local_model_is_accepted(self):
        with pytest.raises(SimulationError):
            System2Adapter(SimpleNamespace())

    def test_the_adapter_holds_the_device(self):
        model = device(connect=False)

        assert System2Adapter(model).device is model


class TestDeviceStart:
    def test_the_mask_eeprom_is_complete(self):
        model = device(connect=False)

        assert model.segments == [(0x100, 880)]
        assert model.memory.memory[0x100] == 10 and model.memory.memory[0x46f] == 0
        assert 0x470 not in model.memory.memory

    def test_pointers_machines_and_direct_writes(self):
        model = device(connect=False)

        assert sorted(model.pointers) == [1, 2] and model.coupled == {3: (1, 2)} and model.application == 3
        assert model.direct_writes == [(0x116, 0x11d), (0x150, 0x155)]


def read_pointer(model, obj, pid=7):
    return model.execute({'service': 'ReadProperty', 'object_index': obj, 'property_id': pid, 'start_index': 1,
                          'count': 1})


class TestPointerProperty:
    def test_pid_7_follows_the_memory(self):
        model = device()

        assert read_pointer(model, 1) == b'\x01\x16' and read_pointer(model, 2) == b'\x01\x50'
        model.memory.memory[0x111] = 0x60
        assert read_pointer(model, 2) == b'\x01\x60'

    def test_the_description_names_a_two_byte_pointer(self):
        description = device().execute({'service': 'Description', 'object_index': 2, 'property_id': 7})

        assert description == bytes([2, 7, 1, 4, 0, 1, 0xff])

    def test_a_four_byte_pointer(self):
        model = device()
        model.pointers[1] = (4, lambda memory: 0x116)

        assert model._standard(1, 7) == (9, 4, b'\x00\x00\x01\x16')

    def test_other_properties_come_from_the_system_7_model(self):
        model = device()

        assert read_pointer(model, 1, 1) == b'\x00\x01'
        assert model._standard(3, 7) is None


class TestCoupledCompletion:
    def command(self, model, obj, command):
        return model.execute({'service': 'LoadEvent', 'object_index': obj, 'property_id': 5,
                              'data': bytes([command]) + bytes(9)})

    def prepared(self, **states):
        model = device()
        model.states.update({1: 0, 2: 0, 3: 2})
        model.states.update({int(k[1:]): v for k, v in states.items()})
        return model

    def test_completion_of_the_application_loads_the_unloaded_tables(self):
        model = self.prepared()

        self.command(model, 3, 2)

        assert model.states == {1: 1, 2: 1, 3: 1}

    def test_a_table_that_is_loading_stays(self):
        model = self.prepared(s1=2)

        self.command(model, 3, 2)

        assert model.states == {1: 2, 2: 1, 3: 1}

    def test_completion_of_a_table_couples_nothing(self):
        model = self.prepared(s1=2)

        self.command(model, 1, 2)

        assert model.states == {1: 1, 2: 0, 3: 2}

    @pytest.mark.parametrize('command', [1, 4])
    def test_other_commands_couple_nothing(self, command):
        model = self.prepared(s3=0)

        self.command(model, 3, command)

        assert model.states[1] == 0 and model.states[2] == 0

    def test_a_segment_event_of_a_loaded_application_couples_nothing(self):
        model = self.prepared()

        self.command(model, 3, 3)

        assert model.states == {1: 0, 2: 0, 3: 2}


class TestWrites:
    def refused_write(self, model, address, data):
        with pytest.raises(SimulationError) as caught:
            write(model, address, data)
        assert caught.value.args[0].source == 'BCU2 write access outside the mask procedure after load completion'

    def test_a_direct_write_after_completion_is_kept(self):
        model = device()

        assert write(model, 0x150, b'\x01\x02') == b''
        assert [model.memory.memory[0x150], model.memory.memory[0x151]] == [1, 2]

    @pytest.mark.parametrize(('address', 'length'), [(0x116, 7), (0x11c, 1), (0x154, 1)])
    def test_the_whole_direct_range_is_writable(self, address, length):
        assert write(device(), address, bytes(length)) == b''

    @pytest.mark.parametrize(('address', 'length'), [(0x14f, 1), (0x154, 2), (0x300, 1), (0x110, 1)])
    def test_outside_every_direct_range_is_refused(self, address, length):
        model = device()
        model.image['bound_load_plan'] = {**model.image['bound_load_plan'], 'absolute_transfers': []}

        self.refused_write(model, address, bytes(length))

    @pytest.mark.parametrize('state', [0, 2])
    def test_the_application_must_be_loaded(self, state):
        model = device()
        model.states[3] = state
        model.image['bound_load_plan'] = {**model.image['bound_load_plan'], 'absolute_transfers': []}

        self.refused_write(model, 0x150, b'\x00')

    def test_a_direct_range_outside_the_mask_segments_is_refused(self):
        model = device()
        model.segments = [(0x100, 4)]

        self.refused_write(model, 0x150, b'\x00')

    def test_a_segment_ends_after_its_length(self):
        model = device()
        model.segments = [(0x150, 2)]

        assert write(model, 0x150, b'\x00\x00') == b''
        self.refused_write(model, 0x151, b'\x00\x00')

    def test_a_transfer_keeps_the_rule_of_its_loading_machine(self):
        model = device()
        model.states[3] = 2

        assert write(model, 0x100, b'\x05') == b''

        model.states[3] = 1
        with pytest.raises(SimulationError) as caught:
            write(model, 0x100, b'\x05')
        assert caught.value.args[0] == 'System7 payload outside loaded allocation'

    def test_a_memory_read_is_not_restricted(self):
        model = device()
        model.states[3] = 0

        assert model.execute({'service': 'MemoryRead', 'address': 0x150, 'count': 1}) == b'\x02'

    def test_a_direct_write_at_0104_is_no_control_block(self):
        model = device()
        model.direct_writes = [(0x104, 0x106)]
        model.image['bound_load_plan'] = {**model.image['bound_load_plan'], 'absolute_transfers': []}

        assert write(model, 0x104, b'\x00\x07') == b''


class TestInTransfer:
    """Whether a write touches an absolute transfer of the plan; the transfer of this model is 0x100..0x116."""

    @pytest.mark.parametrize(('address', 'count', 'touches'), [
        (0x100, 1, True), (0x115, 1, True), (0x116, 1, False), (0xff, 1, False), (0xff, 2, True),
        (0x120, 4, False)])
    def test_overlap(self, address, count, touches):
        assert device(connect=False)._in_transfer({'address': address, 'count': count}) is touches
