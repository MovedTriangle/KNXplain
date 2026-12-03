"""Offline connected management adapter and byte-level peer. No bus imports.

Both accepted channels are local queues. No real-device channel can be injected.
The synthetic restart is deliberately out of band, never an A_Restart packet.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from knxplain.transport import apdu as wire
from knxplain.transport import cemi as cemi
from knxplain.simulation.download import SimulatedSystemBDevice


@dataclass(frozen=True)
class Envelope:
    epoch: int  # Local queue attribution, deliberately not a KNX wire field.
    raw: bytes


class ScriptedCemiLink:
    """Deterministic, socket-free response scripts for adapter boundary tests."""

    def __init__(self, steps=()):
        self.steps = list(steps)
        self.inbound = asyncio.Queue()
        self.trace = []
        self.closed = False

    async def send(self, raw, epoch):
        if self.closed: raise ConnectionError('Offline channel closed')  # i18n-ok: technical
        self.trace.append({'direction': 'out', 'epoch': epoch, 'cemi_hex': raw.hex()})
        if not self.steps: raise wire.APDUError('Unexpected scripted send')  # i18n-ok: technical
        expected, replies = self.steps.pop(0)
        wire.check(raw == expected, 'Scripted request byte mismatch')
        for reply in replies:
            self.inbound.put_nowait(reply if type(reply) is Envelope else Envelope(epoch, reply))

    async def receive(self):
        if self.closed: raise ConnectionError('Offline channel closed')  # i18n-ok: technical
        envelope = await self.inbound.get()
        self.trace.append({'direction': 'in', 'epoch': envelope.epoch, 'cemi_hex': envelope.raw.hex()})
        return envelope

    async def restart_model(self):
        raise wire.APDUError('Scripted channel has no synthetic model restart')  # i18n-ok: technical

    def close(self):
        self.closed = True
        while not self.inbound.empty(): self.inbound.get_nowait()


@dataclass(frozen=True)
class TransportFault:
    service: str
    kind: str
    occurrence: int = 1

    def __post_init__(self):
        wire.integer(self.occurrence, 100000, 'fault occurrence', 1)
        wire.check(
            self.service
            in {
                'Connect',
                'Disconnect',
                'Descriptor',
                'Description',
                'ReadProperty',
                'WriteProperty',
                'LoadEvent',
                'MemoryRead',
                'MemoryWrite',
                'UserMemoryRead',
                'UserMemoryWrite',
            },
            'Unknown fault service',
        )
        wire.check(self.kind in {'drop_ack','drop_response','wrong_ack','nak','wrong_source','wrong_destination',
                                'wrong_sequence','wrong_apci','wrong_epoch','negative_confirmation',
                                'duplicate','response_before_ack','disconnect','truncated'}, 'Unknown transport fault')


class _CemiPeerCore(ScriptedCemiLink):
    """Shared local byte peer machinery; public wrappers bind exact models."""

    def __init__(self, device, *, faults=()):
        super().__init__()
        self.device, self.faults = device, tuple(faults)
        self.counts, self.tx_sequence, self.rx_sequence = {}, 0, 0
        self.synthetic_actions = []
        self.connection_addresses = None

    async def send(self, raw, epoch):
        if self.closed: raise ConnectionError('Offline channel closed')  # i18n-ok: technical
        self.trace.append({'direction':'out','epoch':epoch,'cemi_hex':raw.hex()})
        frame = cemi.Frame.decode(raw)
        wire.check(frame.code == cemi.REQ, 'Peer needs L_Data.req')
        tpdu = frame.tpdu
        confirmation = cemi.Frame(cemi.CON, frame.source, frame.destination, tpdu).encode()
        indications = []
        service = None
        if len(tpdu) == 1:
            kind = tpdu[0]
            if kind == cemi.CONNECT:
                service = 'Connect'
                await self.device.exchange({'service':'Connect'})
                self.tx_sequence = self.rx_sequence = 0
                self.connection_addresses = (frame.source, frame.destination)
            elif kind == cemi.DISCONNECT:
                service = 'Disconnect'
                await self.device.exchange({'service':'Disconnect'})
                self.connection_addresses = None
            else:
                wire.check(
                    self.connection_addresses == (frame.source, frame.destination), 'Peer connection address mismatch'
                )
                wire.check(kind & 0xc3 == cemi.ACK, 'Unexpected client control')
                # ACK acknowledges the most recent server packet, no APDU replay.
                wire.check((kind >> 2) & 15 == (self.rx_sequence-1) & 15, 'Client ACK sequence mismatch')
        else:
            wire.check(
                self.connection_addresses == (frame.source, frame.destination), 'Peer connection address mismatch'
            )
            sequence, apdu = cemi.data(tpdu)
            if sequence == (self.tx_sequence - 1) & 15:
                # TL v01.02.02 E05/A3: re-ACK without another upper-layer
                # indication, sequence increment, response or fault application.
                # This tests a receiver rule; it enables no sender retries.
                ack = cemi.Frame(cemi.IND, frame.destination, frame.source,
                                 cemi.control(cemi.ACK, sequence)).encode()
                for packet in (confirmation, ack):
                    self.inbound.put_nowait(Envelope(epoch, packet))
                return
            wire.check(sequence == self.tx_sequence, 'Peer request sequence mismatch')
            self.tx_sequence = (sequence+1) & 15
            if apdu == b'\x03\x00':
                service = 'Descriptor'
                reply = bytes.fromhex('0340')+self.device.mask_version.to_bytes(2,'big')
            else:
                request = wire.decode_request(apdu, limit=self.device.capacity.request_limit)
                if request['service'] == 'WriteProperty' and request['property_id'] == 5:
                    request['service'] = 'LoadEvent'
                service = request['service']
                response = await self.device.exchange(request)
                packet = response['_apdu']['response_hex']
                reply = bytes.fromhex(packet) if packet is not None else None
            indications.append(
                cemi.Frame(cemi.IND, frame.destination, frame.source, cemi.control(cemi.ACK, sequence)).encode()
            )
            if reply is not None:
                indications.append(
                    cemi.Frame(
                        cemi.IND, frame.destination, frame.source, cemi.connected(reply, self.rx_sequence)
                    ).encode()
                )
                self.rx_sequence = (self.rx_sequence+1) & 15
        packets = [confirmation, *indications]
        fault = None
        if service:
            self.counts[service] = self.counts.get(service,0)+1
            fault = next((f for f in self.faults if f.service==service and f.occurrence==self.counts[service]),None)
            if fault: packets = self._fault(packets, frame, fault.kind)
        for packet in packets:
            self.inbound.put_nowait(
                Envelope(epoch - 1 if service and fault and fault.kind == 'wrong_epoch' else epoch, packet)
            )

    def _fault(self, packets, request, kind):
        con, *responses = packets
        ack = responses[:1]
        data = responses[1:]
        if kind in {'drop_ack','wrong_ack','nak'}:
            wire.check(bool(ack), 'Fault requires a numbered request ACK')
        if kind in {
            'drop_response',
            'wrong_source',
            'wrong_destination',
            'wrong_sequence',
            'wrong_apci',
            'duplicate',
            'response_before_ack',
        }:
            wire.check(bool(data), 'Fault requires an application response')
        if kind == 'drop_ack': return [con,*data]
        if kind == 'drop_response': return [con,*ack]
        if kind == 'negative_confirmation':
            con = cemi.Frame(cemi.CON,request.source,request.destination,request.tpdu,True).encode()
        elif kind == 'disconnect':
            self.device.close_connection()
            self.connection_addresses = None
            return [con,cemi.Frame(cemi.IND,request.destination,request.source,cemi.control(cemi.DISCONNECT)).encode()]
        elif kind == 'duplicate' and data: data += data[:1]
        elif kind == 'response_before_ack': return [con,*data,*ack]
        elif kind == 'truncated': return [con[:-1]]
        elif kind in {'wrong_ack','nak'} and ack:
            old = cemi.Frame.decode(ack[0])
            sequence = ((old.tpdu[0] >> 2)+1)&15 if kind=='wrong_ack' else (old.tpdu[0] >> 2)&15
            ack = [
                cemi.Frame(
                    old.code,
                    old.source,
                    old.destination,
                    cemi.control(cemi.ACK if kind == 'wrong_ack' else cemi.NAK, sequence),
                ).encode()
            ]
        elif kind in {'wrong_source','wrong_destination','wrong_sequence','wrong_apci'} and data:
            old = cemi.Frame.decode(data[0])
            seq, apdu = cemi.data(old.tpdu)
            data = [
                cemi.Frame(
                    old.code,
                    old.source ^ 1 if kind == 'wrong_source' else old.source,
                    old.destination ^ 1 if kind == 'wrong_destination' else old.destination,
                    cemi.connected(
                        b'\x00\x00' if kind == 'wrong_apci' else apdu,
                        (seq + 1) & 15 if kind == 'wrong_sequence' else seq,
                    ),
                ).encode()
            ]
        return [con,*ack,*data]

    async def restart_model(self):
        self.synthetic_actions.append('RestartModel (out of band; no restart APDU)')
        await self.device.exchange({'service':'RestartModel'})

    def close(self):
        self.connection_addresses = None
        super().close()
        self.device.close_connection()


class SimulatedCemiLink(_CemiPeerCore):
    """Raw cEMI peer bound exclusively to the historical Schneider model."""

    def __init__(self, device, *, faults=()):
        wire.check(type(device) is SimulatedSystemBDevice, 'Only the in-memory simulator is supported')
        super().__init__(device, faults=faults)
