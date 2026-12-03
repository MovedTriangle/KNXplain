"""Capture-initialized local programming contexts, without real adapters."""
from dataclasses import dataclass

from knxplain.configuration.reader import read_configuration
from knxplain.i18n import t
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.simulation.coupler import CouplerDevice, CouplerExecution
from knxplain.simulation.system7 import System7Execution
from knxplain.simulation.system1 import System1Execution
from knxplain.simulation.system2 import System2Execution
from knxplain.simulation.system300 import System300Execution
from knxplain.simulation.system_b import SystemBExecution, SystemBDevice
from knxplain.simulation.adapter.system_b import SystemBAdapter
from knxplain.downloads.partial_context import PartialSource
from knxplain.simulation.adapter.simulator import SimulatorAdapter


@dataclass(frozen=True)
class OfflineSystem7Execution(System7Execution):
    serial_number: str | None = None
    download_mode: str = 'full'

    def __post_init__(self):
        if self.download_mode != 'full':
            raise ValueError(t("The local System 7 job path supports only complete sequences so far."))

    def local_device(self):
        """Device model and reader of the offline job; the device answers reads itself."""
        device = self.local_types()[0](self)
        return device, device, None

    def local_adapter(self, device):
        return self.local_types()[1][0](device)


@dataclass(frozen=True)
class OfflineSystemBExecution(PartialSource, SystemBExecution):
    serial_number: str | None = None
    download_mode: str = 'full'

    def local_device(self):
        """Device model, reader and partial execution of the offline job; partial modes start from the baseline."""
        from knxplain.simulation.system_b_reading import SystemBReading
        partial = self.partial() if self.download_mode != 'full' else None
        if partial is not None:
            app, original, _ = partial.source()
            device = SystemBDevice(SystemBExecution(partial.archive))
        else:
            app, original = self.source()
            device = SystemBDevice(self)
        return device, SystemBReading(device, app, original), partial

    def local_adapter(self, device):
        return SystemBAdapter(device)

    def snapshot_regions(self, source, expected):
        """Fresh readers also capture the System-B group-object memory; older snapshots stored the exact same
        bytes only as PID23, so that segment is checked against the expected group object table instead."""
        from knxplain.configuration.captured_regions import memory_regions
        group = expected.get('group_object_table')
        old_groups = [s for s in expected.get('segments', []) if s.get('object_index') == 3]

        def skip(segment):
            if old_groups or not group or segment.get('object_index') != 3 or segment.get('offset', 0) != 0:
                return False
            if segment['data_hex'] != group['count'].to_bytes(2, 'big').hex() + group['data_hex']:
                raise ValueError(t("The group object memory differs from the saved state."))
            return True
        return memory_regions(source, ('segments', 'table_segments'), skip)

    def check_group_objects(self, snapshot, expected):
        def group(source):
            record = source.get('group_object_table')
            return None if record is None else (record['count'], record['data_hex'])
        if group(snapshot) != group(expected):
            raise ValueError(t("The group object table changed."))

    def difference_baseline(self, snapshot, *, device_id):
        """Baseline of the offline readback for later difference plans; simulation only."""
        from knxplain.downloads.differential import baseline_state, digest
        return baseline_state(
            self.candidate(),
            device_id=device_id,
            observed_snapshot=snapshot,
            session={
                'connection_epoch': 'offline-readback:' + digest(snapshot),
                'route_evidence_digest': 'local-model-only',
                'simulation_only': True,
                'apdu_capacity': {'request_limit': 16, 'response_limit': 16},
            },
        )


@dataclass(frozen=True)
class OfflineSystem2Execution(OfflineSystem7Execution, System2Execution):
    """The System 7 offline job with the BCU2 execution, device and adapter (System2Execution.local_types)."""


@dataclass(frozen=True)
class OfflineSystem1Execution(OfflineSystem7Execution, System1Execution):
    """The System 7 offline job with the BCU1 execution, device and adapter (System1Execution.local_types)."""


@dataclass(frozen=True)
class OfflineSystem300Execution(OfflineSystem7Execution, System300Execution):
    """The System 7 offline job with the System 300 execution, device and adapter (System300Execution.local_types)."""


@dataclass(frozen=True)
class OfflineCouplerExecution(CouplerExecution):
    """Offline job of a coupler: only the group filter table, full download, local coupler model."""
    serial_number: str | None = None
    download_mode: str = 'full'

    def __post_init__(self):
        if self.download_mode != 'full':
            raise ValueError(t("The local coupler job path knows only the complete sequence."))

    def local_device(self):
        device = CouplerDevice(self)
        return device, device, None


class OfflineProgrammingBackend:
    simulated = True
    xknx = None

    def __init__(self, context):
        from knxplain.programming.execution_registry import offline_executions
        if type(context) not in offline_executions():
            raise ValueError(t("Only an offline programming context is accepted."))
        self.context = context
        self.application, self.original = context.source()
        self.device, self.reader, self.partial = context.local_device()

    def require_context(self, context):
        if context != self.context:
            raise ValueError(t("The local programming context changed."))

    async def identity(self, context):
        self.require_context(context)
        return {'simulated': True, 'address': self.original['address'],
                'serial_number': context.serial_number, 'hardware_verified': False}

    async def acquire(self, context):
        self.require_context(context)
        if isinstance(context, OfflineCouplerExecution):
            return await self.device.reading()
        return await read_configuration(
            self.reader, self.original['address'], self.application, self.original['product_sha256']
        )

    async def execute(self, context, journal):
        self.require_context(context)
        if isinstance(context, OfflineCouplerExecution):
            return self.device.run(context.candidate()['bound_load_plan'], journal)
        if self.partial is not None:
            adapter = SimulatorAdapter(self.device)
            workflow = DownloadWorkflow(self.partial.candidate(), adapter, .25,
                contract=self.partial.contract(), partial_context=self.partial, capacity=self.device.capacity)
        else:
            adapter = context.local_adapter(self.device)
            workflow = DownloadWorkflow(context.candidate(), adapter, .25,
                contract=context.contract(), archive_context=context)
        workflow.report.update(simulation_only=True, hardware_verified=False, written=False,
            model_assumptions=[
                'Parameter bytes and tables initialize from the verified capture, not desired values',
                'Uncaptured System-B standard properties retain explicit zero-valued model fixtures',
                'Uncaptured table allocation addresses are local model choices, not hardware observations',
                'Load transitions and device CRC generation are simulated; no hardware timing verified'])
        try:
            return await workflow.run()
        finally:
            adapter.close()

    async def diagnose(self, context):
        self.require_context(context)
        return {'read_only': True, 'simulated': True, 'address': self.original['address'],
                'properties': [{'object_index': obj, 'property_id': 5, 'count': 1,
                                'data_hex': bytes([state]).hex()}
                               for obj, state in self.device.states.items()]}
