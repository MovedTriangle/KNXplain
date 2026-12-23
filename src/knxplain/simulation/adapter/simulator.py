"""The in-memory simulator adapter of the download workflow and its rehearsal. No bus imports."""
from __future__ import annotations
import asyncio
from knxplain.downloads.engine import DownloadWorkflow, SimulationError, require
from knxplain.simulation.download import SimulatedSystemBDevice, simulation_input


async def simulate_archive(
    raw: bytes,
    *,
    faults=(),
    timeout=0.25,
    bases=None,
    capacity=None,
    object_indices=None,
    transition_delay=0,
    stuck_transitions=False,
    wait_policy=None,
    memory_verify_mode=False,
) -> dict:
    """Reproduce the archived image, then rehearse only the unchanged 1.1.7 case."""
    image, contract = simulation_input(raw)
    device = SimulatedSystemBDevice(
        faults,
        bases=bases,
        capacity=capacity,
        object_indices=object_indices,
        transition_delay=transition_delay,
        stuck_transitions=stuck_transitions,
        memory_verify_mode=memory_verify_mode,
    )
    return await _Rehearsal(image, device, timeout, contract=contract, wait_policy=wait_policy).run()


class SimulatorAdapter:
    """Only the in-memory model; semantic Restart never leaves this process."""

    def __init__(self, device):
        require(isinstance(device, SimulatedSystemBDevice), 'Only the in-memory simulator is supported')
        self.device = device
        # Like the real System B adapter: the workflow asks for the free-key level once per connection.
        self.free_authorize = device.free_authorize_level is not None

    async def exchange(self, request):
        model_request = {**request, 'service': 'RestartModel'} if request['service'] == 'Restart' else request
        response = await self.device.exchange(model_request)
        if request['service'] == 'Restart':
            response = {**response, 'service': 'Restart'}
        return response

    def close(self):
        self.device.close_connection()


class _Rehearsal(DownloadWorkflow):
    """Compatible simulator-only facade; all download sequencing is inherited."""

    def __init__(self, image, device, timeout, *, contract=None, wait_policy=None):
        adapter = SimulatorAdapter(device)  # Keep the strict model-only gate.
        super().__init__(image, adapter, timeout, contract=contract, capacity=device.capacity,
                         memory_verify_mode=device.requested_memory_verify_mode,
                         wait_policy=wait_policy)
        self.device = device
        self.report.update({
            'format': 'knxplain-download-simulation', 'faults': [vars(f) for f in device.faults],
            'simulation_only': True,
            'model_configuration': {'object_indices': dict(device.object_indices),
                                    'transition_delay': device.transition_delay,
                                    'stuck_transitions': device.stuck_transitions},
            'limitations': ['APCI/data bytes only; no TPCI/cEMI/transport validation',
                            'APDU capacity configured for simulator, not negotiated with hardware',
                            'identity/connection/model restart remain semantic',
                            'device-generated MCB CRCs modeled locally, no hardware proof',
                            'runtime mapping limited to unique profile object types and PropertyMappedLsms',
                            'no hardware-match, atomic capture or real restore proof'],
            'simulated_mutation_attempted': False, 'simulated_state_uncertain': False,
        })
        self.report['apdu_capacity']['source'] = 'configured_simulator'

    async def wait_state(self, obj, expected, initial, intermediate):
        # Retain the historical virtual-clock seam, including unbound calls.
        return await DownloadWorkflow.wait_state(self, obj, expected, initial, intermediate, clock=asyncio)

    async def run(self):
        require(not self._started, 'Workflow is single-use; create a fresh execution after a new preflight')
        try:
            return await super().run()
        finally:
            if self.report['success'] and any(
                self.device.counts.get(f.service, 0) < f.occurrence for f in self.device.faults
            ):
                self.report['success'] = False
                self.record_error(SimulationError('Requested fault was not exercised'))
            self.report['simulated_mutation_attempted'] = self.report.pop('mutation_attempted')
            self.report.pop('state_uncertain', None)
            self.report['simulated_state_uncertain'] = (not self.report['success'] and
                                                        self.report['simulated_mutation_attempted'])
            self.report.pop('request_count', None)
            self.report['simulated_requests'] = len(self.device.calls)
            for entry in self.report['trace']:
                if entry['service'] == 'Restart': entry['service'] = 'RestartModel'
