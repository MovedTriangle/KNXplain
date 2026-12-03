from fixture_data import current_archive
import asyncio
from pathlib import Path

import pytest
from xknx.telegram import apci

from knxplain.transport import apdu as wire
from knxplain.simulation.download import Fault
from knxplain.simulation.adapter.simulator import simulate_archive


# Literal byte vectors independent of the codec's constants and serializer.
REQUESTS = [
    ({'service': 'ReadProperty', 'object_index': 4, 'property_id': 7, 'count': 1, 'start_index': 1}, '03d504071001', apci.PropertyValueRead),
    ({'service': 'ReadProperty', 'object_index': 5, 'property_id': 13, 'count': 2, 'start_index': 0xabc}, '03d5050d2abc', apci.PropertyValueRead),
    ({'service': 'ObjectType', 'object_index': 3}, '03d503011001', apci.PropertyValueRead),
    ({'service': 'WriteProperty', 'object_index': 4, 'property_id': 13, 'count': 1, 'start_index': 1, 'data': bytes.fromhex('0064184110')}, '03d7040d10010064184110', apci.PropertyValueWrite),
    ({'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'count': 1, 'start_index': 1, 'data': bytes.fromhex('01000000000000000000')}, '03d70405100101000000000000000000', apci.PropertyValueWrite),
    ({'service': 'Description', 'object_index': 4, 'property_id': 5}, '03d8040500', apci.PropertyDescriptionRead),
    ({'service': 'MemoryRead', 'address': 0xfffc, 'count': 4}, '0204fffc', apci.MemoryRead),
    ({'service': 'MemoryWrite', 'address': 0xfffc, 'count': 4, 'data': b'1234'}, '0284fffc31323334', apci.MemoryWrite),
    ({'service': 'UserMemoryRead', 'address': 0x12345, 'count': 12}, '02c01c2345', apci.UserMemoryRead),
    ({'service': 'UserMemoryWrite', 'address': 0xfffff, 'count': 1, 'data': b'x'}, '02c2f1ffff78', apci.UserMemoryWrite),
]


@pytest.mark.parametrize('message,hexadecimal,library_type', REQUESTS)
def test_literal_requests_and_independent_xknx_roundtrip(message, hexadecimal, library_type):
    raw = bytes.fromhex(hexadecimal)
    assert wire.encode_request(message) == raw
    decoded = wire.decode_request(raw)
    assert wire.encode_request(decoded) == raw
    library = library_type.from_knx(raw)
    assert bytes(library.to_knx()) == raw
    for key in ('object_index', 'property_id', 'count', 'start_index', 'address', 'data'):
        if key in decoded: assert getattr(library, key) == decoded[key]


RESPONSES = [
    (REQUESTS[0][0], '03d6040710010000fffc', bytes.fromhex('0000fffc'), 4, apci.PropertyValueResponse),
    (REQUESTS[3][0], '03d6040d10010064184110', bytes.fromhex('0064184110'), 5, apci.PropertyValueResponse),
    (REQUESTS[4][0], '03d60405100102', b'\x02', None, apci.PropertyValueResponse),
    (REQUESTS[5][0], '03d904050780000100', bytes.fromhex('04050780000100'), None, apci.PropertyDescriptionResponse),
    (REQUESTS[6][0], '0244fffc31323334', b'1234', None, apci.MemoryResponse),
    (REQUESTS[8][0], '02c11c2345000102030405060708090a0b', bytes(range(12)), None, apci.UserMemoryResponse),
]


@pytest.mark.parametrize('message,hexadecimal,data,width,library_type', RESPONSES)
def test_literal_responses_and_independent_library(message, hexadecimal, data, width, library_type):
    raw = bytes.fromhex(hexadecimal)
    assert wire.encode_response(message, data) == raw
    assert wire.decode_response(message, raw, element_width=width) == data
    assert bytes(library_type.from_knx(raw).to_knx()) == raw


@pytest.mark.parametrize('message,hexadecimal,data,width,library_type', RESPONSES)
@pytest.mark.parametrize('mutation', ['truncated', 'appended', 'wrong_service', 'tpci'])
def test_malformed_response_rejected(message, hexadecimal, data, width, library_type, mutation):
    raw = bytes.fromhex(hexadecimal)
    if mutation == 'truncated': raw = raw[:-1]
    elif mutation == 'appended': raw += b'\x00'
    elif mutation == 'wrong_service': raw = bytes(2) + raw[2:]
    elif mutation == 'tpci': raw = bytes([raw[0] | 0x40]) + raw[1:]
    with pytest.raises(wire.APDUError): wire.decode_response(message, raw, element_width=width)


@pytest.mark.parametrize('pos', [2, 3, 4, 5])
def test_property_target_count_start_must_match(pos):
    message, raw, _, width, _ = RESPONSES[0]
    packet = bytearray.fromhex(raw)
    packet[pos] ^= 1
    with pytest.raises(wire.APDUError): wire.decode_response(message, bytes(packet), element_width=width)


@pytest.mark.parametrize('pos', [1, 2, 3])
def test_memory_response_address_count_must_match(pos):
    packet = bytearray.fromhex(RESPONSES[4][1])
    packet[pos] ^= 1
    with pytest.raises(wire.APDUError): wire.decode_response(REQUESTS[6][0], bytes(packet))


@pytest.mark.parametrize('packet', ['03d904050000000000', '03d904050780f00100', '03d905050780000100'])
def test_missing_property_reserved_description_bits_and_wrong_target(packet):
    with pytest.raises(wire.APDUError): wire.decode_response(REQUESTS[5][0], bytes.fromhex(packet))


def test_description_by_index_matches_returned_index():
    message = {'service': 'Description', 'object_index': 4, 'property_id': 0, 'property_index': 3}
    with pytest.raises(wire.APDUError): wire.decode_response(message, bytes.fromhex('03d904050780000100'))


@pytest.mark.parametrize('service', ['MemoryWrite', 'UserMemoryWrite'])
def test_no_invented_apdu_response_for_memory_write(service):
    message = {'service': service, 'address': 12, 'count': 1, 'data': b'x'}
    assert wire.encode_response(message, b'') is None
    assert wire.decode_response(message, None) == b''
    with pytest.raises(wire.APDUError): wire.decode_response(message, b'')
    with pytest.raises(wire.APDUError): wire.encode_response(message, b'yes')


@pytest.mark.parametrize('raw', ['03d504070001', '03d50407100100', '03d7040d1001', '03d50407ffff',
                                 '0200fffc', '0205fffc', '0284fffc313233', '02c0002345',
                                 '02c0f2ffff', '02c201ffff7800', '03d804050000', '43d504071001', '0000'])
def test_invalid_requests_cannot_enter_device_model(raw):
    with pytest.raises(wire.APDUError): wire.decode_request(bytes.fromhex(raw))


@pytest.mark.parametrize('fields', [{'count': 16}, {'count': 0}, {'count': True}, {'object_index': 256},
                                   {'property_id': -1}, {'start_index': 4096}, {'start_index': 4095, 'count': 2}])
def test_request_fields_are_bounded(fields):
    with pytest.raises(wire.APDUError): wire.encode_request({**REQUESTS[0][0], **fields})


def test_apdu_capacity_is_explicit_and_checked_on_both_sides():
    message = {'service': 'ReadProperty', 'object_index': 4, 'property_id': 27, 'count': 8, 'start_index': 1}
    response = wire.encode_response(message, bytes(80), limit=255)
    assert len(response) == 86
    with pytest.raises(wire.APDUError): wire.decode_response(message, response, element_width=10, limit=16)
    write = {'service': 'WriteProperty', 'object_index': 4, 'property_id': 27, 'count': 1, 'start_index': 1, 'data': bytes(11)}
    with pytest.raises(wire.APDUError): wire.encode_request(write, limit=16)


@pytest.mark.parametrize('service,occurrence,kind', [
    ('ReadProperty', 14, 'wrong_apci'), ('ReadProperty', 14, 'wrong_count'),
    ('LoadEvent', 1, 'wrong_count'), ('LoadEvent', 1, 'trailing_bytes'),
    ('Description', 1, 'reserved_bits'), ('UserMemoryRead', 1, 'wrong_count'),
    ('UserMemoryRead', 1, 'wrong_apci'), ('UserMemoryRead', 1, 'trailing_bytes'),
])
def test_wire_failures_abort_full_rehearsal(service, occurrence, kind):
    report = asyncio.run(simulate_archive(current_archive('1.1.7'),
                                         faults=[Fault(service, occurrence, kind)]))
    assert not report['success'] and report['error']['type'] == 'APDUError'
    assert not report['written'] and not report['restore_ready']
    assert report['trace'][-1]['service'] == 'Disconnect'


def test_full_rehearsal_exposes_actual_apci_bytes_and_no_memory_write_response():
    report = asyncio.run(simulate_archive(current_archive('1.1.7'),
                                         capacity=wire.APDUCapacity(255, 255)))
    assert report['success'] and report['version'] == 6
    assert len(report['completed_operations']) == 39 and report['bytes_verified'] == 295
    packets = [t for t in report['trace'] if 'apdu' in t]
    mcb_writes = [t for t in packets if t['service'] == 'WriteProperty' and t.get('property_id') == 27]
    assert len(mcb_writes) == 8
    assert all(len(wire.decode_request(bytes.fromhex(t['apdu']['request_hex']))['data']) == 8 for t in mcb_writes)
    for t in packets:
        assert wire.decode_request(bytes.fromhex(t['apdu']['request_hex']))
        if t['service'] in wire.MEMORY_WRITES: assert t['apdu']['response_hex'] is None
    load = next(t for t in packets if t['service'] == 'LoadEvent')
    assert load['apdu']['response_hex'] == '03d60505100100'


@pytest.mark.parametrize('type_byte,capacity', [(1, 1), (0, 1), (0x80, 0), (0x80, 2)])
def test_load_control_description_must_exist_be_writable_control_and_scalar(monkeypatch, type_byte, capacity):
    from knxplain.simulation.download import SimulatedSystemBDevice
    original = SimulatedSystemBDevice._dispatch
    def dispatch(self, message):
        if message['service'] == 'Description':
            return bytes([message['object_index'], message['property_id'], 3, type_byte, 0, capacity, 0])
        return original(self, message)
    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', dispatch)
    report = asyncio.run(simulate_archive(current_archive('1.1.7')))
    assert not report['success'] and report['error']
    assert not any(t['service'] == 'LoadEvent' for t in report['trace'])


def test_description_by_index_accepts_resolved_pid():
    message = {'service': 'Description', 'object_index': 4, 'property_id': 0, 'property_index': 3}
    assert wire.decode_response(message, bytes.fromhex('03d904050380000100')) == bytes.fromhex('04050380000100')


def test_timeout_trace_keeps_request_apdu_without_claiming_response():
    report = asyncio.run(simulate_archive(current_archive('1.1.7'),
                                         faults=[Fault('LoadEvent', 1, 'timeout_after_apply')], timeout=.005))
    event = next(t for t in report['trace'] if t['service'] == 'LoadEvent')
    assert event['apdu']['request_hex'] == '03d70505100104000000000000000000'
    assert event['apdu']['response_expected'] and event['apdu']['response_hex'] is None
    assert not report['success'] and report['simulated_state_uncertain']


@pytest.mark.parametrize('service', ['Connect', 'MemoryWrite', 'UserMemoryWrite'])
def test_wire_fault_requires_an_application_response(service):
    with pytest.raises(ValueError): Fault(service, 1, 'wrong_apci')


def test_supported_service_cannot_bypass_apdu_validation(monkeypatch):
    from knxplain.simulation.download import SimulatedSystemBDevice
    original = SimulatedSystemBDevice.exchange
    async def exchange(self, message):
        response = await original(self, message)
        response.pop('_apdu', None)
        return response
    monkeypatch.setattr(SimulatedSystemBDevice, 'exchange', exchange)
    report = asyncio.run(simulate_archive(current_archive('1.1.7')))
    assert not report['success'] and 'Missing or unexpected APDU' in report['error']['message']
    assert not any(t['service'] == 'LoadEvent' for t in report['trace'])
