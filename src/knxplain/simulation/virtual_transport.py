"""Strict local cEMI wrappers for the persistent virtual configuration device.

Uses the existing shared byte transport engine. Neither the historical adapter
nor Schneider peer accepts this new channel/model type. No network transport.
"""
from knxplain.transport import apdu as wire
from knxplain.simulation.transport import _CemiPeerCore, TransportFault
from knxplain.simulation.virtual_device import IDENTITY, VirtualDevice
from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter


class _ModelPeer:
    mask_version = int.from_bytes(IDENTITY[:2], 'big')

    def __init__(self, device, faults):
        self.adapter = VirtualDownloadAdapter(device, faults=faults)
        self.capacity = wire.APDUCapacity()

    async def exchange(self, request):
        if request['service'] == 'RestartModel':
            request = {**request, 'service': 'Restart'}
        return await self.adapter.exchange(request)

    def close_connection(self):
        self.adapter.close()


class VirtualCemiLink(_CemiPeerCore):
    def __init__(self, device, *, faults=(), model_faults=()):
        wire.check(type(device) is VirtualDevice, 'Only the persistent virtual device is supported')
        wire.check(all(type(f) is TransportFault for f in faults), 'Invalid virtual transport faults')
        self.model = device
        peer = _ModelPeer(device, model_faults)
        self.model_adapter = peer.adapter
        super().__init__(peer, faults=faults)
