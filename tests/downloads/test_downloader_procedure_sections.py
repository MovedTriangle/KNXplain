import asyncio
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from knxplain.downloads.plan import compile_load_plan
from knxplain.downloads.error_policy import ControlError, operation_scope
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from simulation.test_download_core import workflow
from configuration.test_download_plan import application


def test_module_merge_order_and_explicit_relocations_are_reproducible():
    app=application('',style='MergedProcedure',profile='''<MaskVersion><HawkConfigurationData><Procedures><Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote"><LdCtrlConnect/><LdCtrlMerge MergeId="4"/><LdCtrlRestart/></Procedure></Procedures></HawkConfigurationData></MaskVersion>''')
    definition=E.SubElement(E.SubElement(app.program,'ModuleDefs'),'ModuleDef',Id='D')
    static=E.SubElement(definition,'Static');procedure=E.SubElement(E.SubElement(static,'LoadProcedures'),'LoadProcedure',MergeId='4')
    E.SubElement(procedure,'LdCtrlWriteMem',Address='4096',Size='1',InlineData='01')
    E.SubElement(definition,'Dynamic')
    dynamic=E.SubElement(app.program,'Dynamic')
    E.SubElement(dynamic,'Module',Id='M-1',RefId='D');E.SubElement(dynamic,'Module',Id='M-2',RefId='D')
    image={'load_context':{'module_load_context':{'__module__:M-1':{'offset':0},'__module__:M-2':{'offset':16}}}}
    plan=compile_load_plan(app,image)
    assert not plan['blockers']
    assert [o['attributes']['Address'] for o in plan['operations'] if o['operation']=='LdCtrlWriteMem']==['4096','4112']
    assert compile_load_plan(app,{})['blockers'][0]['code']=='module_load_context_missing'


def run_with_two_restart_sections(lost):
    """The report and the device of a run whose plan restarts twice; with lost the restart answer never arrives."""
    device=SimulatedSystemBDevice();inner=SimulatorAdapter(device)
    class Adapter:
        async def exchange(self,request):
            response=await inner.exchange(request)
            if lost and request['service']=='Restart':await asyncio.Future()
            return response
        def close(self):inner.close()
    engine=workflow(Adapter(),timeout=.02)
    ops=engine.image['bound_load_plan']['operations']
    ops[-1:-1]=[{'operation':'LdCtrlRestart','attributes':{}},{'operation':'LdCtrlConnect','attributes':{}}]
    for n,op in enumerate(ops):op['index']=n
    return asyncio.run(engine.run()),device


def test_multiple_restart_sections_recheck_identity():
    report,device=run_with_two_restart_sections(lost=False)
    assert report['success'],report['error']
    assert sum(r['service']=='RestartModel' for r in device.calls)==2


def test_multiple_restart_sections_never_repeat_a_lost_completion():
    report,device=run_with_two_restart_sections(lost=True)
    assert not report['success'] and report['state_uncertain']
    assert sum(r['service']=='RestartModel' for r in device.calls)==1
    assert sum(r['service']=='Connect' for r in device.calls)==1


@pytest.fixture
def ignoring_compare():
    """A stub engine and a compare operation whose error policy ignores a CompareMismatch."""
    engine=SimpleNamespace(error_maps=[(7,1,2)],report={},index=4)
    op={'operation':'LdCtrlCompareMem','error_policy':[{'Cause':'CompareMismatch','Ignore':'true'}]}
    return engine,op


def raise_in_scope(engine,op,error):
    async def run():
        async with operation_scope(engine,op):raise error
    asyncio.run(run())


def test_error_policy_ignores_a_positive_compare_mismatch(ignoring_compare):
    engine,op=ignoring_compare
    raise_in_scope(engine,op,ControlError('CompareMismatch','known mismatch',code=1,control_filter=7))
    assert engine.report['ignored_control_errors'][0]['code']==2


@pytest.mark.parametrize('error',[TimeoutError('unknown delivery'),ConnectionError('lost connection')],
                         ids=['timeout','connection loss'])
def test_error_policy_never_ignores_an_unknown_delivery_or_a_lost_connection(ignoring_compare,error):
    engine,op=ignoring_compare
    with pytest.raises(type(error)):
        raise_in_scope(engine,op,error)


def test_error_policy_never_ignores_a_mismatch_of_a_write_operation(ignoring_compare):
    engine,op=ignoring_compare
    with pytest.raises(ControlError):
        raise_in_scope(engine,{**op,'operation':'LdCtrlWriteMem'},ControlError('CompareMismatch','mutation'))


@pytest.mark.parametrize('changed_identity,success',[(False,True),(True,False)])
def test_slow_restart_requires_fresh_identity_without_repeating_the_write_phase(changed_identity,success):
    device=SimulatedSystemBDevice();inner=SimulatorAdapter(device)
    class Adapter:
        async def exchange(self,request):
            response=await inner.exchange(request)
            if request['service']=='Restart':
                await asyncio.sleep(0)  # the restart answer arrives on a later event-loop turn, not after wall-clock time
                if changed_identity:device.properties[4,13,1]=bytes.fromhex('0064123410')
            return response
        def close(self):inner.close()
    report=asyncio.run(workflow(Adapter(),timeout=.2).run())
    assert report['success'] is success,report['error']
    assert report['state_uncertain'] is changed_identity
    assert sum(r['service']=='RestartModel' for r in device.calls)==1


def test_declarations_and_object_cache_refresh_are_session_scoped():
    device=SimulatedSystemBDevice();engine=workflow(SimulatorAdapter(device))
    operations=engine.image['bound_load_plan']['operations']
    operations[1:1]=[{'operation':'LdCtrlDeclarePropDesc','attributes':{'ObjIdx':'4','PropId':'13',
        'PropType':'PDT_GENERIC_05','MaxElements':'1','ReadAccess':'15','WriteAccess':'15','Writable':'true'}},
        {'operation':'LdCtrlClearCachedObjectTypes','attributes':{}}]
    operations.insert(0,{'operation':'LdCtrlProgressText','attributes':{'TextId':'42'}})
    for index,op in enumerate(operations):op['index']=index
    result=asyncio.run(engine.run())
    assert result['success'],result['error']
    assert len(result['object_cache_events'])==1 and result['progress_contexts'][0]['text_id']==42
    assert engine.declared_descriptions=={}
