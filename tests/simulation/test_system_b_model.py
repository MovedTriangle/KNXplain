from fixture_data import current_compiler_directory
import asyncio
from pathlib import Path
from xml.etree import ElementTree as E

import pytest
from knxplain.simulation.system_b import SystemBExecution, SystemBDevice
from knxplain.simulation.adapter.system_b import simulate_system_b

ROOT=current_compiler_directory()


@pytest.mark.e2e
@pytest.mark.parametrize('cemi',[False,True])
def test_native_mdt_profile_runs_in_shared_engine_with_explicit_preparation(cemi):
    report=asyncio.run(simulate_system_b((ROOT/'1.1.19.zip').read_bytes(),cemi=cemi))
    assert report['success'],report['error']
    assert report['bytes_verified']==8840
    # Rebuilt by the current compiler for plan B3: the two blockers of the version 5 recipe are gone
    assert report['source_recipe_blockers']==[]
    assert {'message_only_error_annotations','ets_program_identity_resource'}<={r['rule'] for r in report['execution_plan_preparations']}
    assert not report['written'] and not report['hardware_verified'] and not report['download_ready']
    if cemi:assert report['channel_closed']


@pytest.mark.e2e
def test_wrong_manufacturer_id_aborts_before_load(monkeypatch):
    original=SystemBDevice._dispatch
    def wrong(self,r):
        if r['service']=='ReadProperty' and (r['object_index'],r['property_id'])==(0,12):return bytes.fromhex('00a7')
        return original(self,r)
    monkeypatch.setattr(SystemBDevice,'_dispatch',wrong)
    report=asyncio.run(simulate_system_b((ROOT/'1.1.19.zip').read_bytes(),cemi=True))
    assert not report['success'] and not report['mutation_attempted']
    assert 'Vendor ID' in report['error']['message']


def test_bje_program_identity_is_prepared_from_the_selected_product_resource():
    context=SystemBExecution((ROOT/'1.1.11.zip').read_bytes())
    _,original=context.source()
    image=context.candidate()
    op=next(o for o in image['bound_load_plan']['operations'] if o.get('inline_data_hex')=='0007312030')
    assert op['prepared_data_hex']=='0007312032'
    # The stored image was rebuilt by the current compiler for plan B3: no historical identity blocker remains
    assert not original['bound_load_plan']['blockers'] and not image['bound_load_plan']['blockers']


def test_unknown_error_handler_or_nested_actions_remain_blocked():
    context=SystemBExecution((ROOT/'1.1.19.zip').read_bytes())
    app,image=context.source()
    node=next(n for n in app.program.iter() if n.tag.rsplit('}',1)[-1]=='OnError')
    E.SubElement(node,'LdCtrlRestart')
    from knxplain.configuration.image import build_image
    prepared=build_image(app,image['source_snapshot'],{},address=image['address'],product_sha256=image['product_sha256'])['bound_load_plan']
    assert any(b['code']=='load_control_handlers_not_compiled' for b in prepared['blockers'])
    assert not prepared['instruction_graph_complete']


PERMUTATION={1:5,2:4,3:3,4:2,5:1}


def read_property(device,obj,pid,start=1,count=1):
    async def run():
        if not device.connected:
            await device.exchange({'service':'Connect'})
        return await device.exchange({'service':'ReadProperty','object_index':obj,'property_id':pid,
                                      'start_index':start,'count':count})
    return asyncio.run(run())['data']


def test_system_b_device_answers_at_permuted_indices():
    device=SystemBDevice(SystemBExecution((ROOT/'1.1.7.zip').read_bytes()),object_indices=PERMUTATION)
    # Profile reference 4 (application, type 3) lives at runtime index 2, reference 5 (type 4) at 1
    io_list=read_property(device,0,71,start=1,count=3)+read_property(device,0,71,start=4,count=3)
    assert io_list==bytes.fromhex('000000040003000900020001')
    assert read_property(device,2,1)==b'\0\3' and read_property(device,1,1)==b'\0\4'
    assert read_property(device,2,13)==device.identity[2:]
    # The standard configuration property PID 16 of the application (reference 4) is served at runtime index 2
    assert (2,16) in device.standard and (4,16) not in device.standard


def test_a_reading_with_another_object_list_cannot_seed_the_model():
    from knxplain.simulation.system_b_reading import SystemBReading
    context=SystemBExecution((ROOT/'1.1.7.zip').read_bytes())
    app,image=context.source()
    moved={**image,'source_snapshot':{**image['source_snapshot'],'io_list':[0,1,2,9,4,3]}}
    with pytest.raises(ValueError,match='Objektliste'):
        SystemBReading(SystemBDevice(context),app,moved)
