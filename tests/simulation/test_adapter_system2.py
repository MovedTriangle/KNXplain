"""The adapter of the BCU2 model accepts exactly that model."""
import pytest

from knxplain.configuration import decoding
from knxplain.downloads.engine import SimulationError
from knxplain.products import application
from knxplain.simulation.adapter.system2 import System2Adapter
from knxplain.simulation.system2 import System2Device, System2Execution
from knxplain.simulation.system7 import System7Device, System7Execution
from simulation.system7_data import styled_definition, system2_archive, system7_archive


@pytest.fixture(autouse=True)
def ets_mask_file(monkeypatch):
    decoding._CACHE.clear()
    monkeypatch.setattr(application, 'bundled_mask_definition',
                        styled_definition(application.bundled_mask_definition))


class TestSystem2Adapter:
    def test_the_adapter_holds_the_model_and_closes_it(self):
        model = System2Device(System2Execution(system2_archive()))
        adapter = System2Adapter(model)
        model.connected = True

        adapter.close()

        assert adapter.device is model and model.connected is False

    def test_the_system_7_model_is_refused(self):
        model = System7Device(System7Execution(system7_archive()))

        with pytest.raises(SimulationError):
            System2Adapter(model)
