"""The cEMI adapter of the virtual configuration device."""
from knxplain.transport import apdu as wire
from knxplain.simulation.virtual_device import ADDRESS
from knxplain.simulation.virtual_transport import VirtualCemiLink
from knxplain.simulation.adapter.management import ConnectedManagementCore


class VirtualCemiAdapter(ConnectedManagementCore):
    def __init__(self, channel, *, timeout=.25, memory_verify_mode=False):
        wire.check(type(channel) is VirtualCemiLink, 'Only the bound virtual cEMI channel is supported')
        self.device = channel.model
        super().__init__(channel, target=ADDRESS, timeout=timeout, memory_verify_mode=memory_verify_mode)

    @property
    def expected_context(self):
        return self.channel.model_adapter.expected_context

    @expected_context.setter
    def expected_context(self, value):
        self.channel.model_adapter.expected_context = value

    @property
    def counts(self):
        return self.channel.model_adapter.counts

    @property
    def faults(self):
        return self.channel.model_adapter.faults
