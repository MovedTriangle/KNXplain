"""Read-only local device management reads of router and tunnel addresses, no device access."""
import asyncio
import copy

import pytest
from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropReadResponse
from xknx.telegram import IndividualAddress

from knxplain.transport.apdu import APDUError
from knxplain.transport.local_identity import LocalIdentityReader, read_local_identity

SERIAL = bytes.fromhex('008379400c71')


def raw(address):
    return IndividualAddress(address).raw.to_bytes(2, 'big')


class LocalConnection:
    def __init__(self, router='15.15.0', parameter='15.15.0', additional=('15.15.241', '15.15.242', '15.15.243', '15.15.244'),
                 problems=()):
        self.values = {(0, 11): SERIAL, (0, 57): raw(router)[:1], (0, 58): raw(router)[1:], (11, 52): raw(parameter),
                       (11, 53): b''.join(raw(item) for item in additional)}
        self.count, self.problems, self.sent = len(additional), set(problems), []

    async def request(self, frame, *, matches):
        self.sent.append(copy.deepcopy(frame))
        assert frame.code == CEMIMessageCode.M_PROP_READ_REQ
        info = copy.deepcopy(frame.data.property_info)
        key = (info.object_type, info.property_id)
        if key in self.problems:
            info.number_of_elements = 0
            data = b'\x07'
        elif key == (11, 53) and info.start_index == 0:
            data = self.count.to_bytes(2, 'big')
        elif key == (11, 53):
            data = self.values[key][(info.start_index - 1) * 2:(info.start_index - 1 + info.number_of_elements) * 2]
        else:
            data = self.values[key]
        reply = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_CON, data=CEMIMPropReadResponse(property_info=info, data=data))
        assert matches(reply)
        return reply


def read(connection):
    reader = LocalIdentityReader(connection, .1)
    return asyncio.run(read_local_identity(reader)), reader


def test_reads_router_address_parameter_address_and_additional_addresses():
    connection = LocalConnection()
    result, reader = read(connection)
    assert result['router_address_device_object'] == '15.15.0'
    assert result['router_address_parameter_object'] == '15.15.0'
    assert result['additional_addresses'] == ['15.15.241', '15.15.242', '15.15.243', '15.15.244']
    assert result['serial_number'] == '008379400c71'
    assert result['problems'] == {} and result['read_only'] is True
    assert result['audit'] is reader.audit and all('request_hex' in record for record in result['audit'])
    assert all(frame.code == CEMIMessageCode.M_PROP_READ_REQ for frame in connection.sent)


def test_property_problem_becomes_problem_without_substitute_value():
    result, _ = read(LocalConnection(problems={(11, 52), (11, 53)}))
    assert result['router_address_device_object'] == '15.15.0'
    assert result['router_address_parameter_object'] is None and result['additional_addresses'] is None
    assert 'Problemcode 7' in result['problems']['router_address_parameter_object']
    assert 'Problemcode 7' in result['problems']['additional_addresses']


def test_device_object_problem_has_no_router_address():
    result, _ = read(LocalConnection(problems={(0, 57)}))
    assert result['router_address_device_object'] is None
    assert 'router_address_device_object' in result['problems']


def test_unused_additional_slot_is_dropped():
    result, _ = read(LocalConnection(additional=('15.15.241', '0.0.0')))
    assert result['additional_addresses'] == ['15.15.241']


def test_no_additional_addresses_is_an_empty_list():
    result, _ = read(LocalConnection(additional=()))
    assert result['additional_addresses'] == []


def test_implausible_additional_count_is_refused():
    connection = LocalConnection()
    connection.count = 40
    with pytest.raises(APDUError):
        read(connection)


@pytest.mark.parametrize('target', [(0, 99), (11, 51), (11, 54), (8, 68), (6, 52)])
def test_allowlist_refuses_everything_else_and_sends_nothing(target):
    connection = LocalConnection()
    reader = LocalIdentityReader(connection, .1)
    with pytest.raises(APDUError):
        asyncio.run(reader.read(*target))
    assert not connection.sent


def test_reader_has_no_write_path():
    connection = LocalConnection()
    reader = LocalIdentityReader(connection, .1)
    assert not [name for name in dir(reader) if 'write' in name.lower()]
    asyncio.run(read_local_identity(reader))
    assert {frame.code for frame in connection.sent} == {CEMIMessageCode.M_PROP_READ_REQ}


def test_tunnel_address_reflects_the_xknx_current_address():
    from knxplain.transport import monitor as bus_module
    monitor = bus_module.BusMonitor('10.10.1.61')
    monitor._xknx.current_address = IndividualAddress('15.15.241')
    assert monitor.tunnel_address == '15.15.241'
    assert monitor.individual_address == '15.15.241'

