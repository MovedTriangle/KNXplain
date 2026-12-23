"""Management steps read from captures and simulator calls, and their comparison."""
from xml.sax.saxutils import quoteattr

import pytest
from xknx.telegram import IndividualAddress, apci

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.diagnostics import capture
from knxplain.diagnostics.capture import (Difference, Step, compare, format_step, frames_from_tshark, split_frames,
                                          steps_from_communication_log, steps_from_frames, steps_from_simulation,
                                          to_device_only)

DEVICE = '1.1.5'
OTHER = '1.1.9'
TOOL = '0.0.1'


def raw_address(text):
    return IndividualAddress(text).to_knx()


def tpdu_of(payload, *, tpci=0x40):
    data = bytes(payload.to_knx())
    return bytes([data[0] | tpci]) + data[1:]


def cemi(tpdu, *, code=0x11, source=TOOL, destination=DEVICE, control=0xB0, control2=0x60, info=b''):
    return (bytes([code, len(info)]) + info + bytes([control, control2]) + raw_address(source)
            + raw_address(destination) + bytes([len(tpdu) - 1]) + tpdu)


def knxip(body, service=0x0420):
    return b'\x06\x10' + service.to_bytes(2, 'big') + (6 + len(body)).to_bytes(2, 'big') + body


def tunnel(frame):
    return knxip(b'\x04\x01\x00\x00' + frame)


def request(payload, **kwargs):
    return tunnel(cemi(tpdu_of(payload), **kwargs))


def steps(*frames):
    return steps_from_frames(list(frames), device=DEVICE)


def only(*frames):
    found = steps(*frames)
    assert len(found) == 1
    return found[0]


READ = apci.MemoryRead(address=0x4BAD, count=2)
READ_STEP = Step('to', 'MemoryRead', (('address', '4BAD'), ('count', '2')), '')


class TestSplitFrames:
    FRAME = knxip(b'ab')

    def test_several_frames_and_the_rest_of_the_next_one(self):
        second = knxip(b'cdef')

        frames, rest = split_frames(self.FRAME + second + second[:7])

        assert frames == [self.FRAME, second]
        assert rest == second[:7]

    def test_a_header_only_frame_is_whole(self):
        assert split_frames(knxip(b'')) == ([knxip(b'')], b'')

    @pytest.mark.parametrize('length', [0, 1, 5])
    def test_less_than_a_header_waits(self, length):
        assert split_frames(self.FRAME[:length]) == ([], self.FRAME[:length])

    @pytest.mark.parametrize('stream', [
        b'\x05\x10\x04\x20\x00\x06', b'\x06\x11\x04\x20\x00\x06', b'\x06\x10\x04\x20\x00\x05',
        b'\x06\x10\x04\x20\x00\x00'], ids=['size_byte', 'version_byte', 'length_five', 'length_zero'])
    def test_bytes_that_start_no_frame_are_refused(self, stream):
        with refused():
            split_frames(stream)

    def test_the_second_header_is_checked_too(self):
        with refused():
            split_frames(self.FRAME + b'\x07\x10\x04\x20\x00\x06')

    def test_a_long_frame_uses_both_length_bytes(self):
        frame = knxip(bytes(300))

        assert split_frames(frame) == ([frame], b'')


class TestStepsFromFrames:
    def test_a_request_to_the_device(self):
        assert steps(request(READ)) == [READ_STEP]

    def test_an_indication_from_the_device(self):
        response = apci.MemoryResponse(address=0x4BAD, data=b'\x01\x02')

        found = only(request(response, code=0x29, source=DEVICE, destination=TOOL))

        assert found == Step('from', 'MemoryResponse', (('address', '4BAD'), ('count', '2')), '0102')

    @pytest.mark.parametrize('kwargs', [
        {'destination': OTHER}, {'code': 0x29, 'source': OTHER, 'destination': TOOL},
        {'code': 0x29}, {'code': 0x2E}, {'source': DEVICE, 'destination': TOOL}, {'control2': 0xE0},
        {'code': 0x10}], ids=safe_id)
    def test_noise_is_left_out(self, kwargs):
        assert steps(request(READ, **kwargs)) == []

    def test_additional_info_is_skipped(self):
        assert steps(request(READ, info=b'\x03\x02\x00\x00')) == [READ_STEP]

    def test_a_confirmation_with_the_error_bit_is_no_step_in_a_tunnel_capture(self):
        assert steps(request(READ, code=0x2E, control=0xB1)) == []

    def test_a_request_with_the_error_bit_still_counts(self):
        assert steps(request(READ, control=0xB1)) == [READ_STEP]

    def test_frames_that_are_no_tunnelling_request_are_left_out(self):
        search = knxip(b'\x08\x01\x7f\x00\x00\x01\x0e\x57', service=0x0201)
        unknown = knxip(b'', service=0x9999)

        assert steps(search, unknown, request(READ)) == [READ_STEP]

    @pytest.mark.parametrize('frame', [b'', b'\x11'], ids=['empty', 'one_byte'])
    def test_a_cemi_shorter_than_two_bytes_is_left_out(self, frame):
        assert capture._step_of_cemi(frame, raw_address(DEVICE)) is None

    def test_a_cemi_of_only_code_and_info_length_is_left_out(self):
        assert capture._step_of_cemi(b'\x11\x00', raw_address(DEVICE)) is None

    def test_a_link_layer_frame_of_seven_bytes_is_left_out(self):
        assert steps(tunnel(cemi(b'\x80')[:-1])) == []

    def test_other_bits_of_control_field_two_keep_an_individual_destination(self):
        assert steps(request(READ, control2=0x61)) == [READ_STEP]

    def test_the_shortest_frame_holds_one_tpdu_byte(self):
        assert only(tunnel(cemi(b'\x80'))) == Step('to', 'Connect', (), '')

    @pytest.mark.parametrize('tpci, service', [(0x80, 'Connect'), (0x81, 'Disconnect')])
    def test_transport_control(self, tpci, service):
        assert only(tunnel(cemi(bytes([tpci])))) == Step('to', service, (), '')

    @pytest.mark.parametrize('tpci', [0xC2, 0xC3, 0xC0, 0xC1, 0x82, 0x83], ids=safe_id)
    def test_numbered_and_unknown_control_is_noise(self, tpci):
        assert steps(tunnel(cemi(bytes([tpci])))) == []

    def test_an_unnumbered_data_packet_is_read(self):
        assert steps(tunnel(cemi(tpdu_of(READ, tpci=0)))) == [READ_STEP]

    def test_the_sequence_bits_are_cleared(self):
        assert steps(tunnel(cemi(tpdu_of(READ, tpci=0x7C)))) == [READ_STEP]

    def test_an_unknown_service_is_kept_with_its_apdu(self):
        assert only(tunnel(cemi(b'\x43\xf8\x01'))) == Step('to', 'Unsupported', (), '03f801')


def step_of(payload):
    return only(request(payload))


class TestServiceFields:
    def test_memory_write(self):
        found = step_of(apci.MemoryWrite(address=0x60, data=b'\x0a'))

        assert found == Step('to', 'MemoryWrite', (('address', '0060'), ('count', '1')), '0a')

    @pytest.mark.parametrize('payload, service', [
        (apci.UserMemoryRead(address=0x12345, count=2), 'UserMemoryRead'),
        (apci.UserMemoryWrite(address=0x12345, data=b'\x01\x02'), 'UserMemoryWrite'),
        (apci.UserMemoryResponse(address=0x12345, data=b'\x01\x02'), 'UserMemoryResponse')], ids=safe_id)
    def test_user_memory(self, payload, service):
        found = step_of(payload)

        assert (found.service, found.fields) == (service, (('address', '12345'), ('count', '2')))

    @pytest.mark.parametrize('payload', [
        apci.PropertyValueRead(object_index=3, property_id=23, count=1, start_index=2),
        apci.PropertyValueWrite(object_index=3, property_id=23, count=1, start_index=2, data=b'\xab'),
        apci.PropertyValueResponse(object_index=3, property_id=23, count=1, start_index=2, data=b'\xab')], ids=safe_id)
    def test_property_values(self, payload):
        found = step_of(payload)

        assert found.service == type(payload).__name__
        assert found.fields == (('object_index', '3'), ('property_id', '23'), ('count', '1'), ('start_index', '2'))

    def test_a_write_of_property_five_is_a_load_event(self):
        found = step_of(apci.PropertyValueWrite(object_index=4, property_id=5, count=1, start_index=1,
                                                data=b'\x01\x02'))

        assert found == Step('to', 'LoadEvent', (('object_index', '4'),), '0102')

    def test_a_read_of_property_five_is_a_read(self):
        found = step_of(apci.PropertyValueRead(object_index=4, property_id=5, count=1, start_index=1))

        assert found.service == 'PropertyValueRead'

    def test_property_description(self):
        read = step_of(apci.PropertyDescriptionRead(object_index=3, property_id=23, property_index=4))
        answer = step_of(apci.PropertyDescriptionResponse(object_index=3, property_id=23, property_index=4, type_=18,
                                                          max_count=9, access=1))

        expected = (('object_index', '3'), ('property_id', '23'), ('property_index', '4'))
        assert (read.service, read.fields) == ('PropertyDescriptionRead', expected)
        assert (answer.service, answer.fields) == ('PropertyDescriptionResponse', expected)

    def test_device_descriptor(self):
        read = step_of(apci.DeviceDescriptorRead(descriptor=0))
        answer = step_of(apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0))

        assert read == Step('to', 'DeviceDescriptorRead', (('descriptor', '0'),), '')
        assert answer == Step('to', 'DeviceDescriptorResponse', (('descriptor', '0'),), '07b0')

    def test_a_short_descriptor_value_keeps_two_bytes(self):
        assert step_of(apci.DeviceDescriptorResponse(descriptor=0, value=0x12)).payload == '0012'

    def test_authorize(self):
        ask = step_of(apci.AuthorizeRequest(key=0x1A2B))
        answer = step_of(apci.AuthorizeResponse(level=3))

        assert ask == Step('to', 'AuthorizeRequest', (('key', '00001A2B'),), '')
        assert answer == Step('to', 'AuthorizeResponse', (), '03')

    def test_function_property_state_read(self):
        found = step_of(apci.FunctionPropertyExtStateRead(interface_object_type=17, object_instance=1,
                                                          property_id=51, data=b'\x00\x00'))

        assert found.fields == (('interface_object_type', '17'), ('object_instance', '1'), ('property_id', '51'))
        assert found.payload == '0000'

    def test_restart(self):
        assert step_of(apci.Restart()) == Step('to', 'Restart', (), '')

    def test_a_service_without_fields_keeps_its_bytes(self):
        payload = apci.IndividualAddressRead()

        assert step_of(payload) == Step('to', 'IndividualAddressRead', (), bytes(payload.to_knx()).hex())


def log(*rows):
    body = ''.join(rows)
    return f'<CommunicationLog xmlns="urn:x">{body}</CommunicationLog>'


def telegram(frame, tag='Telegram'):
    return f'<{tag} RawData={quoteattr(frame.hex())}/>'


class TestCommunicationLog:
    def test_confirmations_are_requests_and_indications_answers(self):
        response = apci.MemoryResponse(address=0x4BAD, data=b'\x01\x02')
        text = log(telegram(cemi(tpdu_of(READ), code=0x2E)),
                   telegram(cemi(tpdu_of(response), code=0x29, source=DEVICE, destination=TOOL)))

        found = steps_from_communication_log(text, device=DEVICE)

        assert [(s.direction, s.service) for s in found] == [('to', 'MemoryRead'), ('from', 'MemoryResponse')]

    @pytest.mark.parametrize('row', [
        telegram(cemi(tpdu_of(READ), code=0x2E, control=0xB1)), telegram(cemi(tpdu_of(READ), code=0x11)),
        telegram(cemi(tpdu_of(READ), code=0x2E), tag='Other'), '<Telegram/>', '<Telegram RawData=""/>',
        telegram(cemi(tpdu_of(READ), code=0x2E, destination=OTHER))],
        ids=['negative', 'l_data_req', 'other_tag', 'no_data', 'empty_data', 'other_device'])
    def test_other_rows_are_left_out(self, row):
        assert steps_from_communication_log(log(row), device=DEVICE) == []

    def test_a_telegram_without_namespace_counts(self):
        text = f'<Log>{telegram(cemi(tpdu_of(READ), code=0x2E))}</Log>'

        assert steps_from_communication_log(text, device=DEVICE) == [READ_STEP]


class TestStepsFromSimulation:
    def one(self, call):
        return steps_from_simulation([call], device=DEVICE)

    @pytest.mark.parametrize('service', ['Connect', 'Disconnect'])
    def test_transport_control(self, service):
        assert self.one({'service': service}) == [Step('to', service, (), '')]

    def test_identity_is_dropped(self):
        assert steps_from_simulation([{'service': 'Identity'}, {'service': 'Connect'}], device=DEVICE) == [
            Step('to', 'Connect', (), '')]

    @pytest.mark.parametrize('service', ['Restart', 'RestartModel'])
    def test_restart(self, service):
        assert self.one({'service': service}) == [Step('to', 'Restart', (), '')]

    def test_descriptor(self):
        assert self.one({'service': 'Descriptor'}) == [Step('to', 'DeviceDescriptorRead', (('descriptor', '0'),), '')]

    def test_authorize_uses_the_free_key(self):
        assert self.one({'service': 'Authorize'}) == [Step('to', 'AuthorizeRequest', (('key', 'FFFFFFFF'),), '')]

    def test_a_request_is_read_like_the_wire_bytes(self):
        call = {'service': 'MemoryWrite', 'address': 0x60, 'count': 1, 'data': b'\x0a'}

        assert self.one(call) == [Step('to', 'MemoryWrite', (('address', '0060'), ('count', '1')), '0a')]

    def test_a_load_event_is_a_write_of_property_five(self):
        call = {'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'start_index': 1, 'count': 1,
                'data': b'\x01'}

        assert self.one(call) == [Step('to', 'LoadEvent', (('object_index', '4'),), '01')]

    def test_an_unknown_service_is_refused(self):
        with refused():
            self.one({'service': 'Format'})


def step(service='MemoryWrite', payload='01', address='0060', direction='to'):
    return Step(direction, service, (('address', address),), payload)


class TestToDeviceOnly:
    def test_answers_are_cut(self):
        assert to_device_only([step(), step(direction='from'), step(payload='02')]) == [step(), step(payload='02')]


class TestFramesFromTshark:
    FRAME = knxip(b'abcd')

    def hexed(self, data):
        return data.hex(':')

    def test_a_tcp_frame_over_two_segments(self):
        text = (f'0\t3671\t{self.hexed(self.FRAME[:4])}\n'
                f'0\t3671\t{self.hexed(self.FRAME[4:])}')

        assert frames_from_tshark(text) == [self.FRAME]

    def test_streams_and_senders_are_joined_apart(self):
        second = knxip(b'wxyz')
        text = (f'0\t1\t{self.hexed(self.FRAME[:4])}\n0\t2\t{self.hexed(second[:4])}\n'
                f'1\t1\t{self.hexed(second)}\n0\t2\t{self.hexed(second[4:])}\n0\t1\t{self.hexed(self.FRAME[4:])}')

        assert frames_from_tshark(text) == [second, second, self.FRAME]

    def test_a_udp_datagram(self):
        assert frames_from_tshark(f'\t\t\t{self.hexed(self.FRAME)}') == [self.FRAME]

    def test_udp_and_tcp_in_one_line_and_extra_columns(self):
        second = knxip(b'w')
        text = f'0\t1\t{self.hexed(self.FRAME)}\t{self.hexed(second)}\tx\ty'

        assert frames_from_tshark(text) == [self.FRAME, second]

    @pytest.mark.parametrize('line', ['', '0', '0\t1', '0\t1\t'], ids=safe_id)
    def test_short_lines_hold_no_frame(self, line):
        assert frames_from_tshark(line) == []

    def test_several_frames_in_one_segment(self):
        assert frames_from_tshark(f'0\t1\t{self.hexed(self.FRAME * 2)}') == [self.FRAME, self.FRAME]


class TestCompare:
    def test_equal_lists_differ_in_nothing(self):
        assert compare([step()], [step()]) == []

    def test_another_payload_is_changed(self):
        assert compare([step()], [step(payload='02')]) == [Difference('changed', step(), step(payload='02'))]

    def test_missing_and_extra_steps(self):
        a, b, c = step(address='1'), step(address='2'), step(address='3')

        assert compare([a, b], [a]) == [Difference('missing', b, None)]
        assert compare([a], [a, c]) == [Difference('extra', None, c)]

    def test_a_replaced_step_is_one_of_each_between_equal_ones(self):
        a, b, c, d = (step(address=str(n)) for n in range(4))

        assert compare([a, b, d], [a, c, d]) == [Difference('missing', b, None), Difference('extra', None, c)]

    def test_the_direction_is_part_of_the_key(self):
        found = compare([step()], [step(direction='from')])

        assert [d.kind for d in found] == ['missing', 'extra']

    @pytest.mark.parametrize('service', ['MemoryRead', 'PropertyValueRead', 'DeviceDescriptorRead'])
    def test_reads_do_not_count(self, service):
        assert compare([step(service)], []) == []
        assert compare([], [step(service)]) == []

    def test_the_ignored_services_can_be_chosen(self):
        assert compare([step('MemoryRead')], [], ignore=frozenset()) == [
            Difference('missing', step('MemoryRead'), None)]

    def test_many_repeated_steps_still_align(self):
        same = [step()] * 210

        assert compare(same, same[:-1]) == [Difference('missing', step(), None)]

    def test_popular_steps_are_no_junk(self):
        rare = [step(address=str(n)) for n in range(5)]
        same = [step()] * 205

        assert compare(rare + same, same + rare[:0]) == [Difference('missing', s, None) for s in rare]

    def test_a_change_before_a_missing_step_is_kept(self):
        a, b = step(address='1'), step(address='2')
        changed = step(address='1', payload='ff')

        assert compare([a, b], [changed]) == [Difference('changed', a, changed), Difference('missing', b, None)]


class TestFormatStep:
    def test_fields_and_payload(self):
        found = format_step(Step('to', 'MemoryWrite', (('address', '4BAD'), ('count', '2')), '0101'))

        assert found == 'to   MemoryWrite address=4BAD count=2 payload=0101'

    def test_without_fields_and_payload(self):
        assert format_step(Step('from', 'Restart', (), '')) == 'from Restart'
