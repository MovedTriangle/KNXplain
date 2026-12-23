"""The adapter of the System 300 model accepts exactly that model."""
import pytest

from knxplain.configuration import decoding
from knxplain.downloads.engine import SimulationError
from knxplain.simulation.adapter.system300 import System300Adapter
from knxplain.simulation.system300 import System300Device, System300Execution
from knxplain.simulation.system7 import System7Device, System7Execution
from simulation.system7_data import legacy_archive, system7_archive


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


class TestSystem300Adapter:
    def test_the_adapter_holds_the_model_and_closes_it(self):
        model = System300Device(System300Execution(legacy_archive()))
        adapter = System300Adapter(model)
        model.connected = True

        adapter.close()

        assert adapter.device is model and model.connected is False

    def test_the_system_7_model_is_refused(self):
        model = System7Device(System7Execution(system7_archive()))

        with pytest.raises(SimulationError):
            System300Adapter(model)
