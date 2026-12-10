"""Local adapters over the System 7 (mask 0705, ETS profile BimM112) device model: direct and over cEMI."""
import json
from knxplain.downloads.engine import DownloadWorkflow, require
from knxplain.downloads.markers import accepted_after_restart
from knxplain.transport import apdu as wire
from knxplain.simulation.system7 import System7CemiLink, System7Device, System7Execution
from knxplain.simulation.adapter.management import ConnectedManagementCore


class System7Adapter:
    def __init__(self,device):
        require(type(device) is System7Device,'Only local memory-mapped model accepted')
        self.device=device

    async def exchange(self,request):
        if request['service'] not in wire.SUPPORTED:return {**request,'data':self.device.execute(request)}
        packet=wire.encode_request(request,limit=16)
        decoded=wire.decode_request(packet,limit=16)
        data=self.device.execute(decoded)
        response=wire.encode_response(decoded,data,limit=16)
        return {
            **request,
            'data': data,
            '_apdu': {'request_hex': packet.hex(), 'response_hex': response.hex() if response is not None else None},
        }

    def close(self):self.device.connected=False


class System7CemiAdapter(ConnectedManagementCore):
    def __init__(self,channel):
        require(type(channel) is System7CemiLink,'Only local System7 cEMI link accepted')
        self.device=channel.model
        super().__init__(channel,target=self.device.original['address'])


async def simulate_system7_archive(raw,*,parameters=None,cemi=False,load_context=None):
    context = System7Execution(
        raw,
        tuple(sorted((parameters or {}).items())),
        json.dumps(load_context, sort_keys=True) if load_context is not None else '',
    )
    device=System7Device(context)
    channel=System7CemiLink(device) if cemi else None
    adapter=System7CemiAdapter(channel) if channel is not None else System7Adapter(device)
    engine=DownloadWorkflow(context.candidate(),adapter,.25,contract=context.contract(),archive_context=context)
    engine.report.update(
        simulation_only=True,
        hardware_verified=False,
        execution_plan_preparations=context.candidate()['bound_load_plan']['native_execution_preparation'],
        model_assumptions=[
            'Hardware type uses the captured PID78 when present; otherwise an explicit recipe-derived fixture',
            'Diagnostic supplemental bytes initialize only the local peer; they are not verified candidate data',
            'Captured custom properties initialize read-only local fixtures; absent properties are not invented',
            'System7 state transitions and device-generated CRCs are modeled, not hardware observations',
        ],
        m112_control_size=11,
    )
    try:
        report=await engine.run()
        if report['success']:
            from knxplain.configuration.reader import read_configuration
            from knxplain.configuration.decoding import decode_snapshot
            app,original=context.source()
            fresh=await read_configuration(device,original['address'],app,original['product_sha256'])
            decoded=decode_snapshot(app,fresh,address=original['address'],product_sha256=original['product_sha256'])
            report['fresh_readback_complete']=fresh['complete']
            report['derived_parameter_segments']=[]
            for segment in engine.image.get('parameter_segment_preparation',{}).get('segments',[]):
                observed=[s for s in fresh.get('segments',[])+fresh.get('supplemental_segments',[])
                    if s['address']==segment['address'] and s['size']==segment['size']]
                require(len(observed)==1,'Missing fresh readback for derived parameter segment')
                read=observed[0];actual=bytes.fromhex(read['data_hex']);desired=bytes.fromhex(segment['data_hex'])
                mask=bytes.fromhex(segment['write_mask_hex'])
                reset=accepted_after_restart(engine.image.get('application'),segment['address'],segment['size'],
                                             segment['data_hex'])-{segment['data_hex']}
                require(read['data_hex'] in reset or all((a^b)&m==0 for a,b,m in zip(actual,desired,mask)),
                        'Derived parameter readback mismatch')
                report['derived_parameter_segments'].append(
                    {
                        **segment,
                        'readback_hex': read['data_hex'],
                        'readback_source': 'fresh_configuration_reader',
                        'mapping_verified': read.get('mapping_verified', True),
                    }
                )
            report['fresh_parameter_values']={key:decoded['values'].get(key) for key in parameters or {}}
            require(
                all(report['fresh_parameter_values'][key] == value for key, value in (parameters or {}).items()),
                'System7 fresh parameter mismatch',
            )
        return report
    finally:
        adapter.close()
        if channel is not None:
            engine.report.update(
                transport_trace=channel.trace,
                channel_closed=channel.closed,
                synthetic_actions=channel.synthetic_actions,
            )
