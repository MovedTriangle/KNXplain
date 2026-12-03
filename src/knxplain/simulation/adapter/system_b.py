"""Local adapters over the native System B device model: direct and over cEMI."""
from knxplain.downloads.engine import DownloadWorkflow, require
from knxplain.simulation.system_b import SystemBCemiLink, SystemBDevice, SystemBExecution
from knxplain.simulation.adapter.management import ConnectedManagementCore


class SystemBAdapter:
    def __init__(self,device):
        require(type(device) is SystemBDevice,'Only local native System-B model accepted')
        self.device=device

    async def exchange(self,request):
        mapped={**request,'service':'RestartModel'} if request['service']=='Restart' else request
        response=await self.device.exchange(mapped)
        if request['service']=='Restart':response={**response,'service':'Restart'}
        return response

    def close(self):self.device.close_connection()


class SystemBCemiAdapter(ConnectedManagementCore):
    def __init__(self,channel):
        require(type(channel) is SystemBCemiLink,'Only local native System-B link accepted')
        self.device=channel.device
        super().__init__(channel,target=self.device.original['address'])


async def simulate_system_b(raw,*,parameters=None,cemi=True):
    context=SystemBExecution(raw,tuple(sorted((parameters or {}).items())))
    device=SystemBDevice(context)
    channel=SystemBCemiLink(device) if cemi else None
    adapter=SystemBCemiAdapter(channel) if channel else SystemBAdapter(device)
    engine=DownloadWorkflow(context.candidate(),adapter,.25,contract=context.contract(),archive_context=context)
    engine.report.update(
        simulation_only=True,
        hardware_verified=False,
        model_assumptions=[
            'Native captured program and explicit product identities; not a physical hardware attestation',
            'Standard configuration property types follow the identifier tables; uncaptured initial values are '
            'explicit zero-valued model fixtures',
            'Native application MCB descriptor shapes may come from stable captured stamps; the model recomputes '
            'their CRC after loading',
        ],
        execution_plan_preparations=context.candidate()['bound_load_plan']['native_execution_preparation'],
        source_recipe_blockers=device.original['bound_load_plan']['blockers'],
    )
    try:return await engine.run()
    finally:
        adapter.close()
        if channel is not None:
            engine.report.update(
                channel_closed=channel.closed,
                transport_trace=channel.trace,
                synthetic_actions=channel.synthetic_actions,
            )
