"""The direct download adapter of the virtual configuration device."""
from __future__ import annotations
import asyncio
from knxplain.transport import apdu as wire
from knxplain.downloads.engine import require
from knxplain.simulation.virtual_device import VirtualDevice, VirtualFault
from knxplain.i18n import t


class VirtualDownloadAdapter:
    """APCI/data round trip bound to this independent persistent device only."""

    def __init__(self, device, *, faults=()):
        require(type(device) is VirtualDevice, 'Only the virtual configuration device is supported')
        self.device = device
        self.closed = False
        self.expected_context = None
        self.faults = tuple(faults)
        require(all(type(f) is VirtualFault for f in self.faults), 'Invalid virtual faults')
        self.counts = {}

    async def exchange(self, request):
        require(not self.closed, 'Virtual adapter closed')
        service = request['service']
        self.counts[service] = self.counts.get(service, 0) + 1
        fault = next((f for f in self.faults if f.service == service
                      and f.occurrence == self.counts[service]), None)
        if fault and fault.kind == 'reject':
            raise ValueError(t("Injected virtual negative response"))
        response = await self._exchange(request)
        if fault:
            if fault.kind == 'timeout_after_apply':
                await asyncio.Future()
            elif fault.kind == 'wrong_target':
                response['object_index'] = 255
            elif fault.kind == 'corrupt':
                if '_apdu' in response:
                    raw = bytes.fromhex(response['_apdu']['response_hex'])
                    response['_apdu']['response_hex'] = (raw[:-1] + bytes([raw[-1] ^ 255])).hex()
                else:
                    response['data'] += b'!'
        return response

    async def _exchange(self, request):
        service = request['service']
        if service == 'Connect':
            self.device.connect(self)
            if self.expected_context is not None:
                epoch, revision = self.expected_context
                if (self.device.state['epoch'], self.device.state['revision']) != (epoch, revision):
                    self.device.disconnect(self)
                    raise ValueError(t("Virtual revision changed before connection"))
            return {**request, 'data': b''}
        if service == 'Disconnect':
            self.device.disconnect(self)
            return {**request, 'data': b''}
        if service not in wire.SUPPORTED:
            return {**request, 'data': self.device.dispatch(request, self)}
        packet = wire.encode_request(request)
        decoded = wire.decode_request(packet)
        if decoded['service'] == 'WriteProperty' and decoded['property_id'] == 5:
            decoded['service'] = 'LoadEvent'
        data = self.device.dispatch(decoded, self)
        response = wire.encode_response(request, data, verify_mode=bool(self.device.control & 4))
        # Reconnect after local completion must see this execution's new revision.
        if service in wire.MEMORY_WRITES:
            self.expected_context = (self.device.state['epoch'], self.device.state['revision'])
        return {**request, 'data': data, '_apdu': {'request_hex': packet.hex(),
                'response_hex': response.hex() if response is not None else None}}

    def close(self):
        self.device.disconnect(self)
        self.closed = True
