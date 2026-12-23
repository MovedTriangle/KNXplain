import asyncio

import pytest
from xknx.cemi import (CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropReadResponse, CEMIMPropWriteRequest,
                       CEMIMPropWriteResponse)
from xknx.profile.const import ResourceObjectType

from knxplain.downloads.path import LocalPropertyProblem
from knxplain.transport.apdu import APDUError
from knxplain.transport.cemi import IND, Frame
from knxplain.transport.local_identity import (ADDITIONAL_INDIVIDUAL_ADDRESSES, DEVICE_ADDRESS, DEVICE_OBJECT,
                                               KNX_INDIVIDUAL_ADDRESS, PARAMETER_OBJECT, SERIAL_NUMBER,
                                               SUBNET_ADDRESS, LocalAddressWriter, LocalIdentityReader,
                                               read_local_identity)

SERIAL = bytes.fromhex('0083a1b2c3d4')


def read_con(object_type, pid, data, *, count=1, start=1):
    info = CEMIMPropInfo(object_type=ResourceObjectType(object_type), property_id=pid, number_of_elements=count,
                         start_index=start)
    return CEMIFrame(code=CEMIMessageCode.M_PROP_READ_CON,
                     data=CEMIMPropReadResponse(property_info=info, data=data))


def write_con(pid, *, count, start=1, error=None):
    info = CEMIMPropInfo(object_type=ResourceObjectType(PARAMETER_OBJECT), property_id=pid,
                         number_of_elements=count, start_index=start)
    return CEMIFrame(code=CEMIMessageCode.M_PROP_WRITE_CON,
                     data=CEMIMPropWriteResponse(property_info=info, error_code=error))


class Gateway:
    """Local management of a gateway: answers each request from a table; records what was sent."""

    def __init__(self, answer, noise=None):
        self.answer, self.sent, self.noise, self.matched = answer, [], noise, []

    async def request(self, frame, *, matches):
        # Like the real connection: every incoming frame goes through `matches`, also foreign ones.
        self.sent.append(frame)
        if self.noise is not None:
            assert matches(self.noise) is False
        reply = self.answer(frame)
        self.matched.append(matches(reply))
        return reply


def healthy_gateway(tunnels=(0x11fb, 0x11fc, 0x0000)):
    def answer(frame):
        info = frame.data.property_info
        key = (info.object_type.value, info.property_id, info.start_index)
        if key == (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, 0):
            return read_con(*key[:2], len(tunnels).to_bytes(2, 'big'), start=0)
        if key[:2] == (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES):
            return read_con(*key[:2], b''.join(a.to_bytes(2, 'big') for a in tunnels), count=len(tunnels))
        return read_con(*key[:2], {SERIAL_NUMBER: SERIAL, SUBNET_ADDRESS: b'\x11', DEVICE_ADDRESS: b'\x00',
                                   KNX_INDIVIDUAL_ADDRESS: b'\x11\x00'}[key[1]])
    return Gateway(answer)


def run(coroutine):
    return asyncio.run(coroutine)


class TestReader:
    def test_reads_the_serial_number_and_records_request_and_response(self):
        gateway = healthy_gateway()
        reader = LocalIdentityReader(gateway, timeout=1)
        assert run(reader.read(DEVICE_OBJECT, SERIAL_NUMBER)) == SERIAL
        assert [f.code for f in gateway.sent] == [CEMIMessageCode.M_PROP_READ_REQ]
        assert gateway.sent[0].data.property_info.object_instance == 1
        assert gateway.matched == [True]
        assert reader.audit == [{'object_type': 0, 'object_instance': 1, 'property_id': 11, 'start_index': 1,
                                 'count': 1, 'request_hex': gateway.sent[0].to_knx().hex(),
                                 'response_hex': reader.audit[0]['response_hex']}]
        assert bytes.fromhex(reader.audit[0]['response_hex']).endswith(SERIAL)

    def test_foreign_frames_on_the_connection_do_not_match(self):
        noise = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_REQ,
                          data=CEMIMPropReadResponse(property_info=CEMIMPropInfo(
                              object_type=ResourceObjectType(DEVICE_OBJECT), property_id=SERIAL_NUMBER), data=SERIAL))
        reader = LocalIdentityReader(Gateway(lambda f: read_con(DEVICE_OBJECT, SERIAL_NUMBER, SERIAL), noise), 1)
        assert run(reader.read(DEVICE_OBJECT, SERIAL_NUMBER)) == SERIAL

    def test_fifteen_elements_is_the_largest_read(self):
        gateway = healthy_gateway(tunnels=tuple(0x1100 + n for n in range(1, 16)))
        result = run(read_local_identity(LocalIdentityReader(gateway, 1)))
        assert len(result['additional_addresses']) == 15

    @pytest.mark.parametrize('object_type, pid, start, count', [
        (DEVICE_OBJECT, 12, 1, 1),                                    # property outside the allowlist
        (DEVICE_OBJECT, SERIAL_NUMBER, 0, 1),                         # element zero of another property
        (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, 2, 1),     # other start index
        (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, 1, 16),    # count beyond four bits
        (PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, 1, 0),
    ])
    def test_reads_outside_the_allowlist_send_nothing(self, object_type, pid, start, count):
        gateway = healthy_gateway()
        with pytest.raises(APDUError):
            run(LocalIdentityReader(gateway, 1).read(object_type, pid, start=start, count=count))
        assert gateway.sent == []

    @pytest.mark.parametrize('reply', [
        read_con(DEVICE_OBJECT, SERIAL_NUMBER, SERIAL[:5]),
        read_con(DEVICE_OBJECT, SERIAL_NUMBER, SERIAL + SERIAL, count=2),
        read_con(DEVICE_OBJECT, SERIAL_NUMBER, SERIAL, start=2),
        read_con(DEVICE_OBJECT, SUBNET_ADDRESS, b'\x11'),
        read_con(DEVICE_OBJECT, SERIAL_NUMBER, b'\x07\x00', count=0),
        write_con(SERIAL_NUMBER, count=1),
    ])
    def test_answers_that_do_not_fit_the_request_are_refused_and_recorded(self, reply):
        reader = LocalIdentityReader(Gateway(lambda frame: reply), 1)
        with pytest.raises(APDUError) as caught:
            run(reader.read(DEVICE_OBJECT, SERIAL_NUMBER))
        assert type(caught.value) is APDUError
        assert reader.audit[0]['error'] == f'APDUError: {caught.value}'

    def test_problem_answer_raises_the_problem_with_its_code(self):
        reader = LocalIdentityReader(Gateway(lambda f: read_con(DEVICE_OBJECT, SERIAL_NUMBER, b'\x07', count=0)), 1)
        with pytest.raises(LocalPropertyProblem, match='7'):
            run(reader.read(DEVICE_OBJECT, SERIAL_NUMBER))
        assert reader.audit[0]['problem_code'] == 7

    def test_a_silent_gateway_times_out(self):
        class Silent:
            async def request(self, frame, *, matches):
                await asyncio.sleep(1)
        reader = LocalIdentityReader(Silent(), timeout=0.01)
        with pytest.raises(TimeoutError):
            run(reader.read(DEVICE_OBJECT, SERIAL_NUMBER))
        assert reader.audit[0]['error'].startswith('TimeoutError')


class TestReadLocalIdentity:
    def test_reports_serial_router_addresses_and_used_tunnel_slots(self):
        result = run(read_local_identity(LocalIdentityReader(healthy_gateway(), 1)))
        assert result['serial_number'] == SERIAL.hex()
        assert result['router_address_device_object'] == '1.1.0'
        assert result['router_address_parameter_object'] == '1.1.0'
        assert result['additional_addresses'] == ['1.1.251', '1.1.252']
        assert result['problems'] == {}
        assert result['read_only'] is True
        assert len(result['audit']) == 6 and all('response_hex' in row for row in result['audit'])

    def test_no_tunnel_slots_needs_no_second_read(self):
        gateway = healthy_gateway(tunnels=())
        result = run(read_local_identity(LocalIdentityReader(gateway, 1)))
        assert result['additional_addresses'] == []
        assert len(gateway.sent) == 5

    def test_property_problems_and_empty_addresses_are_reported_per_field(self):
        healthy = healthy_gateway()

        def answer(frame):
            info = frame.data.property_info
            if info.property_id == SERIAL_NUMBER:
                return read_con(DEVICE_OBJECT, SERIAL_NUMBER, b'\x07', count=0)
            if info.property_id == KNX_INDIVIDUAL_ADDRESS:
                return read_con(PARAMETER_OBJECT, KNX_INDIVIDUAL_ADDRESS, b'\x00\x00')
            return healthy.answer(frame)
        result = run(read_local_identity(LocalIdentityReader(Gateway(answer), 1)))
        assert result['serial_number'] is None
        assert result['router_address_parameter_object'] is None
        assert set(result['problems']) == {'serial_number', 'router_address_parameter_object'}
        assert '7' in result['problems']['serial_number']
        assert '0.0.0' in result['problems']['router_address_parameter_object']
        assert result['router_address_device_object'] == '1.1.0'

    def test_device_object_without_address_is_a_problem(self):
        healthy = healthy_gateway()

        def answer(frame):
            if frame.data.property_info.property_id == SUBNET_ADDRESS:
                return read_con(DEVICE_OBJECT, SUBNET_ADDRESS, b'\x00')
            return healthy.answer(frame)
        result = run(read_local_identity(LocalIdentityReader(Gateway(answer), 1)))
        assert result['router_address_device_object'] is None
        assert '0.0.0' in result['problems']['router_address_device_object']

    def test_implausible_number_of_tunnel_addresses_stops_the_read(self):
        healthy = healthy_gateway()

        def answer(frame):
            if frame.data.property_info.start_index == 0:
                return read_con(PARAMETER_OBJECT, ADDITIONAL_INDIVIDUAL_ADDRESSES, b'\x00\x10', start=0)
            return healthy.answer(frame)
        with pytest.raises(APDUError, match='Implausible'):
            run(read_local_identity(LocalIdentityReader(Gateway(answer), 1)))


class TestWriter:
    def writer(self, reply, **planned):
        gateway = Gateway(reply)
        planned = {'router_address': '1.1.0', 'additional_addresses': ('1.1.251', '1.1.252'), **planned}
        return gateway, LocalAddressWriter(gateway, 1, **planned)

    def test_writes_exactly_the_planned_tunnel_addresses(self):
        gateway, writer = self.writer(lambda f: write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=2))
        assert run(writer.write('tunnel_addresses')) == {'step': 'tunnel_addresses', 'confirmed': True, 'detail': ''}
        sent = gateway.sent[0]
        assert sent.code == CEMIMessageCode.M_PROP_WRITE_REQ and type(sent.data) is CEMIMPropWriteRequest
        info = sent.data.property_info
        assert (info.property_id, info.object_instance, info.start_index, info.number_of_elements) == (
            ADDITIONAL_INDIVIDUAL_ADDRESSES, 1, 1, 2)
        assert sent.data.data == bytes.fromhex('11fb11fc')
        assert gateway.matched == [True]
        confirmation = write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=2).to_knx().hex()
        assert writer.audit == [{'step': 'tunnel_addresses', 'property_id': ADDITIONAL_INDIVIDUAL_ADDRESSES,
                                 'values': ['1.1.251', '1.1.252'], 'request_hex': sent.to_knx().hex(),
                                 'confirmation_hex': confirmation}]

    @pytest.mark.parametrize('noise', [
        read_con(DEVICE_OBJECT, SERIAL_NUMBER, SERIAL),
        CEMIFrame.from_knx(Frame(IND, 0x1104, 0x10ff, bytes.fromhex('03d5000b1001')).encode()),  # bus traffic
    ])
    def test_foreign_frames_do_not_match_a_write(self, noise):
        gateway = Gateway(lambda f: write_con(KNX_INDIVIDUAL_ADDRESS, count=1), noise)
        writer = LocalAddressWriter(gateway, 1, router_address='1.1.0')
        assert run(writer.write('router_address'))['confirmed'] is True

    def test_negative_confirmation_without_code_is_problem_zero(self):
        _, writer = self.writer(lambda f: write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=0))
        assert run(writer.write('tunnel_addresses'))['confirmed'] is False
        assert writer.audit[0]['problem_code'] == 0

    def test_a_silent_gateway_times_out_the_write(self):
        class Silent:
            async def request(self, frame, *, matches):
                await asyncio.sleep(1)
        writer = LocalAddressWriter(Silent(), 0.01, router_address='1.1.0')
        with pytest.raises(TimeoutError):
            run(writer.write('router_address'))

    def test_fifteen_tunnel_addresses_are_allowed(self):
        addresses = tuple(f'1.1.{n}' for n in range(1, 16))
        _, writer = self.writer(lambda f: write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=15),
                                additional_addresses=addresses)
        assert run(writer.write('tunnel_addresses'))['confirmed'] is True

    def test_writes_the_router_address_as_one_element(self):
        gateway, writer = self.writer(lambda f: write_con(KNX_INDIVIDUAL_ADDRESS, count=1))
        assert run(writer.write('router_address'))['confirmed'] is True
        assert gateway.sent[0].data.data == bytes.fromhex('1100')

    def test_negative_confirmation_is_a_result_not_an_exception(self):
        _, writer = self.writer(lambda f: write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=0, error=3))
        result = run(writer.write('tunnel_addresses'))
        assert result['confirmed'] is False and '3' in result['detail']
        assert writer.audit[0]['problem_code'] == 3

    @pytest.mark.parametrize('reply', [write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=1),
                                       write_con(ADDITIONAL_INDIVIDUAL_ADDRESSES, count=2, start=2)])
    def test_confirmation_for_another_range_is_not_confirmed(self, reply):
        _, writer = self.writer(lambda f: reply)
        result = run(writer.write('tunnel_addresses'))
        assert result['confirmed'] is False and result['detail']

    def test_confirmation_for_another_property_is_refused(self):
        _, writer = self.writer(lambda f: write_con(KNX_INDIVIDUAL_ADDRESS, count=2))
        with pytest.raises(APDUError):
            run(writer.write('tunnel_addresses'))

    @pytest.mark.parametrize('step, planned', [('filter_table', {}),
                                               ('tunnel_addresses', {'additional_addresses': ()})])
    def test_unknown_or_empty_steps_send_nothing(self, step, planned):
        gateway, writer = self.writer(pytest.fail, **planned)
        with pytest.raises(APDUError):
            run(writer.write(step))
        assert gateway.sent == []

    @pytest.mark.parametrize('planned', [{'router_address': '1.1.4'},
                                         {'additional_addresses': tuple(f'1.1.{n}' for n in range(16))}])
    def test_plans_with_a_device_router_address_or_too_many_slots_are_refused(self, planned):
        with pytest.raises(APDUError):
            self.writer(pytest.fail, **planned)
