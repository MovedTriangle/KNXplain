"""Regression cases for diagnostic callers left behind by the mask split."""
import asyncio
from contextlib import asynccontextmanager
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.telegram import apci

from knxplain.devices import reader
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.memory_tables import ByteTables
from knxplain.devices.table_data import RawTables
from knxplain.projects.dry_run import compute_device_dry_run
from devices.test_additional_mask_readers import Peer, WirePeer, Management, parameter_case, tables_ok


def diagnostic(name):
    path = Path(__file__).parents[2] / 'scripts' / 'diagnostics' / f'{name}.py'
    spec = importlib.util.spec_from_file_location(f'cleanup_{name}', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('descriptor', ['01000000000000000000', '01000001000000000000'])
def test_integer_system300_callers_resolve_live_descriptor(descriptor):
    _, peer = parameter_case(0x0300, descriptor)
    wire = WirePeer(0x0300, peer)
    version = asyncio.run(reader.read_program_version(wire, 0x0300))
    assert version.as_dict() == {'manufacturer': 1, 'number': 258, 'version': 3}
    assert isinstance(wire.sent[0], apci.PropertyValueRead) and wire.sent[0].property_id == 72
    tables_ok(asyncio.run(reader.read_raw_tables(wire, 0x0300)))


@pytest.mark.parametrize('mask', [0x0300, 0x0900])
def test_read_only_masks_are_refused_by_table_change_preview(mask):
    raw = ByteTables(b'\x02\x11\x01\x09\x01', b'\x01\x01\x04')
    result = compute_device_dry_run('1.1.1', 'Synthetic', mask, raw, [(8, '1/1/2')])
    assert result['status'] == 'refused' and result['reasons']


@pytest.mark.parametrize('mask', [0x0010, 0x0700, 0x17B0])
def test_masks_with_communication_tables_get_a_table_change_preview(mask):
    raw = (RawTables('property', b'\x09\x01', b'\0\1\0\4') if mask == 0x17B0 else
           ByteTables(b'\x02\x11\x01\x09\x01', b'\x01\x01\x04'))
    result = compute_device_dry_run('1.1.1', 'Synthetic', mask, raw, [(8, '1/1/2')])
    assert result['status'] == 'ok', result
    assert [8, '1/1/2'] in result['after']['links']


def test_format_diagnostic_reports_read_only_layout_without_crashing():
    raw = ByteTables(b'\x02\x11\x01\x09\x01', b'\x01\x01\x04')
    assert diagnostic('check_table_format').check(raw)


def offline_xknx(wire):
    @asynccontextmanager
    async def connect(**kwargs):
        yield SimpleNamespace(management=Management(wire))
    return connect


def test_dump_uses_family_byte_count_instead_of_old_two_byte_probe(monkeypatch, capsys):
    module = diagnostic('dump_tables')
    _, peer = parameter_case(0x0010, None)
    wire = WirePeer(0x0010, peer)
    monkeypatch.setattr(module, 'XKNX', offline_xknx(wire))
    asyncio.run(module.main(SimpleNamespace(ip='127.0.0.1', address='1.1.1')))
    assert '03 11 01 09 01 12 34' in capsys.readouterr().out
    assert ('memory', 278, 7) in peer.calls
    assert not any(c[0] == 'property' for c in peer.calls)


def test_dump_unknown_mask_does_not_probe_properties_or_memory(monkeypatch):
    module = diagnostic('dump_tables')
    wire = WirePeer(0xffff, Peer())
    monkeypatch.setattr(module, 'XKNX', offline_xknx(wire))
    with pytest.raises(UnsupportedMask):
        asyncio.run(module.main(SimpleNamespace(ip='127.0.0.1', address='1.1.1')))
    assert len(wire.sent) == 1 and isinstance(wire.sent[0], apci.DeviceDescriptorRead)


def test_app_version_diagnostic_uses_selected_project_ids_and_live_addresses(monkeypatch, capsys):
    module = diagnostic('read_app_versions')
    class Model:
        def scannable_devices(self): return ['a' * 32]
        def device_id_at_address(self, address): return 'a' * 32 if address == '1.1.1' else None
        def individual_address(self, device): return '1.1.1'
        def device_name(self, device): return 'Synthetic'
        def project_application_version(self, device):
            assert device == 'a' * 32
            return (258, 3)
    monkeypatch.setattr(module.ProjectModel, 'load', lambda path: Model())
    _, peer = parameter_case(0x0300, '01000000000000000000')
    wire = WirePeer(0x0300, peer)
    monkeypatch.setattr(module, 'XKNX', offline_xknx(wire))
    asyncio.run(module.main(SimpleNamespace(ip='127.0.0.1', project='synthetic.json', only=['1.1.1'])))
    output = capsys.readouterr().out
    assert '1.1.1' in output and 'same' in output and 'not readable' not in output
