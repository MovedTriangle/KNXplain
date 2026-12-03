"""AL v02.01.01 §3.4.3.1 and RES v01.10.01 §4.3.7.

Negative description means unspecified problem, never exclusive absence proof.
Tests use only an independent in-memory device; no real device/ETS inference.
New independent specification cases, pending approved manifest enrollment.
"""
from fixture_data import current_fixture_archive
import asyncio
from pathlib import Path

import pytest

from knxplain.transport import apdu as wire
from knxplain.downloads.runtime import CapacityProbeStatus as Status, PropertyDescription, probe_pid56
from knxplain.simulation.download import Fault, SimulatedSystemBDevice, simulation_input
from knxplain.simulation.adapter.simulator import _Rehearsal


REQUEST = {'service': 'Description', 'object_index': 0, 'property_id': 56}
NEGATIVE = bytes.fromhex('03d900380100000000')


def engine(device):
    image, contract = simulation_input(current_fixture_archive(Path('tests/fixtures/specification/1.1.7.zip').resolve()).read_bytes())
    return _Rehearsal(image, device, .1, contract=contract)


def probe(device):
    rehearsal = engine(device)
    async def run():
        await rehearsal.call('Connect', b'')
        try:
            return await rehearsal.probe_target_capacity()
        finally:
            device.close_connection()
    return asyncio.run(run())


@pytest.mark.parametrize('legacy_bit', [0, 64])
def test_negative_description_has_unspecified_cause(legacy_bit):
    packet = bytearray(NEGATIVE)
    packet[5] = legacy_bit
    with pytest.raises(wire.PropertyDescriptionProblem):
        wire.decode_response(REQUEST, bytes(packet))
    with pytest.raises(wire.PropertyDescriptionProblem):
        PropertyDescription.parse(bytes(packet[2:]))


@pytest.mark.parametrize('index,value', [(0, 0), (1, 0), (2, 1), (3, 57), (5, 128), (5, 4), (6, 16), (8, 255)])
def test_malformed_or_mismatched_negative_is_protocol_error(index, value):
    packet = bytearray(NEGATIVE)
    packet[index] = value
    with pytest.raises(wire.APDUError) as caught:
        wire.decode_response(REQUEST, bytes(packet))
    assert not isinstance(caught.value, wire.PropertyDescriptionProblem)


@pytest.mark.parametrize('value', [15, 55, 240, 254])
def test_present_pid56_is_read_only_after_description_and_access_check(value):
    device = SimulatedSystemBDevice()
    device.properties[0, 56, 1] = value.to_bytes(2, 'big')
    result = probe(device)
    assert result.status is Status.PRESENT and result.value == value
    assert [r['service'] for r in device.calls] == ['Connect', 'Description', 'ReadProperty']
    assert device.calls[-1]['object_index'] == 0 and device.calls[-1]['property_id'] == 56


def test_negative_description_of_known_device_still_is_not_absence_proof():
    device = SimulatedSystemBDevice()
    del device.descriptions[0, 56]
    result = probe(device)
    assert result.status is Status.DESCRIPTION_PROBLEM and result.value is None
    assert not any(r['service'] == 'ReadProperty' for r in device.calls)
    assert 'absent' not in [s.value for s in Status]
    assert not any(r['service'] in {'LoadEvent', 'WriteProperty', 'MemoryWrite', 'UserMemoryWrite'} for r in device.calls)


def test_read_access_denied_preserves_present_property_and_skips_value_read():
    device = SimulatedSystemBDevice()
    device.descriptions[0, 56] = (4, False, 1, 0x0f)
    result = probe(device)
    assert result.status is Status.ACCESS_DENIED and result.value is None
    assert not any(r['service'] == 'ReadProperty' for r in device.calls)


@pytest.mark.parametrize('service,kind,expected', [
    ('Description', 'timeout', Status.TIMEOUT), ('ReadProperty', 'timeout', Status.TIMEOUT),
    ('Description', 'disconnect', Status.DISCONNECTED), ('ReadProperty', 'disconnect', Status.DISCONNECTED),
    ('Description', 'reject', Status.PROTOCOL_ERROR), ('ReadProperty', 'reject', Status.PROTOCOL_ERROR),
    ('Description', 'wrong_target', Status.PROTOCOL_ERROR), ('Description', 'short', Status.PROTOCOL_ERROR),
    ('Description', 'reserved_bits', Status.PROTOCOL_ERROR), ('ReadProperty', 'short', Status.PROTOCOL_ERROR),
    ('ReadProperty', 'wrong_target', Status.PROTOCOL_ERROR), ('ReadProperty', 'wrong_count', Status.PROTOCOL_ERROR),
])
def test_communication_and_protocol_failures_never_become_absent_or_standard_limit(service, kind, expected):
    device = SimulatedSystemBDevice(faults=[Fault(service, 1, kind)])
    result = probe(device)
    assert result.status is expected and result.value is None
    assert not device.connected
    assert sum(r['service'] == service for r in device.calls) == 1  # No retry.


@pytest.mark.parametrize('value', [0, 14, 255, 256, 65535])
def test_non_normal_pid56_values_are_not_standard_fallback(value):
    device = SimulatedSystemBDevice()
    device.properties[0, 56, 1] = value.to_bytes(2, 'big')
    result = probe(device)
    assert result.status is Status.UNSUPPORTED_VALUE and result.value == value


@pytest.mark.parametrize('pdt,capacity', [(9, 1), (17, 1), (4, 2)])
def test_incorrect_pid56_shape_blocks_value_read(pdt, capacity):
    device = SimulatedSystemBDevice()
    device.descriptions[0, 56] = (pdt, False, capacity, 255)
    result = probe(device)
    assert result.status is Status.PROTOCOL_ERROR and result.value is None
    assert not any(r['service'] == 'ReadProperty' for r in device.calls)


def test_cancelled_probe_propagates_cancellation():
    async def call(*args, **kwargs):
        raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(probe_pid56(call, timeout=.1))
