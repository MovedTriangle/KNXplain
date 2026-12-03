"""Offline native-profile coverage report. No gateway option or project import."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.diagnostics.archive_rehearsal import rehearse_archive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives',type=Path,nargs='+')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    report={'simulation_only':True,'written':False,'profiles':[]}
    for path in args.archives:
        try:
            raw=path.read_bytes()
            result=rehearse_archive(raw)
            run=None
            if result['mask']=='0x0705':
                from knxplain.simulation.system7 import System7Execution
                from knxplain.simulation.adapter.system7 import simulate_system7_archive
                from knxplain.configuration.image import build_image
                app,original=System7Execution(raw).source()
                image=build_image(app,original['source_snapshot'],{},address=original['address'],product_sha256=original['product_sha256'])
                plan=image['bound_load_plan']
                result['prepared_recipe_blockers']=plan['blockers']
                result['execution_plan_preparations']=plan['native_execution_preparation']
                try:run=asyncio.run(simulate_system7_archive(raw,cemi=True))
                except ValueError as error:result['full_execution_error']=str(error)
            elif result['mask']=='0x07B0':
                from knxplain.simulation.system_b import SystemBExecution
                from knxplain.simulation.adapter.system_b import simulate_system_b
                result['prepared_recipe_blockers']=SystemBExecution(raw).candidate()['bound_load_plan']['blockers']
                try:run=asyncio.run(simulate_system_b(raw,cemi=True))
                except ValueError as error:result['full_execution_error']=str(error)
            if run is not None:
                result['full_transaction_executed']=run['success']
                result['full_transaction_result']={k:run.get(k) for k in ('success','error','bytes_verified','model_assumptions','channel_closed',
                    'fresh_readback_complete','derived_parameter_segments')}
                result['source_blockers_resolved_for_execution']=run.get('execution_plan_preparations',[])
            else:
                result['execution_limit']='native_recipe_blocked' if result.get('prepared_recipe_blockers') else 'unsupported_native_execution_profile'
        except Exception as error:result={'archive':str(path),'error':{'type':type(error).__name__,'message':str(error)},'captured_memory_rehearsal_success':False}
        report['profiles'].append(result)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as stream:json.dump(report,stream,indent=2)
    for p in report['profiles']:print(p.get('address',p.get('archive')),p['captured_memory_rehearsal_success'],p.get('bytes_verified'),p.get('error'))
    return 0 if all(p['captured_memory_rehearsal_success'] for p in report['profiles']) else 1


if __name__=='__main__':raise SystemExit(main())
