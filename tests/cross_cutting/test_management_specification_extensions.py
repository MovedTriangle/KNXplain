"""Independent specification extensions, pending enrollment in the frozen lock.

RES v01.10.01 §§4.2.14, 4.2.14.7, 4.3.7; MP v02.01.02
§§3.16.2–3.16.3, 3.19.2–3.19.3; AL v02.01.01 memory count fields.
Fresh read confirmation and drift refusal are explicitly local stricter rules.
No real transport, ETS equivalence or synthetic PID27 conformity is asserted.
"""
from fixture_data import current_fixture_archive
import asyncio
from pathlib import Path

import pytest

from knxplain.transport.apdu import APDUCapacity, APDUError, decode_request, encode_request
from knxplain.downloads.resources import plan_relative_transfer
from knxplain.downloads.runtime import PropertyDescription
from knxplain.simulation.download import SimulatedSystemBDevice, simulation_input
from knxplain.simulation.adapter.simulator import _Rehearsal


ARCHIVE = current_fixture_archive(Path('tests/fixtures/specification/1.1.7.zip').resolve())


def engine(device):
    image, contract = simulation_input(ARCHIVE.read_bytes())
    return _Rehearsal(image, device, .25, contract=contract)


@pytest.mark.parametrize('local,target,couplers,expected', [
    (254, 254, (), 255), (254, 60, (100, 30), 31),
    (254, None, (), 16), (None, 254, (), 16), (254, 254, (None,), 16),
])
def test_pid56_path_budget(local, target, couplers, expected):
    budget = APDUCapacity.from_management_limits(local=local, target=target, couplers=couplers)
    assert budget.request_limit == budget.response_limit == expected


@pytest.mark.parametrize('bad', [0, 14, 255, 256, True, 15.0, '15'])
def test_pid56_invalid_or_escape_is_not_a_normal_budget(bad):
    with pytest.raises(APDUError):
        APDUCapacity.from_management_limits(local=254, target=bad, couplers=())


@pytest.mark.parametrize('service,count,hex_request', [
    ('MemoryWrite', 12, '028c1234' + 'ab' * 12),
    ('UserMemoryWrite', 11, '02c21b2345' + 'ab' * 11),
])
def test_standard_memory_service_budget_and_bytes(service, count, hex_request):
    budget = APDUCapacity.from_management_limits(local=15, target=15, couplers=())
    assert budget.memory_chunk_size(service) == count
    message = {'service': service, 'address': 0x1234 if service == 'MemoryWrite' else 0x12345,
               'count': count, 'data': bytes([0xab]) * count}
    assert encode_request(message, limit=budget.request_limit).hex() == hex_request
    with pytest.raises(APDUError):
        encode_request({**message, 'count': count + 1, 'data': bytes(count + 1)}, limit=budget.request_limit)


@pytest.mark.parametrize('service,count,address', [('MemoryWrite', 63, 0x100), ('UserMemoryWrite', 15, 0x10000)])
def test_extended_memory_count_field_limits(service, count, address):
    assert APDUCapacity(255, 255).memory_chunk_size(service) == count
    request = {'service': service, 'address': address, 'count': count, 'data': bytes(count)}
    assert decode_request(encode_request(request)) == request
    with pytest.raises(APDUError):
        encode_request({**request, 'count': count + 1, 'data': bytes(count + 1)})


def test_relative_plan_uses_service_budget_across_64k_and_binding_boundaries():
    data = bytes(range(40))
    op = {'operation': 'LdCtrlWriteRelMem', 'attributes': {'Offset': '0', 'Size': '40'},
          'target': {'kind': 'runtime_table_reference'}, 'image_bindings': [
              {'offset': 0, 'size': 7, 'data_hex': data[:7].hex()},
              {'offset': 7, 'size': 33, 'data_hex': data[7:].hex()}]}
    blocks = plan_relative_transfer(op, (65520).to_bytes(4, 'big'), allocated_size=40, capacity=APDUCapacity())
    assert [(b['service'], b['address'], b['count']) for b in blocks] == [
        ('MemoryWrite', 65520, 12), ('MemoryWrite', 65532, 4),
        ('UserMemoryWrite', 65536, 11), ('UserMemoryWrite', 65547, 11), ('UserMemoryWrite', 65558, 2)]
    assert b''.join(bytes.fromhex(b['data_hex']) for b in blocks) == data


@pytest.mark.parametrize('pdt', [17, 51])
def test_device_control_datatypes(pdt):
    desc = PropertyDescription.parse(bytes([0, 14, 1, 128 | pdt, 0, 1, 255]))
    assert desc.width == 1
    desc.authorize(1, 1, write=True)


@pytest.mark.parametrize('enabled', [False, True])
def test_verify_mode_established_per_connection_and_other_bits_preserved(enabled):
    device = SimulatedSystemBDevice(memory_verify_mode=enabled)
    device.device_control = 0x0b
    result = asyncio.run(engine(device).run())
    assert result['success'], result['error']
    assert device.device_control == 0x0b and not device.connected
    assert all(c['enabled'] == enabled for c in result['verify_mode_checks'])
    controls = [t for t in result['trace'] if t['service'] == 'WriteProperty' and t['property_id'] == 14]
    assert [t['data'] for t in controls] == (['0f', '0f'] if enabled else [])
    assert not any(t.get('property_id') == 8 for t in result['trace'])
    for t in result['trace']:
        if t['service'] in {'MemoryWrite', 'UserMemoryWrite'}:
            assert (t['apdu']['response_hex'] is not None) == enabled
    assert not result['spec_conformant'] and not result['written']


@pytest.mark.parametrize('close', ['Disconnect', 'RestartModel'])
def test_connection_close_clears_only_verify_bit(close):
    device = SimulatedSystemBDevice()
    device._dispatch({'service': 'Connect'})
    device.device_control = 0x0f
    device._dispatch({'service': close})
    assert device.device_control == 0x0b and not device.connected


def test_read_only_device_control_blocks_rcov_before_load():
    device = SimulatedSystemBDevice(memory_verify_mode=True)
    device.descriptions[0, 14] = (51, False, 1, 255)
    result = asyncio.run(engine(device).run())
    assert not result['success']
    assert not any(t['service'] == 'LoadEvent' for t in result['trace'])


def test_unconfirmed_verify_activation_blocks_all_load_events(monkeypatch):
    original = SimulatedSystemBDevice._dispatch
    def dispatch(self, request):
        result = original(self, request)
        if request['service'] == 'WriteProperty' and request['property_id'] == 14:
            self.device_control &= ~4  # Echo alone must not establish state.
        return result
    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', dispatch)
    result = asyncio.run(engine(SimulatedSystemBDevice(memory_verify_mode=True)).run())
    assert not result['success']
    assert not any(t['service'] == 'LoadEvent' for t in result['trace'])


@pytest.mark.parametrize('enabled', [False, True])
def test_verify_mode_drift_blocks_next_memory_write(monkeypatch, enabled):
    original = SimulatedSystemBDevice._dispatch
    injected = False
    def dispatch(self, request):
        nonlocal injected
        result = original(self, request)
        if not injected and request['service'] == 'LoadEvent' and request['data'][:2] == b'\x03\x0b':
            self.device_control ^= 4
            injected = True
        return result
    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', dispatch)
    result = asyncio.run(engine(SimulatedSystemBDevice(memory_verify_mode=enabled)).run())
    assert not result['success'] and 'Verify Mode state' in result['error']['message']
    assert not any(t['service'] in {'MemoryWrite', 'UserMemoryWrite'} for t in result['trace'])
