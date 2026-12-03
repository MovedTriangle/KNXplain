"""Bounded individual-addressed cEMI/TPCI bytes for offline transport tests.

No sockets, KNXnet/IP envelope, additional-info blocks or Data Secure. Frame
layout is checked against fixed vectors and the installed XKNX serializer.
"""
from dataclasses import dataclass

from knxplain.transport.apdu import check, integer

REQ, IND, CON = 0x11, 0x29, 0x2e
CONNECT, DISCONNECT, ACK, NAK = 0x80, 0x81, 0xc2, 0xc3


def address(raw):
    if isinstance(raw, str):
        fields = raw.split('.')
        check(len(fields) == 3 and all(f.isdecimal() for f in fields), 'Invalid individual address')
        a, l, d = map(int, fields)
        integer(a, 15, 'area'); integer(l, 15, 'line'); integer(d, 255, 'device')
        raw = a << 12 | l << 8 | d
    return integer(raw, 65535, 'individual address', 1)


@dataclass(frozen=True)
class Frame:
    code: int
    source: int
    destination: int
    tpdu: bytes
    negative: bool = False

    def encode(self):
        check(self.code in {REQ, IND, CON}, 'Unsupported cEMI code')
        check(type(self.tpdu) is bytes and 1 <= len(self.tpdu) <= 255, 'Invalid TPDU length')
        check(not self.negative or self.code == CON, 'Negative indication is not a confirmation')
        # System priority, no link repetition; frame type follows NPDU length.
        control = (0xb0 if len(self.tpdu) <= 16 else 0x30) | int(self.negative)
        return (
            bytes([self.code, 0, control, 0x60])
            + address(self.source).to_bytes(2, 'big')
            + address(self.destination).to_bytes(2, 'big')
            + bytes([len(self.tpdu) - 1])
            + self.tpdu
        )

    @classmethod
    def decode(cls, raw):
        check(type(raw) is bytes and len(raw) >= 10, 'Truncated cEMI frame')
        check(raw[0] in {REQ, IND, CON} and raw[1] == 0, 'Unsupported cEMI code/additional information')
        check(not raw[2] & 0x40 and raw[3] & 0x8f == 0, 'Reserved or group/LTE cEMI flags')
        check(not raw[2] & 1 or raw[0] == CON, 'Unexpected cEMI confirmation-error flag')
        check(len(raw) == 10 + raw[8] and raw[8] <= 254, 'cEMI NPDU length mismatch')
        frame = cls(raw[0], address(int.from_bytes(raw[4:6], 'big')),
                    address(int.from_bytes(raw[6:8], 'big')), raw[9:], bool(raw[2] & 1))
        # Receivers tolerate extended framing even when a short frame suffices.
        check(not raw[2] & 0x80 or len(frame.tpdu) <= 16, 'Long TPDU in standard frame')
        return frame


def connected(apdu, sequence):
    integer(sequence, 15, 'TPCI sequence')
    check(type(apdu) is bytes and len(apdu) >= 2 and apdu[0] & 0xfc == 0, 'Invalid APCI/data')
    return bytes([apdu[0] | 0x40 | sequence << 2]) + apdu[1:]


def data(tpdu):
    check(len(tpdu) >= 2 and tpdu[0] & 0xc0 == 0x40, 'Expected numbered data')
    return (tpdu[0] >> 2) & 15, bytes([tpdu[0] & 3]) + tpdu[1:]


def control(kind, sequence=0):
    integer(sequence, 15, 'TPCI control sequence')
    check(kind in {CONNECT, DISCONNECT, ACK, NAK}, 'Unknown control TPDU')
    check(kind in {ACK, NAK} or sequence == 0, 'Unnumbered control has sequence')
    return bytes([kind | sequence << 2])
