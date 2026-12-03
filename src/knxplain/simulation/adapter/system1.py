"""Local adapter over the System 1 (ETS ManagementModel Bcu1) device model."""
from knxplain.downloads.engine import require
from knxplain.simulation.adapter.system7 import System7Adapter
from knxplain.simulation.system1 import System1Device


class System1Adapter(System7Adapter):
    def __init__(self, device):
        require(type(device) is System1Device, 'Only local System 1 model accepted')
        self.device = device
