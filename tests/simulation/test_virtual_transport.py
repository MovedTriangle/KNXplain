"""The local cEMI channel of the persistent virtual device."""
import asyncio

import pytest

from knxplain.simulation.transport import TransportFault
from knxplain.simulation.virtual_device import VirtualDevice, VirtualFault
from knxplain.simulation.virtual_transport import VirtualCemiLink
from knxplain.transport import apdu as wire
from simulation.virtual_data import device


class TestChannel:
    def test_binds_one_model_and_its_adapter(self, tmp_path):
        model = device(tmp_path)
        fault, model_fault = TransportFault('Connect', 'nak'), VirtualFault('Connect', 'reject')
        link = VirtualCemiLink(model, faults=[fault], model_faults=[model_fault])
        assert link.model is model and link.model_adapter.device is model
        assert link.faults == (fault,) and link.model_adapter.faults == (model_fault,)
        assert link.device.mask_version == 0x07B0
        assert type(link.device.capacity) is wire.APDUCapacity
        assert link.counts == {} and link.closed is False

    def test_has_no_faults_by_default(self, tmp_path):
        link = VirtualCemiLink(device(tmp_path))
        assert link.faults == () and link.model_adapter.faults == ()

    def test_only_the_persistent_virtual_device_is_bound(self, tmp_path):
        class Other(VirtualDevice):
            pass
        with pytest.raises(wire.APDUError):
            VirtualCemiLink(Other(tmp_path / 'device.json'))

    def test_model_faults_are_no_transport_faults(self, tmp_path):
        with pytest.raises(wire.APDUError):
            VirtualCemiLink(device(tmp_path), faults=(VirtualFault('Connect', 'reject'),))

    def test_the_synthetic_restart_reaches_the_model(self, tmp_path):
        model = device(tmp_path)
        link = VirtualCemiLink(model)

        async def restart():
            await link.device.exchange({'service': 'Connect'})
            request = {'service': 'RestartModel'}
            await link.device.exchange(request)
            return request
        assert asyncio.run(restart()) == {'service': 'RestartModel'}
        assert model.state['model_restarts'] == 1 and link.model_adapter.counts == {'Connect': 1, 'Restart': 1}

    def test_closing_the_connection_closes_the_model_adapter(self, tmp_path):
        model = device(tmp_path)
        link = VirtualCemiLink(model)
        asyncio.run(link.device.exchange({'service': 'Connect'}))
        link.device.close_connection()
        assert link.model_adapter.closed is True and model.owner is None
