"""Partial rehearsal on an independently full-loaded local model only."""
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.i18n import t
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.downloads.partial import PartialExecution


async def simulate_partial_archive(raw, *, mode='par', patches=(), transport=False, timeout=.25,
                                   faults=(), device_setup=None):
    context = PartialExecution(raw, mode, tuple(patches))
    _, original, contract = context.source()
    device = SimulatedSystemBDevice()
    seeded = await DownloadWorkflow(original, SimulatorAdapter(device), timeout,
                                    contract=contract, capacity=device.capacity).run()
    if not seeded['success']:
        raise ValueError(t("Local baseline rehearsal failed: {error}", error=seeded['error']))
    if device_setup is not None:
        device_setup(device)  # Test fixture seam; never accepts a real adapter.
    device.calls.clear()
    device.counts.clear()
    device.faults = tuple(faults)
    channel = None
    if transport:
        from knxplain.simulation.transport import SimulatedCemiLink
        from knxplain.simulation.adapter.management import ConnectedManagementAdapter
        channel = SimulatedCemiLink(device)
        adapter = ConnectedManagementAdapter(channel, capacity=device.capacity, timeout=timeout)
    else:
        adapter = SimulatorAdapter(device)
    engine = DownloadWorkflow(context.candidate(), adapter, timeout, contract=context.contract(),
        capacity=device.capacity, partial_context=context)
    engine.report.update(simulation_only=True, baseline_origin='local full rehearsal of verified archive',
                         hardware_verified=False, offline_byte_patches=[list(x) for x in patches])
    try:
        return await engine.run()
    finally:
        adapter.close()
        if channel is not None:
            engine.report.update(channel_closed=channel.closed, transport_trace=channel.trace,
                                 synthetic_actions=channel.synthetic_actions)
