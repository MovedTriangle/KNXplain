"""The adapter of the BCU1 model accepts exactly that model."""
import pytest

from knxplain.configuration import decoding
from knxplain.downloads.engine import SimulationError
from knxplain.simulation.adapter.system1 import System1Adapter
from knxplain.simulation.system1 import System1Device, System1Execution
from knxplain.simulation.system7 import System7Device, System7Execution
from simulation.system7_data import system1_archive, system7_archive


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


class TestSystem1Adapter:
    def test_a_request_reaches_the_model(self):
        model = System1Device(System1Execution(system1_archive()))
        adapter = System1Adapter(model)

        response = adapter.device.execute({'service': 'Connect'})

        assert response == b'' and adapter.device is model

    def test_the_system_7_model_is_refused(self):
        model = System7Device(System7Execution(system7_archive()))

        with pytest.raises(SimulationError):
            System1Adapter(model)

    def test_closing_disconnects_the_model(self):
        model = System1Device(System1Execution(system1_archive()))
        model.connected = True

        System1Adapter(model).close()

        assert model.connected is False
