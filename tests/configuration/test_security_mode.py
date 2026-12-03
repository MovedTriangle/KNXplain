"""KNX Data Secure security mode: the one unauthenticated query ETS sends before a download.

ETS LoadDeviceTask.cs:29752 calls ReadFunctionPropExtAsync(17, 0, 51, new byte[2]); FalconNetworkAccessProvider.cs:10128
passes occurrence + 1 as the instance. LoadDeviceTask.cs:29839 decides "off": return code 0, two data bytes, byte 1 zero.
"""
import pytest
from xknx.telegram import apci

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.devices.security_mode import security_state
from knxplain.transport import apdu as wire

# A_FunctionPropertyExtState_Read (APCI 0x1D5): object type 0x0011, instance 1 (12 bit), PID 51 (12 bit), data 00 00
REQUEST = '01d5' + '0011' + '001033' + '0000'
# A_FunctionPropertyExtState_Response (APCI 0x1D6): same header, return code, data
RESPONSE_HEADER = '01d6' + '0011' + '001033'


def test_the_request_bytes_are_exactly_the_ets_query():
    assert wire.encode_request({'service': 'SecurityModeRead'}).hex() == REQUEST
    assert bytes(apci.FunctionPropertyExtStateRead(17, 1, 51, b'\0\0').to_knx()).hex() == REQUEST
    assert wire.decode_request(bytes.fromhex(REQUEST)) == {'service': 'SecurityModeRead'}


@pytest.mark.parametrize('tail,data', [('00' + '0000', '000000'), ('00' + '0001', '000001'), ('f2', 'f2')])
def test_the_response_returns_return_code_and_data(tail, data):
    raw = bytes.fromhex(RESPONSE_HEADER + tail)
    assert wire.decode_response({'service': 'SecurityModeRead'}, raw).hex() == data
    assert wire.encode_response({'service': 'SecurityModeRead'}, bytes.fromhex(data)) == raw


@pytest.mark.parametrize('raw', [RESPONSE_HEADER[:-2] + '34' + '000000',  # PID 52
                                 '01d6' + '0011' + '000033' + '000000',  # instance 0
                                 '01d6' + '0011' + '001033',  # no return code
                                 '03d6' + '0011' + '001033' + '000000'])  # other APCI
def test_a_response_for_another_target_is_rejected(raw):
    with pytest.raises(wire.APDUError):
        wire.decode_response({'service': 'SecurityModeRead'}, bytes.fromhex(raw))


@pytest.mark.parametrize('return_code,data,state', [
    (0, b'\0\0', 'off'), (0, b'\0\1', 'on'), (0, b'\1\0', 'off'), (0xF2, b'', 'unknown'),
    (0, b'\0', 'unknown'), (0, b'\0\0\0', 'unknown'), (0xF8, b'\0\0', 'unknown')])
def test_off_follows_ets_and_everything_unclear_is_unknown(return_code, data, state):
    assert security_state(return_code, data) == state


class Recorder:
    def __init__(self):
        self.sent = []

    async def request(self, payload, **kwargs):
        self.sent.append(payload)
        return payload


@pytest.mark.parametrize('payload', [
    apci.FunctionPropertyExtStateRead(17, 1, 52, b'\0\0'),
    apci.FunctionPropertyExtStateRead(17, 0, 51, b'\0\0'),
    apci.FunctionPropertyExtStateRead(17, 1, 51, b'\0'),
    apci.FunctionPropertyExtStateRead(6, 1, 51, b'\0\0'),
    apci.FunctionPropertyExtCommand(17, 1, 51, b'\0\0'),
    apci.FunctionPropertyStateRead(17, 51, b'\0\0'),
])
def test_the_read_path_blocks_every_other_function_property_request(payload):
    import asyncio
    connection = Recorder()
    with pytest.raises(ConfigurationReadError, match='blockiert'):
        asyncio.run(ReadOnlyConnection(connection).request(payload))
    assert connection.sent == []


def test_the_read_path_lets_exactly_the_security_mode_query_through_and_audits_it():
    import asyncio
    connection = Recorder()
    gate = ReadOnlyConnection(connection)
    asyncio.run(gate.request(apci.FunctionPropertyExtStateRead(17, 1, 51, b'\0\0')))
    assert len(connection.sent) == 1
    assert gate.audit == [{'type': 'FunctionPropertyExtStateRead', 'interface_object_type': 17, 'object_instance': 1,
                           'property_id': 51, 'data_hex': '0000'}]
