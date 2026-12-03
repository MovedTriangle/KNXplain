"""Source-backed MCB lifecycle; all exchanges stay in the local peer model."""
from fixture_data import current_archive_path
import asyncio
import binascii
from pathlib import Path

import pytest

from knxplain.downloads.engine import DownloadWorkflow
from knxplain.downloads.runtime import PropertyDataLengthError, PropertyDescription
from knxplain.simulation.download import SimulatedSystemBDevice, simulation_input
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.configuration.mcb import parse_mcb_records
from knxplain.downloads.system_b import prepare_mcb_recipe, mcb_ranges

ARCHIVE = current_archive_path('1.1.7')


def execution():
    image, contract = simulation_input(ARCHIVE.read_bytes())
    device = SimulatedSystemBDevice()
    return DownloadWorkflow(image, SimulatorAdapter(device), .1, contract=contract), device


@pytest.fixture(scope='module')
def native_run():
    """One complete run against the native model: the engine, the device and the report."""
    engine, device = execution()
    return engine, device, asyncio.run(engine.run())


def stamp_crc_pairs(device, stamp):
    """(crc16 of the stamp record, crc16 of the device memory of that record) for every record of one stamp."""
    obj, cursor, pairs = stamp['object_index'], 0, []
    for record in parse_mcb_records(bytes.fromhex(stamp['data_hex']), count=stamp['count']):
        memory = bytes(device.allocations[obj][1][cursor:cursor + record.size])
        pairs.append((record.crc16, binascii.crc_hqx(memory, 0x1d0f)))
        cursor += record.size
    return pairs


def test_native_model_run_succeeds_with_the_device_as_crc_owner(native_run):
    _, _, result = native_run
    assert result['success'], result['error']
    assert result['mcb_crc_owner'] == 'device_on_loaded'
    assert 'model_exceptions' not in result and 'allow_model_exceptions' not in result
    assert result['completion_policy']['positive_restart_ping_required'] is False
    assert not result['written'] and not result['download_ready']


def test_host_retains_the_recipe_with_a_zeroed_crc_on_the_wire(native_run):
    _, _, result = native_run
    for preparation in result['mcb_recipe_preparations']:
        assert len(bytes.fromhex(preparation['recipe_data_hex'])) == 10
        assert bytes.fromhex(preparation['wire_data_hex'])[6:] == bytes(2)


def test_native_model_recomputes_every_record_crc_from_its_memory(native_run):
    _, device, result = native_run
    assert result['device_mcb_stamps']
    for stamp in result['device_mcb_stamps']:
        assert all(stamped == recomputed for stamped, recomputed in stamp_crc_pairs(device, stamp))


def test_the_device_stamps_are_not_an_independent_payload_proof(native_run):
    _, _, result = native_run
    assert all(not stamp['independent_payload_crc_verified'] for stamp in result['device_mcb_stamps'])


def test_the_pid27_writes_of_the_plan_carry_ten_inline_bytes(native_run):
    engine, _, _ = native_run
    assert all(len(bytes.fromhex(op['inline_data_hex'])) == 10
               for op in engine.image['bound_load_plan']['operations']
               if op['operation'] == 'LdCtrlWriteProp' and op['attributes'].get('PropId') == '27')


def test_valid_device_crc_alone_does_not_hide_wrong_payload(monkeypatch):
    original = SimulatedSystemBDevice._dispatch

    def corrupt(self, request):
        if request['service'] == 'LoadEvent' and request['object_index'] == 4 and request['data'][0] == 2:
            base, memory = self.allocations[4]
            memory[0] ^= 1
            self.memory[base] = memory[0]
        return original(self, request)

    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', corrupt)
    engine, device = execution()
    result = asyncio.run(engine.run())
    assert not result['success'] and 'readback mismatch' in result['error']['message']
    assert result['device_mcb_stamps']  # Peer generated valid CRCs over wrong data.
    assert not any(c['service'] == 'RestartModel' for c in device.calls)


def execution_with_a_stamp_changed_by_the_restart(monkeypatch):
    original = SimulatedSystemBDevice._dispatch

    def change_stamp(self, request):
        data = original(self, request)
        if request['service'] == 'RestartModel':
            raw = self.properties[4, 27, 1]
            self.properties[4, 27, 1] = raw[:6] + bytes([raw[6] ^ 1, raw[7]])
        return data

    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', change_stamp)
    return execution()[0]


def test_an_immutable_crc_stamp_that_changes_after_restart_is_refused(monkeypatch):
    engine = execution_with_a_stamp_changed_by_the_restart(monkeypatch)
    result = asyncio.run(engine.run())
    assert not result['success']
    assert 'Der unveränderliche MCB-Stempel des Geräts hat sich geändert.' in result['error']['message']


def test_a_mutable_crc_stamp_may_change_after_restart(monkeypatch):
    engine = execution_with_a_stamp_changed_by_the_restart(monkeypatch)
    op = next(o for o in engine.image['bound_load_plan']['operations']
              if o['operation'] == 'LdCtrlWriteProp' and o['attributes'].get('PropId') == '27')
    raw = bytearray.fromhex(op['inline_data_hex'])
    raw[4] |= 1
    op['inline_data_hex'] = raw.hex()
    result = asyncio.run(engine.run())
    assert result['success'], result['error']


def test_changed_descriptor_rejected_after_loaded(monkeypatch):
    original = SimulatedSystemBDevice._dispatch

    def change_descriptor(self, request):
        data = original(self, request)
        if request['service'] == 'LoadEvent' and request['object_index'] == 4 and request['data'][0] == 2:
            raw = self.properties[4, 27, 1]
            self.properties[4, 27, 1] = raw[:5] + bytes([raw[5] ^ 1]) + raw[6:]
        return data

    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', change_descriptor)
    engine, device = execution()
    result = asyncio.run(engine.run())
    assert not result['success'] and 'weichen von den vorgesehenen Deskriptoren ab' in result['error']['message']
    assert not any(c['service'] == 'RestartModel' for c in device.calls)


def test_uncertain_load_delivery_invalidates_base_before_adapter():
    image, contract = simulation_input(ARCHIVE.read_bytes())

    events_at_hand_off = []

    class DeliveryTimeout:
        async def exchange(self, request):
            events_at_hand_off.append([(e['action'], e['object_index']) for e in engine.report['base_cache_events']])
            raise TimeoutError('Delivery outcome unknown')

        def close(self):
            pass

    engine = DownloadWorkflow(image, DeliveryTimeout(), .1, contract=contract)
    with pytest.raises(TimeoutError):
        asyncio.run(engine.call('LoadEvent', object_index=4, property_id=5, start_index=1,
                                count=1, data=bytes.fromhex('030b000000cf00000000')))
    assert events_at_hand_off == [[('invalidate', 4)]]  # the base of object 4 was dropped before the event left
    assert [(e['action'], e['object_index']) for e in engine.report['base_cache_events']] == [('invalidate', 4)]


def test_recipe_conversion_never_weakens_raw_wire_length_validation():
    raw = bytes.fromhex('00000014003200000000')
    assert prepare_mcb_recipe(raw, count=1) == bytes.fromhex('0000001400320000')
    with pytest.raises(PropertyDataLengthError):
        PropertyDescription(4, 27, 1, 24, True, 8, 15, 15).validate_write_data(raw, 1)
    with pytest.raises(ValueError):
        prepare_mcb_recipe(bytes(9), count=1)
    with pytest.raises(ValueError):
        prepare_mcb_recipe(bytes(20), count=2)


MCB_RECORDS = bytes.fromhex('00000014003200000000001100320000')


def test_mcb_resolution_uses_the_current_base():
    ranges = mcb_ranges(MCB_RECORDS, count=2, base=0xfffc, allocated_size=37)
    assert [r['address'] for r in ranges] == [0xfffc, 0x10010]


@pytest.mark.parametrize('base,size', [(0, 37), (0xffff0, 37), (0x1000, 36), (0x1000, 38)])
def test_mcb_resolution_rejects_bad_ranges(base, size):
    with pytest.raises(ValueError):
        mcb_ranges(MCB_RECORDS, count=2, base=base, allocated_size=size)


def test_recipe_coverage_is_rejected_before_connect():
    engine, device = execution()
    op = next(o for o in engine.image['bound_load_plan']['operations']
              if o['operation'] == 'LdCtrlWriteProp' and o['attributes'].get('PropId') == '27')
    raw = bytes.fromhex(op['inline_data_hex'])
    op['inline_data_hex'] = ((int.from_bytes(raw[:4], 'big') + 1).to_bytes(4, 'big') + raw[4:]).hex()
    result = asyncio.run(engine.run())
    assert not result['success'] and not device.calls
    assert not result['mutation_attempted']


def test_current_mcb_count_above_capacity_is_not_truncated(monkeypatch):
    original = SimulatedSystemBDevice._dispatch

    def invalid_count(self, request):
        if (request['service'] == 'ReadProperty' and request['object_index'] == 4
                and request['property_id'] == 27 and request['start_index'] == 0):
            return b'\x00\x09'
        return original(self, request)

    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', invalid_count)
    engine, device = execution()
    result = asyncio.run(engine.run())
    assert not result['success'] and 'current MCB element count' in result['error']['message']
    assert not any(c['service'] == 'ReadProperty' and c.get('property_id') == 27
                   and c.get('count') == 9 for c in device.calls)
    assert not any(c['service'] == 'RestartModel' for c in device.calls)
