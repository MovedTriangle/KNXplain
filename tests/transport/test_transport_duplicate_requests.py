"""Receiver E05/A3, not a sender-retry or real-device conformance grant."""
import asyncio

import pytest

from knxplain.transport import cemi as cemi
from knxplain.transport.apdu import APDUCapacity, APDUError
from knxplain.simulation.transport import _CemiPeerCore, TransportFault


class UpperLayer:
    capacity = APDUCapacity()

    def __init__(self):
        self.calls = []
        self.writes = []

    async def exchange(self, request):
        self.calls.append(dict(request))
        if request['service'] == 'MemoryWrite':
            self.writes.append(request['data'])
        return {'_apdu': {'response_hex': None}}

    def close_connection(self): pass


def frame(tpdu, source=0xf0):
    return cemi.Frame(cemi.REQ, source, 0x1107, tpdu).encode()


async def drain(peer):
    frames = []
    while not peer.inbound.empty():
        frames.append(cemi.Frame.decode((await peer.receive()).raw))
    return frames


async def connect(peer, epoch=1):
    await peer.send(frame(cemi.control(cemi.CONNECT)), epoch)
    await drain(peer)


async def write(peer, sequence, data=b'\x7f', epoch=1):
    # Literal MemoryWrite APCI/count/address/data, independent of encoder.
    raw = frame(cemi.connected(b'\x02\x81\x10\x00' + data, sequence))
    await peer.send(raw, epoch)
    return raw, await drain(peer)


def test_lost_ack_then_identical_tpdu_is_reacked_without_second_write():
    async def scenario():
        upper = UpperLayer()
        peer = _CemiPeerCore(upper, faults=[TransportFault('MemoryWrite', 'drop_ack')])
        await connect(peer)
        raw, first = await write(peer, 0)
        assert [f.code for f in first] == [cemi.CON]
        await peer.send(raw, 1)
        duplicate = await drain(peer)
        assert [f.code for f in duplicate] == [cemi.CON, cemi.IND]
        assert duplicate[-1].tpdu == b'\xc2'
        assert upper.writes == [b'\x7f']
        assert peer.tx_sequence == 1 and peer.counts['MemoryWrite'] == 1
    asyncio.run(scenario())


def test_previous_sequence_is_classified_before_application_payload_decode():
    async def scenario():
        upper = UpperLayer(); peer = _CemiPeerCore(upper)
        await connect(peer)
        await write(peer, 0)
        # E05 uses the sequence in the connection, not APDU content equality.
        await peer.send(frame(cemi.connected(b'\x00\x00', 0)), 1)
        assert (await drain(peer))[-1].tpdu == b'\xc2'
        assert upper.writes == [b'\x7f'] and peer.tx_sequence == 1
    asyncio.run(scenario())


def test_wrap_reacks_15_then_accepts_new_zero_once():
    async def scenario():
        upper = UpperLayer(); peer = _CemiPeerCore(upper)
        await connect(peer)
        for sequence in range(16):
            await write(peer, sequence, bytes([sequence]))
        assert peer.tx_sequence == 0
        _, replies = await write(peer, 15, b'\xff')
        assert replies[-1].tpdu == b'\xfe' and len(upper.writes) == 16
        await write(peer, 0, b'\xaa')
        assert peer.tx_sequence == 1 and len(upper.writes) == 17
        assert upper.writes[-1] == b'\xaa'
    asyncio.run(scenario())


def test_same_old_wire_request_after_reconnect_is_not_deduplicated_across_connections():
    async def scenario():
        upper = UpperLayer(); peer = _CemiPeerCore(upper)
        await connect(peer)
        old, _ = await write(peer, 0)
        await peer.send(frame(cemi.control(cemi.DISCONNECT)), 1)
        await drain(peer)
        await connect(peer, 2)
        await peer.send(old, 2)
        await drain(peer)
        assert upper.writes == [b'\x7f', b'\x7f']
    asyncio.run(scenario())


def test_four_bit_sequence_does_not_identify_arbitrarily_old_request_after_full_wrap():
    async def scenario():
        upper = UpperLayer(); peer = _CemiPeerCore(upper)
        await connect(peer)
        old, _ = await write(peer, 0)
        for sequence in range(1, 16): await write(peer, sequence)
        await peer.send(old, 1)
        await drain(peer)
        assert len(upper.writes) == 17  # no invented session ID on the wire
    asyncio.run(scenario())


@pytest.mark.parametrize('source,sequence', [(0xf1, 0), (0xf0, 4)])
def test_wrong_connection_or_unexpected_sequence_cannot_reach_upper_layer(source, sequence):
    async def scenario():
        upper = UpperLayer(); peer = _CemiPeerCore(upper)
        await connect(peer)
        with pytest.raises(APDUError):
            await peer.send(frame(cemi.connected(b'\x02\x81\x10\x00\x7f', sequence), source), 1)
        assert upper.writes == []
    asyncio.run(scenario())
