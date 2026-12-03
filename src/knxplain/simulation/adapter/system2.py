"""Local adapter over the System 2 (ETS ManagementModel Bcu2) device model."""
from knxplain.downloads.engine import require
from knxplain.simulation.adapter.system7 import System7Adapter
from knxplain.simulation.system2 import System2Device


class System2Adapter(System7Adapter):
    def __init__(self, device):
        require(type(device) is System2Device, 'Only local System 2 model accepted')
        self.device = device
