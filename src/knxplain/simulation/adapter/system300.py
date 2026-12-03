"""Local adapter over the System 300 (ETS ManagementModel PropertyBased) device model."""
from knxplain.downloads.engine import require
from knxplain.simulation.adapter.system7 import System7Adapter
from knxplain.simulation.system300 import System300Device


class System300Adapter(System7Adapter):
    def __init__(self, device):
        require(type(device) is System300Device, 'Only local System 300 model accepted')
        self.device = device
