"""The local System 1 (BCU1) rehearsal: no load machines, the mask procedure owns the writes.

Every archive is synthetic (`system7_data`). Nothing here reaches a bus.
"""
import asyncio
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from configuration.conftest import refused, translated
from configuration.image_snapshots import ref
from knxplain.configuration import decoding
from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.simulation import system1
from knxplain.simulation.adapter.system1 import System1Adapter
from knxplain.simulation.system1 import System1Device, System1Execution, outside, run_status
from simulation.system7_data import system1_archive, system7_archive


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


def execution(parameters=(), **options):
    return System1Execution(system1_archive(**options), parameters)


def device(context=None):
    model = System1Device(context or execution())
    model.execute({'service': 'Connect'})
    return model


def write(model, address, data):
    return model.execute({'service': 'MemoryWrite', 'address': address, 'count': len(data), 'data': data})


def read(model, address, count):
    return model.execute({'service': 'MemoryRead', 'address': address, 'count': count})


class TestOutside:
    def test_the_refusal_text_is_translated(self):
        assert translated(outside())


class TestExecution:
    def test_the_family_settings(self):
        context = execution()

        assert context.MODEL == 'Bcu1'
        assert context.SNAPSHOT_KINDS == ('segments', 'table_segments', 'procedure_segments')
        assert context.memory_mapped is False and context.device_control is False
        assert context.native_profile_kind == 'bcu1_memory'

    def test_the_contract_has_no_machines_and_no_properties(self):
        context = execution()

        assert context.contract() == {'types': {}, 'lsms': [], 'properties': {},
                                      'master_data_sha256': context.source()[0].master_data_sha256}

    def test_there_are_no_interface_objects_to_discover(self):
        assert asyncio.run(execution().discover_objects(None)) == {}

    def test_the_local_types(self):
        assert execution().local_types() == (System1Device, (System1Adapter,))

    def test_a_mask_with_load_controls_is_refused(self, monkeypatch):
        monkeypatch.setattr(system1, 'load_controls', lambda app: ['ApplicationLoadControl'])

        with refused() as caught:
            execution().source()

        assert caught.value.args[0].source == 'System 1 expects a mask without load state machines.'

    def test_an_archive_of_another_model_is_refused(self):
        with pytest.raises(ValueError):
            System1Execution(system7_archive()).source()

    def download(self, context):
        model = System1Device(context)
        engine = DownloadWorkflow(context.candidate(), System1Adapter(model), .25, contract=context.contract(),
                                  archive_context=context)
        return model, asyncio.run(engine.run())

    def test_the_whole_download_succeeds_and_changes_the_parameter(self):
        model, report = self.download(execution(parameters=((ref('byte'), '42'),)))

        assert report['success'], report.get('error')
        assert model.memory.memory[0x100] == 42 and model.memory.memory[0x10d] == 0xff

    def test_a_parameter_in_the_application_id_block_is_downloaded(self):
        raw = system1_archive(names=('byte', 'word'))

        model, report = self.download(System1Execution(raw, ((ref('word'), '4660'),)))

        assert report['success'], report.get('error')
        assert [model.memory.memory[0x104], model.memory.memory[0x105]] == [0x12, 0x34]


class TestAdapter:
    @pytest.mark.parametrize('other', [lambda: object(), lambda: SimpleNamespace(execute=None)])
    def test_only_the_local_model_is_accepted(self, other):
        with pytest.raises(SimulationError):
            System1Adapter(other())

    def test_the_adapter_holds_the_device(self):
        model = System1Device(execution())

        assert System1Adapter(model).device is model


def resource_node(space='StandardMemory', start='96', location=True):
    """A mask resource with a Location child."""
    node = ElementTree.Element('Resource')
    if location:
        ElementTree.SubElement(node, 'Location', AddressSpace=space, StartAddress=start)
    return node


class TestRunStatus:
    def status(self, monkeypatch, node, evidence):
        monkeypatch.setattr(system1, 'remote_resource', lambda app, name: node)
        app = execution().source()[0]
        return run_status(app, {'application_state_evidence': evidence})

    def test_the_address_of_the_mask_resource_and_the_captured_byte(self):
        context = execution(run_status='31')
        app, original = context.source()

        assert run_status(app, original['source_snapshot']) == (96, 0x31)

    def evidence(self, **changes):
        return {'resource': 'ApplicationRunStatus', 'before': '30', 'after': '30', **changes}

    def test_a_resource_at_another_address(self, monkeypatch):
        assert self.status(monkeypatch, resource_node(start='7'), self.evidence(before='2001')) == (7, 0x20)

    @pytest.mark.parametrize(('node', 'evidence'), [
        (lambda: None, {'resource': 'ApplicationRunStatus', 'before': '30'}),
        (lambda: resource_node(location=False), {'resource': 'ApplicationRunStatus', 'before': '30'}),
        (lambda: resource_node(space='SystemProperty'), {'resource': 'ApplicationRunStatus', 'before': '30'}),
        (lambda: resource_node(), {'resource': 'ApplicationLoadStatus', 'before': '30'}),
        (lambda: resource_node(), {'before': '30'}),
        (lambda: resource_node(), None),
    ])
    def test_a_missing_resource_or_evidence_is_refused(self, monkeypatch, node, evidence):
        with refused(SimulationError) as caught:
            self.status(monkeypatch, node(), evidence)

        assert caught.value.args[0].source == 'BCU1 state resource is missing in the mask or the capture'


class TestDeviceStart:
    def test_there_are_no_machines(self):
        assert System1Device(execution()).states == {}

    def test_the_writable_segments_of_the_mask_file(self):
        assert System1Device(execution()).segments == [(0x100, 0x200)]

    def test_uncaptured_eeprom_bytes_start_as_zero(self, monkeypatch):
        monkeypatch.setattr(system1, 'writable_segments', lambda app: [(0x100, 2), (0x900, 3)])

        model = System1Device(execution())

        assert [model.memory.memory[a] for a in (0x900, 0x901, 0x902)] == [0, 0, 0]
        assert model.memory.memory[0x100] == 10 and 0x903 not in model.memory.memory

    def test_ram_the_procedure_clears_starts_as_zero(self):
        model = System1Device(execution())

        assert [model.memory.memory[206 + i] for i in range(18)] == [0] * 18
        assert 224 not in model.memory.memory

    def test_the_run_status_is_the_captured_byte(self):
        assert System1Device(execution(run_status='31')).memory.memory[96] == 0x31

    def test_the_image_and_inline_writes_of_the_procedure(self):
        model = System1Device(execution(parameters=((ref('byte'), '42'),)))

        assert model.image_writes == [(256, 257), (260, 269), (270, 278), (281, 511), (278, 279)]
        assert model.inline_writes == [(269, b'\x00'), (278, b'\x01'), (206, bytes(9)), (215, bytes(9)),
                                       (269, b'\xff')]
        assert model.image_bytes[0x100] == 42

    def test_the_mask_has_no_resources_and_no_property_controls(self):
        model = System1Device(execution())

        assert model.resources == {} and model.property_controls is False


class TestServices:
    @pytest.mark.parametrize('service', ['ReadProperty', 'Description', 'LoadEvent', 'WriteProperty'])
    def test_there_are_no_interface_objects(self, service):
        with pytest.raises(SimulationError) as caught:
            device().execute({'service': service, 'object_index': 0, 'property_id': 1})

        assert translated(caught.value.args[0]) and caught.value.args[0].source == 'BCU1 has no interface objects'

    def test_other_services_work_like_system_7(self):
        model = device()

        assert model.execute({'service': 'Identity'}) == bytes.fromhex('0012008300b00b')
        assert read(model, 0x100, 2) == b'\x0a\xfb'
        assert model.execute({'service': 'Restart'}) == b'' and model.connected is False


class TestOwnedWrites:
    def refused_write(self, address, data, context=None):
        model = device(context)
        before = dict(model.memory.memory)

        with pytest.raises(SimulationError) as caught:
            write(model, address, data)

        assert caught.value.args[0].source == 'BCU1 write access outside the mask procedure'
        assert model.memory.memory == before

    @pytest.mark.parametrize(('address', 'data'), [
        (0x100, b'\x0a'), (0x106, b'\x07\xd0'), (0x119, b'\x08'), (206, bytes(9)), (209, bytes(3)),
        (0x10d, b'\x00'), (0x10d, b'\xff'), (0x116, b'\x01'),
    ], ids=lambda value: str(value) if isinstance(value, int) else value.hex())
    def test_image_bytes_and_inline_bytes_are_accepted(self, address, data):
        model = device()

        assert write(model, address, data) == b''
        assert read(model, address, len(data)) == data

    @pytest.mark.parametrize(('address', 'data'), [
        (0x100, b'\x0b'),       # not the image byte
        (0x100, b'\x0a\xfb'),   # beyond the WriteMem range 256..257
        (0x101, b'\xfb'),       # outside every range
        (206, bytes(10)),       # longer than the InlineData
        (205, bytes(2)),        # starts before the InlineData
        (207, b'\x01'),         # other bytes than the InlineData
        (0x10d, b'\x01'),
        (0x500, b'\x00'),
    ], ids=lambda value: str(value) if isinstance(value, int) else value.hex())
    def test_other_writes_are_refused(self, address, data):
        self.refused_write(address, data)

    def test_an_image_write_outside_the_writable_segments_is_refused(self):
        model = device()
        model.segments = [(0x100, 0x106)]

        with pytest.raises(SimulationError):
            write(model, 0x106, b'\x07\xd0')

        assert write(model, 0x100, b'\x0a') == b''

    def test_a_range_byte_without_image_value_is_refused(self):
        model = device()
        del model.image_bytes[0x106]

        with pytest.raises(SimulationError):
            write(model, 0x106, b'\x07')

    def test_each_byte_of_a_write_replaces_the_memory_at_its_address(self):
        model = device()
        model.memory.memory.update({0x106: 0xaa, 0x107: 0xaa})

        write(model, 0x106, b'\x07\xd0')

        assert read(model, 0x106, 2) == b'\x07\xd0'

    def test_the_application_id_block_accepts_its_image_bytes(self):
        model = device()

        assert write(model, 0x105, b'\x00') == b''
        assert model.memory.memory[0x105] == 0
