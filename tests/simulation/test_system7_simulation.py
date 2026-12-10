from fixture_data import current_compiler_directory
import asyncio
from pathlib import Path

import pytest
from knxplain.simulation.system7 import memory_control, System7Execution, System7Device
from knxplain.simulation.adapter.system7 import simulate_system7_archive, System7Adapter
from knxplain.downloads.engine import DownloadWorkflow

ROOT=current_compiler_directory()


def test_system7_fixed_vectors_match_management_procedure_not_property_wire():
    assert memory_control(bytes.fromhex('04000000000000000000'),3).hex()=='3400000000000000000000'
    assert memory_control(bytes.fromhex('03004bad0002f2030000'),3).hex()=='3300004bad0002f2030000'
    with pytest.raises(ValueError):memory_control(bytes(10),3)
    with pytest.raises(ValueError):memory_control(bytes.fromhex('01010000000000000000'),3)
    with pytest.raises(ValueError):memory_control(bytes.fromhex('01000000000000000000'),5)


@pytest.mark.parametrize('address,amount',[('1.1.1',2044),('1.1.14',1332),('1.1.4',3124)])
@pytest.mark.parametrize('cemi',[False,True])
def test_full_native_system7_profile_runs_in_common_workflow(address,amount,cemi):
    report=asyncio.run(simulate_system7_archive((ROOT/(address+'.zip')).read_bytes(),cemi=cemi))
    assert report['success'],report['error']
    assert report['bytes_verified']==amount
    assert report['m112_control_size']==11
    assert report['fresh_readback_complete']
    assert report['simulation_only'] and not report['hardware_verified'] and not report['written']
    assert not any(r['service']=='LoadEvent' for r in report['trace'])
    controls=[r for r in report['trace'] if r['service']=='MemoryWrite' and r['address']==260]
    assert controls and all(r['count']==11 for r in controls)
    assert any(r['service']=='MemoryRead' and r['address']==0xb6ec for r in report['trace'])
    if cemi:assert report['channel_closed']


def test_a_marker_with_another_value_after_the_restart_still_fails(monkeypatch):
    def wrong_reset(device):
        device.memory.memory.update({0x4BAD: 0, 0x4BAE: 0})
    monkeypatch.setattr(System7Device, '_reset_download_markers', wrong_reset)
    report=asyncio.run(simulate_system7_archive((ROOT/'1.1.4.zip').read_bytes()))
    assert not report['success'] and report['error']['message']=='Response/readback mismatch',report['error']
    marker=[r for r in report['trace'] if r['service']=='MemoryRead' and r.get('address')==0x4BAD][-1]
    assert marker['error']=='SimulationError: Response/readback mismatch' and 'response_hex' in marker


def test_a_restart_without_marker_bytes_resets_nothing():
    from types import SimpleNamespace
    device=SimpleNamespace(image={'application':'M-0008_A-20CD-11-777D-O000A'},memory=SimpleNamespace(memory={1:2}))
    System7Device._reset_download_markers(device)
    assert device.memory.memory=={1:2}


def test_system7_cannot_bypass_real_recipe_or_verify_mode_restrictions():
    context=System7Execution((ROOT/'1.1.14.zip').read_bytes())
    device=System7Device(context)
    engine=DownloadWorkflow(context.candidate(),System7Adapter(device),.25,
        contract=context.contract(),archive_context=context,memory_verify_mode=True)
    report=asyncio.run(engine.run())
    assert not report['success'] and not report['trace']


def test_system7_descriptor_mismatch_aborts_before_control_memory(monkeypatch):
    original=System7Device.execute
    def change(self,r):
        if r['service']=='Identity':return bytes(7)
        return original(self,r)
    monkeypatch.setattr(System7Device,'execute',change)
    report=asyncio.run(simulate_system7_archive((ROOT/'1.1.14.zip').read_bytes()))
    assert not report['success'] and not report['mutation_attempted']


def test_memory_mapped_wait_has_three_reads_not_property_thirty_second_policy(monkeypatch):
    context=System7Execution((ROOT/'1.1.14.zip').read_bytes())
    device=System7Device(context)
    engine=DownloadWorkflow(context.candidate(),System7Adapter(device),.25,
        contract=context.contract(),archive_context=context)
    calls=[]
    async def waiting(self,engine,obj):calls.append(obj);return b'\x04'
    monkeypatch.setattr(System7Execution,'state',waiting)
    with pytest.raises(ValueError,match='nach drei Speicherlesungen'):
        asyncio.run(engine.wait_state(1,0,b'\x04',{4}))
    assert calls==[1,1]
    assert len(engine.report['state_waits'][0]['observed'])==3


def test_native_named_parameter_edit_is_reconstructed_from_fresh_model_reads():
    key='M-0008_A-C016-02-1019_P-62_R-62'
    report=asyncio.run(simulate_system7_archive((ROOT/'1.1.14.zip').read_bytes(),parameters={key:'0'},cemi=True))
    assert report['success'] and report['fresh_parameter_values']=={key:'0'}


def test_unrelated_unknown_selectors_do_not_prevent_a_proven_parameter_change():
    key='M-0083_A-0015-32-D356_P-5000_R-2'
    report=asyncio.run(simulate_system7_archive((ROOT/'1.1.1.zip').read_bytes(),parameters={key:'2'},cemi=True))
    assert report['success'],report['error']
    assert report['fresh_parameter_values']=={key:'2'}
