"""The cEMI adapter of the virtual configuration device."""
import asyncio

import pytest

from knxplain.simulation.adapter.virtual_cemi import VirtualCemiAdapter
from knxplain.simulation.virtual_device import VirtualFault
from knxplain.simulation.virtual_transport import VirtualCemiLink
from knxplain.transport import apdu as wire
from knxplain.transport import cemi
from simulation.virtual_data import device


class TestAdapter:
    def test_is_bound_to_the_channel_and_the_virtual_address(self, tmp_path):
        link = VirtualCemiLink(device(tmp_path))
        adapter = VirtualCemiAdapter(link)
        assert adapter.channel is link and adapter.device is link.model
        assert adapter.target == cemi.address('15.15.250')
        assert (adapter.timeout, adapter.memory_verify_mode) == (.25, False)

    def test_options(self, tmp_path):
        adapter = VirtualCemiAdapter(VirtualCemiLink(device(tmp_path)), timeout=2, memory_verify_mode=True)
        assert (adapter.timeout, adapter.memory_verify_mode) == (2, True)

    def test_only_the_bound_virtual_channel_is_accepted(self, tmp_path):
        class Other(VirtualCemiLink):
            pass
        with pytest.raises(wire.APDUError):
            VirtualCemiAdapter(Other(device(tmp_path)))

    def test_shares_state_with_the_model_adapter(self, tmp_path):
        fault = VirtualFault('Connect', 'reject', 9)
        link = VirtualCemiLink(device(tmp_path), model_faults=(fault,))
        adapter = VirtualCemiAdapter(link)
        adapter.expected_context = ('e', 1)
        assert link.model_adapter.expected_context == ('e', 1) and adapter.expected_context == ('e', 1)
        adapter.expected_context = None
        asyncio.run(link.model_adapter.exchange({'service': 'Connect'}))
        assert adapter.counts == {'Connect': 1} and adapter.faults == (fault,)
