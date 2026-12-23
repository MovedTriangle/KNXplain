import pytest
from xknx.cemi import CEMIFrame

from knxplain.transport.apdu import APDUError
from knxplain.transport.cemi import (ACK, CON, CONNECT, DISCONNECT, IND, NAK, REQ, Frame, address, connected, control,
                                    data)

PROPERTY_READ = bytes.fromhex('03d5000b1001')


class TestIndividualAddress:
    @pytest.mark.parametrize('text, raw', [('1.1.4', 0x1104), ('15.15.255', 0xffff), ('0.0.1', 1), (0x1104, 0x1104)])
    def test_text_and_number_give_the_16_bit_address(self, text, raw):
        assert address(text) == raw

    @pytest.mark.parametrize('value', ['0.0.0', '16.0.1', '1.16.1', '1.1.256', '1.1', '1.1.4.5', '1.a.4', '-1.1.4',
                                       '1/1/4', 0, 65536, True, None])
    def test_invalid_addresses_are_refused(self, value):
        with pytest.raises(APDUError):
            address(value)


class TestFrame:
    def test_request_frame_is_understood_by_xknx(self):
        raw = Frame(REQ, '1.0.255', '1.1.4', connected(PROPERTY_READ, 3)).encode()
        assert raw.hex() == '1100b06010ff1104054fd5000b1001'
        parsed = CEMIFrame.from_knx(raw).data
        assert (str(parsed.src_addr), str(parsed.dst_addr), parsed.tpci.sequence_number) == ('1.0.255', '1.1.4', 3)

    @pytest.mark.parametrize('code', [REQ, IND, CON])
    def test_decode_returns_the_encoded_frame(self, code):
        frame = Frame(code, 0x10ff, 0x1104, connected(PROPERTY_READ, 7))
        assert Frame.decode(frame.encode()) == frame

    def test_long_tpdu_uses_extended_framing(self):
        frame = Frame(IND, 0x1104, 0x10ff, bytes(17))
        raw = frame.encode()
        assert raw[2] == 0x30 and raw[8] == 16
        assert Frame.decode(raw) == frame

    def test_negative_confirmation_sets_the_error_bit(self):
        frame = Frame(CON, 0x10ff, 0x1104, PROPERTY_READ, negative=True)
        raw = frame.encode()
        assert raw[2] == 0xb1
        assert Frame.decode(raw).negative is True

    @pytest.mark.parametrize('frame', [
        Frame(0x2b, 1, 2, b'\x00'),
        Frame(REQ, 1, 2, b''),
        Frame(REQ, 1, 2, bytes(256)),
        Frame(REQ, 1, 2, bytearray(2)),
        Frame(IND, 1, 2, b'\x00', negative=True),
        Frame(REQ, 0, 2, b'\x00'),
    ])
    def test_frames_outside_the_supported_subset_are_not_encoded(self, frame):
        with pytest.raises(APDUError):
            frame.encode()

    @pytest.mark.parametrize('change', [
        lambda r: r[:9],                          # truncated
        lambda r: bytes([0x2b]) + r[1:],          # unknown message code
        lambda r: r[:1] + b'\x01' + r[2:],        # additional information
        lambda r: r[:2] + b'\xf0' + r[3:],        # reserved control bit
        lambda r: r[:3] + b'\xe0' + r[4:],        # group destination
        lambda r: r[:2] + b'\xb1' + r[3:],        # error flag on an indication
        lambda r: r + b'\x00',                    # length byte does not match
        lambda r: r[:4] + b'\x00\x00' + r[6:],    # source 0.0.0
    ])
    def test_malformed_frames_are_refused(self, change):
        raw = Frame(IND, 0x1104, 0x10ff, PROPERTY_READ).encode()
        with pytest.raises(APDUError):
            Frame.decode(change(raw))

    def test_long_tpdu_in_a_standard_frame_is_refused(self):
        raw = bytearray(Frame(IND, 0x1104, 0x10ff, bytes(17)).encode())
        raw[2] = 0xb0
        with pytest.raises(APDUError, match='Long TPDU'):
            Frame.decode(bytes(raw))

    def test_frame_with_npdu_length_255_is_refused(self):
        raw = bytes([IND, 0, 0x30, 0x60, 0x11, 0x04, 0x10, 0xff, 255]) + bytes(256)
        with pytest.raises(APDUError):
            Frame.decode(raw)


class TestTransportControl:
    @pytest.mark.parametrize('sequence', [0, 5, 15])
    def test_numbered_data_carries_the_sequence_and_keeps_the_apdu(self, sequence):
        tpdu = connected(PROPERTY_READ, sequence)
        assert tpdu[0] == 0x43 | sequence << 2
        assert data(tpdu) == (sequence, PROPERTY_READ)

    @pytest.mark.parametrize('apdu, sequence', [(b'\x03', 0), (bytes.fromhex('43d5'), 0), (PROPERTY_READ, 16),
                                                (bytearray(PROPERTY_READ), 0)])
    def test_connected_refuses_short_or_tpci_carrying_apdus_and_bad_sequences(self, apdu, sequence):
        with pytest.raises(APDUError):
            connected(apdu, sequence)

    @pytest.mark.parametrize('tpdu', [b'\x43', PROPERTY_READ, bytes.fromhex('83d5')])
    def test_data_needs_numbered_data(self, tpdu):
        with pytest.raises(APDUError):
            data(tpdu)

    @pytest.mark.parametrize('kind, sequence, byte', [(CONNECT, 0, 0x80), (DISCONNECT, 0, 0x81), (ACK, 5, 0xd6),
                                                      (NAK, 15, 0xff)])
    def test_control_bytes(self, kind, sequence, byte):
        assert control(kind, sequence) == bytes([byte])

    @pytest.mark.parametrize('kind, sequence', [(CONNECT, 1), (DISCONNECT, 3), (0x82, 0), (ACK, 16)])
    def test_unnumbered_control_with_sequence_or_unknown_kind_is_refused(self, kind, sequence):
        with pytest.raises(APDUError):
            control(kind, sequence)

    def test_connect_needs_no_sequence_argument(self):
        assert control(CONNECT) == b'\x80'

    def test_two_byte_apdu_is_carried_and_recovered(self):
        assert data(connected(bytes.fromhex('0380'), 2)) == (2, bytes.fromhex('0380'))


class TestFrameBoundaries:
    @pytest.mark.parametrize('length, control_byte', [(1, 0xb0), (16, 0xb0), (17, 0x30), (255, 0x30)])
    def test_shortest_and_longest_tpdu_and_the_standard_frame_limit(self, length, control_byte):
        frame = Frame(IND, 0x1104, 0x10ff, b'\x80' + bytes(length - 1))
        raw = frame.encode()
        assert raw[2] == control_byte and len(raw) == 9 + length
        assert Frame.decode(raw) == frame

    def test_long_negative_confirmation_decodes(self):
        frame = Frame(CON, 0x10ff, 0x1104, bytes(20), negative=True)
        assert Frame.decode(frame.encode()) == frame

    def test_extended_frame_format_bits_are_refused(self):
        raw = bytearray(Frame(IND, 0x1104, 0x10ff, PROPERTY_READ).encode())
        raw[3] = 0x61
        with pytest.raises(APDUError):
            Frame.decode(bytes(raw))

    def test_only_bytes_are_decoded(self):
        with pytest.raises(APDUError):
            Frame.decode(bytearray(Frame(IND, 0x1104, 0x10ff, PROPERTY_READ).encode()))
