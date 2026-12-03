"""Offline connected management adapter over a byte-level cEMI channel. No bus imports.

Both accepted channels are local queues. No real-device channel can be injected.
The synthetic restart is deliberately out of band, never an A_Restart packet."""
from __future__ import annotations
import asyncio
from knxplain.transport import apdu as wire
from knxplain.transport import cemi as cemi
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.downloads.runtime import PropertyDescription
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.transport import ScriptedCemiLink, SimulatedCemiLink


class ConnectedManagementCore:
    """Shared connected exchange; public wrappers retain exact channel gates."""

    def __init__(self, channel, *, source='0.0.240', target='1.1.7', capacity=None,
                 memory_verify_mode=False, timeout=.25, max_frames=128):
        wire.check(type(timeout) in {int,float} and 0 < timeout < float('inf'), 'Invalid transport timeout')
        wire.integer(max_frames,10000,'frame limit',1)
        wire.check(type(memory_verify_mode) is bool, 'Invalid Verify Mode')
        self.channel, self.source, self.target = channel,cemi.address(source),cemi.address(target)
        wire.check(self.source != self.target, 'Source equals target')
        self.capacity = capacity if capacity is not None else wire.APDUCapacity()
        wire.check(type(self.capacity) is wire.APDUCapacity, 'Invalid capacity')
        self.memory_verify_mode,self.timeout,self.max_frames = memory_verify_mode,timeout,max_frames
        self.epoch,self.tx_sequence,self.rx_sequence = 0,0,0
        self.last_response = None
        self.connected,self.failed = False,False
        self.lock = asyncio.Lock()
        self.descriptions = {}

    async def _send(self, tpdu):
        raw = cemi.Frame(cemi.REQ,self.source,self.target,tpdu).encode()
        await self.channel.send(raw,self.epoch)
        return tpdu

    async def _exchange_tpdu(self, tpdu, *, response=False, numbered=False):
        pending = [await self._send(tpdu)]
        acknowledged = not numbered
        packet = None
        for _ in range(self.max_frames):
            envelope = await self.channel.receive()
            wire.check(envelope.epoch == self.epoch, 'Stale local channel epoch')
            frame = cemi.Frame.decode(envelope.raw)
            if frame.code == cemi.CON:
                wire.check((frame.source,frame.destination)==(self.source,self.target), 'Confirmation address mismatch')
                wire.check(not frame.negative, 'Negative cEMI send confirmation')
                wire.check(frame.tpdu in pending, 'Unmatched cEMI confirmation')
                pending.remove(frame.tpdu)
            else:
                wire.check(
                    frame.code == cemi.IND and (frame.source, frame.destination) == (self.target, self.source),
                    'Indication address/code mismatch',
                )
                if frame.tpdu == cemi.control(cemi.DISCONNECT):
                    self.connected = False
                    raise ConnectionError('Peer disconnected')  # i18n-ok: technical
                if len(frame.tpdu)==1:
                    expected = cemi.control(cemi.ACK,self.tx_sequence)
                    wire.check(
                        numbered and frame.tpdu == expected and not acknowledged,
                        'Wrong, duplicate or negative transport ACK',
                    )
                    acknowledged = True
                else:
                    seq, incoming = cemi.data(frame.tpdu)
                    wire.bounded(incoming,self.capacity.response_limit)
                    if seq == self.rx_sequence:
                        wire.check(response and packet is None, 'Unexpected application response')
                        self.rx_sequence = (seq+1)&15
                        self.last_response = (seq,incoming)
                        packet = incoming
                    else:
                        wire.check(self.last_response == (seq,incoming), 'Unexpected/reused response sequence')
                    pending.append(await self._send(cemi.control(cemi.ACK,seq)))
            if not pending and acknowledged and (packet is not None or not response) and self.channel.inbound.empty():
                if numbered: self.tx_sequence = (self.tx_sequence+1)&15
                return packet
        raise wire.APDUError('Transport frame budget exhausted')  # i18n-ok: technical

    async def _apdu(self, raw, *, response=True):
        wire.bounded(raw,self.capacity.request_limit)
        return await self._exchange_tpdu(cemi.connected(raw,self.tx_sequence),response=response,numbered=True)

    async def _request(self, request, *, width=None):
        raw = wire.encode_request(request,limit=self.capacity.request_limit)
        needs_response = request['service'] not in wire.MEMORY_WRITES or self.memory_verify_mode
        packet = await self._apdu(raw,response=needs_response)
        result = wire.decode_response(
            request,
            packet,
            element_width=width,
            limit=self.capacity.response_limit,
            verify_mode=self.memory_verify_mode,
        )
        return {
            **request,
            'data': result,
            '_apdu': {'request_hex': raw.hex(), 'response_hex': packet.hex() if packet is not None else None},
        }

    async def _description(self,obj,pid):
        reply = await self._request({'service':'Description','object_index':obj,'property_id':pid})
        desc = PropertyDescription.parse(reply['data'])
        self.descriptions[obj,pid] = desc
        return desc

    async def _property(self,obj,pid,start=1,count=1):
        desc = self.descriptions[obj,pid]
        desc.authorize(start,count)
        requests = wire.property_read_requests(obj,pid,start,count,element_width=desc.width,capacity=self.capacity)
        return b''.join([(await self._request(r,width=2 if start==0 else desc.width))['data'] for r in requests])

    async def _identity(self):
        descriptor = await self._apdu(bytes.fromhex('0300'))
        wire.check(len(descriptor)==4 and descriptor[:2]==bytes.fromhex('0340'), 'Descriptor response mismatch')
        desc = await self._description(0,71)
        wire.check(desc.pdt==4 and 0 < desc.max_count <=256, 'Invalid identity IO list')
        count = int.from_bytes(await self._property(0,71,start=0),'big')
        wire.check(0 < count <=desc.max_count, 'Invalid identity IO count')
        data = await self._property(0,71,count=count)
        apps = [i for i in range(count) if data[i*2:i*2+2]==b'\x00\x03']
        wire.check(len(apps)==1, 'Ambiguous application object for identity')
        desc = await self._description(apps[0],13)
        wire.check(desc.pdt==21 and desc.max_count==1, 'Invalid application identity property')
        return descriptor[2:]+await self._property(apps[0],13)

    async def exchange(self, request):
        async with asyncio.timeout(self.timeout):
            async with self.lock:
                service = request['service']
                wire.check(not self.failed or service=='Disconnect', 'Failed session cannot continue')
                try:
                    if service=='Connect':
                        wire.check(not self.connected, 'Already connected')
                        self.epoch += 1
                        self.tx_sequence = self.rx_sequence = 0
                        self.last_response = None
                        self.descriptions.clear()
                        await self._exchange_tpdu(cemi.control(cemi.CONNECT))
                        self.connected = True
                        return {**request,'data':b''}
                    if service=='Disconnect':
                        try: await self._exchange_tpdu(cemi.control(cemi.DISCONNECT))
                        finally: self.connected = False
                        return {**request,'data':b''}
                    wire.check(self.connected, 'No connected management session')
                    if service=='Identity': return {**request,'data':await self._identity()}
                    if service=='Restart':
                        await self.channel.restart_model()
                        await self._exchange_tpdu(cemi.control(cemi.DISCONNECT))
                        self.connected = False
                        return {**request,'data':b''}
                    desc = self.descriptions.get((request.get('object_index'),request.get('property_id')))
                    width = 2 if service=='ObjectType' else (desc.width if desc else None)
                    reply = await self._request(request,width=width)
                    if service=='Description':
                        self.descriptions[request['object_index'], request['property_id']] = PropertyDescription.parse(
                            reply['data']
                        )
                    return reply
                except (Exception,asyncio.CancelledError):
                    self.failed = True
                    raise

    def close(self):
        self.connected = False
        self.channel.close()


class ConnectedManagementAdapter(ConnectedManagementCore):
    """Historical strict facade: only the two original offline channel types."""

    def __init__(self, channel, *, source='0.0.240', target='1.1.7', capacity=None,
                 memory_verify_mode=False, timeout=.25, max_frames=128):
        wire.check(type(channel) in {SimulatedCemiLink,ScriptedCemiLink}, 'Only offline cEMI channels are supported')
        super().__init__(channel, source=source, target=target, capacity=capacity,
                         memory_verify_mode=memory_verify_mode, timeout=timeout, max_frames=max_frames)


async def simulate_transport_archive(raw, *, memory_verify_mode=False,
                                     faults=(), capacity=None, timeout=.25, object_indices=None):
    image,contract = archive_input(raw)
    device = SimulatedSystemBDevice(
        memory_verify_mode=memory_verify_mode, capacity=capacity, object_indices=object_indices
    )
    channel = SimulatedCemiLink(device,faults=faults)
    adapter = ConnectedManagementAdapter(
        channel, capacity=device.capacity, memory_verify_mode=memory_verify_mode, timeout=timeout
    )
    engine = DownloadWorkflow(image,adapter,timeout,contract=contract,capacity=device.capacity,
                              memory_verify_mode=memory_verify_mode)
    report = engine.report
    report.update(format='knxplain-connected-download-simulation',simulation_only=True,
                  model_configuration={'object_indices':dict(device.object_indices)},
                  limitations=['Offline cEMI bytes only, no KNXnet/IP or physical transport proof',
                               'Device-generated eight-byte MCBs modeled locally; no hardware conformance',
                               'Restart remains an explicit out-of-band model action',
                               'Epoch is local queue attribution, not a wire transaction identifier'])
    try:
        return await engine.run()
    finally:
        adapter.close()
        report['transport_trace'] = channel.trace
        report['synthetic_actions'] = channel.synthetic_actions
        report['channel_closed'] = channel.closed
        if report['success'] and any(channel.counts.get(f.service,0)<f.occurrence for f in faults):
            report['success'] = False
            engine.record_error(wire.APDUError('Requested transport fault was not exercised'))
            report['state_uncertain'] = report['mutation_attempted']
