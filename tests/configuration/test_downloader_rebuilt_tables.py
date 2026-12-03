from fixture_data import current_archive, current_archive_path
import asyncio
import copy
import io
import json
import zipfile
import hashlib
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.configuration.group_objects import decode_descriptor, encode_descriptor, split_table
from knxplain.downloads.differential import baseline_state, save_state, load_state, difference_plan
from knxplain.downloads.partial import PartialExecution
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.programming.offline import OfflineSystemBExecution, OfflineProgrammingBackend
from knxplain.programming.job import check_snapshot
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.simulation.system_b import SystemBExecution

RAW=current_archive_path('1.1.7')
FLAGS={'communication':True,'read':True,'write':True,'transmit':True,'update':False,'read_on_init':False}


def rebuilt_archive():
    raw=RAW.read_bytes();context=SystemBExecution(raw);app,old=context.source()
    configuration={'links':[[15,f'3/0/{i}'] for i in range(1,9)],'flags':{'15':FLAGS}}
    image=build_image(app,old['source_snapshot'],{},address=old['address'],product_sha256=old['product_sha256'],
                      table_configuration=configuration)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return package_image(image,archive.read('product.knxprod'),archive.read('reading.json')),image


@pytest.mark.e2e
@pytest.mark.parametrize('mode',['full','grp'])
def test_growing_tables_and_object_flags_roundtrip_through_full_and_partial_workflow(mode):
    raw,image=rebuilt_archive();original=copy.deepcopy(image['source_snapshot'])
    context=OfflineSystemBExecution(raw,download_mode=mode)
    backend=OfflineProgrammingBackend(context)
    async def run():
        before=await backend.acquire(context)
        report=await backend.execute(context,None)
        assert report['success'],report['error']
        after=await backend.acquire(context)
        check_snapshot(context,after,desired=True)
        assert after['tables']['address_hex']=='18011802180318041805180618071808'
        assert after['tables']['association_hex']=='0001000f0002000f0003000f0004000f0005000f0006000f0007000f0008000f'
        assert after['tables']['links']==[[15,f'3/0/{i}'] for i in range(1,9)]
        old_word=int(original['group_object_table']['data_hex'][56:60],16)
        new_word=int(after['group_object_table']['data_hex'][56:60],16)
        assert new_word==0x5c00 | (old_word & 0x03ff)
        if mode=='grp':
            assert report['retention_checks']
            assert before['segments']==after['segments']
        assert image['source_snapshot']==original
    asyncio.run(run())


def rebuilt_group_table(name,flags):
    app,old=SystemBExecution(current_archive(name)).source()
    snapshot=old['source_snapshot']
    configuration={'links':copy.deepcopy(snapshot['tables']['links']),'flags':flags}
    image=build_image(app,snapshot,{},address=old['address'],product_sha256=old['product_sha256'],
                      table_configuration=configuration)
    return bytes.fromhex(snapshot['group_object_table']['data_hex']),bytes.fromhex(image['group_object_table']['data_hex'])


def test_flags_target_object_number_not_element_index():
    # Object 18 is linked in the capture and certainly active; its element index is 17.
    app,old=SystemBExecution(RAW.read_bytes()).source()
    before=split_table(bytes.fromhex(old['source_snapshot']['group_object_table']['data_hex']))
    current=decode_descriptor(before[17])
    wanted={**current['flags'],'transmit':not current['flags']['transmit']}
    original,rebuilt=rebuilt_group_table('1.1.7',{'18':wanted})
    after=split_table(rebuilt)
    assert [i for i,(a,b) in enumerate(zip(split_table(original),after)) if a!=b]==[17]
    assert after[17]==encode_descriptor(wanted,current['priority'],current['value_field_type'])


@pytest.mark.parametrize('name',['1.1.7','1.1.11'])
def test_rebuild_without_changes_keeps_the_group_object_table_byte_identical(name):
    original,rebuilt=rebuilt_group_table(name,{})
    assert rebuilt==original


@pytest.mark.e2e
@pytest.mark.parametrize('mode',['full','par,grp'])
def test_parameter_activates_object_and_grows_tables_in_one_verified_download(mode):
    # A temporary product variant adds a physical selector to both object-15
    # references. Source capture and product provenance are rebound together.
    from knxplain.configuration.object_activation import object_number_states
    from knxplain.configuration.decoding import decode_snapshot
    from knxplain.products.application import Application, _local_name
    key='M-0064_A-1841-10-47E1_P-3_R-3'
    app,old=SystemBExecution(RAW.read_bytes()).source()
    refs={r for r in app.object_refs() if app.object_ref(r).number==15}
    with zipfile.ZipFile(io.BytesIO(RAW.read_bytes())) as archive:product_raw=archive.read('product.knxprod')
    product=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(product_raw)) as source,zipfile.ZipFile(product,'w') as target:
        for name in source.namelist():
            raw=source.read(name)
            if name.endswith('/'+app.id+'.xml'):
                root=E.fromstring(raw)
                for parent in list(root.iter()):
                    for node in list(parent):
                        if _local_name(node.tag)=='ComObjectRefRef' and node.get('RefId') in refs:
                            namespace=node.tag[:-len('ComObjectRefRef')]
                            choose=E.Element(namespace+'choose',ParamRefId=key)
                            E.SubElement(choose,namespace+'when',test='1').append(node)
                            index=list(parent).index(node);parent.remove(node);parent.insert(index,choose)
                raw=E.tostring(root)
            target.writestr(name,raw)
    checksum=hashlib.sha256(product.getvalue()).hexdigest()
    with zipfile.ZipFile(io.BytesIO(product.getvalue())) as archive:app=Application.from_archive(archive,app.id)
    snapshot=copy.deepcopy(old['source_snapshot']);snapshot['source_sha256']=checksum
    known=decode_snapshot(app,snapshot,address=old['address'],product_sha256=checksum)['values']
    assert object_number_states(app,known)[15] is False
    assert object_number_states(app,{**known,key:'1'})[15] is True
    cfg={'links':[[15,f'3/0/{n}'] for n in range(1,9)],'flags':{'15':FLAGS}}
    image=build_image(app,snapshot,{key:'1'},address=old['address'],product_sha256=checksum,table_configuration=cfg)
    raw=package_image(image,product.getvalue(),json.dumps(snapshot).encode())
    context=OfflineSystemBExecution(raw,parameters=((key,'1'),),download_mode=mode);backend=OfflineProgrammingBackend(context)
    async def run():
        report=await backend.execute(context,None)
        assert report['success'],report['error']
        fresh=await backend.acquire(context);check_snapshot(context,fresh,desired=True)
        assert fresh['tables']['links']==cfg['links']
        assert len(bytes.fromhex(fresh['tables']['address_hex']))==16
    asyncio.run(run())


def test_unknown_activation_cannot_be_used_for_new_link_or_unlinked_flag(monkeypatch):
    # Without manufacturer defaults objects 1 to 12 are undecided; object 1 is linked in the capture, object 2 is not.
    monkeypatch.setattr('knxplain.configuration.activation_resolution._default_candidates',lambda *args:{})
    context=SystemBExecution(RAW.read_bytes());app,old=context.source()
    links=copy.deepcopy(old['source_snapshot']['tables']['links'])
    assert 2 not in {n for n,_ in links}
    for cfg in [{'links':[[1,'3/0/1']],'flags':{}},{'links':links,'flags':{'2':FLAGS}}]:
        with pytest.raises(ValueError,match='Aktivierungskontext'):
            build_image(app,old['source_snapshot'],{},address=old['address'],product_sha256=old['product_sha256'],table_configuration=cfg)


def test_a_captured_link_proves_activation_for_a_flag_change_on_an_undecided_object():
    # ETS writes associations only for active objects (docs/developer/configuration/communication-tables.md), so object 1 takes flags.
    app,old=SystemBExecution(RAW.read_bytes()).source()
    snapshot=old['source_snapshot']
    before=split_table(bytes.fromhex(snapshot['group_object_table']['data_hex']))
    current=decode_descriptor(before[0])
    wanted={**current['flags'],'transmit':not current['flags']['transmit']}
    cfg={'links':copy.deepcopy(snapshot['tables']['links']),'flags':{'1':wanted}}
    image=build_image(app,snapshot,{},address=old['address'],product_sha256=old['product_sha256'],table_configuration=cfg)
    after=split_table(bytes.fromhex(image['group_object_table']['data_hex']))
    assert [i for i,(a,b) in enumerate(zip(before,after)) if a!=b]==[0]
    assert after[0]==encode_descriptor(wanted,current['priority'],current['value_field_type'])


def test_compact_rebuild_has_independent_one_byte_association_vector(monkeypatch):
    from knxplain.configuration.tables import apply_table_configuration
    app,old=SystemBExecution(RAW.read_bytes()).source()
    snapshot=copy.deepcopy(old['source_snapshot'])
    snapshot['tables'].update(layout='property_compact',address_hex='',association_hex='',links=[])
    # A separate empty allocation vector isolates format encoding from device
    # allocation/discovery. The full property-format path is exercised above.
    resources={'blockers':[],'relative_segments':[{'object_index':n,'offset':0,'size':2,'data_hex':'0000'} for n in (1,2,3)]}
    monkeypatch.setattr('knxplain.downloads.resources.build_resources',lambda *args:resources)
    from knxplain.configuration.decoding import decode_snapshot
    values=decode_snapshot(app,old['source_snapshot'],address=old['address'],product_sha256=old['product_sha256'])['values']
    _,_,tables,_,overlays,_=apply_table_configuration(app,snapshot,[],{'links':[[15,'3/0/2'],[15,'3/0/1']],'flags':{'15':FLAGS}},values)
    # Object 15 has no sending link, so its first new link 3/0/2 (index 2) is sending and sorted first (ETS default)
    assert tables['address_hex']=='18011802' and tables['association_hex']=='020f010f'
    assert overlays[0]['data_hex']=='000218011802' and overlays[1]['data_hex']=='0002020f010f'


def test_sparse_parameter_transfer_preserves_all_other_captured_bytes():
    context=PartialExecution(RAW.read_bytes(),'par',((10,42),),sparse=True)
    device=SimulatedSystemBDevice()
    _,original,contract=context.source()
    baseline=DownloadWorkflow(original,SimulatorAdapter(device),.25,contract=contract)
    assert asyncio.run(baseline.run())['success']
    device.calls.clear();device.counts.clear()
    engine=DownloadWorkflow(context.candidate(),SimulatorAdapter(device),.25,contract=context.contract(),partial_context=context)
    report=asyncio.run(engine.run())
    assert report['success'],report['error']
    assert report['bytes_verified']==1 and report['retention_checks']
    assert sum(r['count'] for r in report['trace'] if r['service'] in {'MemoryWrite','UserMemoryWrite'})==1


@pytest.fixture
def baseline():
    context=SystemBExecution(RAW.read_bytes());image=context.candidate()
    device_id='a'*32;session={'connection_epoch':'model-1','route_evidence_digest':'model-only',
        'apdu_capacity':{'request_limit':16,'response_limit':16},'simulation_only':True}
    state=baseline_state(image,device_id=device_id,session=session)
    desired=SystemBExecution(RAW.read_bytes(),(('M-0064_A-1841-10-47E1_P-3_R-3','1'),)).candidate()
    return SimpleNamespace(state=state,device_id=device_id,session=session,desired=desired)


def test_a_saved_difference_baseline_is_stored_under_the_device_and_loads_identically(tmp_path,baseline):
    path=save_state(tmp_path,baseline.state)
    assert path.parent.name==baseline.device_id
    assert load_state(path,device_id=baseline.device_id,session=baseline.session)==baseline.state


def test_saving_the_same_difference_baseline_twice_returns_the_same_path(tmp_path,baseline):
    path=save_state(tmp_path,baseline.state)
    assert save_state(tmp_path,baseline.state)==path


def test_difference_plan_for_one_changed_parameter_uses_partial_mode(baseline):
    plan=difference_plan(baseline.desired,baseline.state,device_id=baseline.device_id,session=baseline.session,available_modes=('full','par','grp','par,grp'))
    assert plan['mode']=='par' and plan['payload_bytes']==1 and not plan['fallback_on_invalid_baseline']


def test_difference_plan_rejects_a_baseline_from_another_session(baseline):
    with pytest.raises(ValueError):difference_plan(baseline.desired,baseline.state,device_id=baseline.device_id,session={'connection_epoch':'new'})


def test_difference_plan_rejects_a_baseline_with_a_tampered_resource(baseline):
    baseline.state['resources'][0]['data_hex']='00'
    with pytest.raises(ValueError):difference_plan(baseline.desired,baseline.state,device_id=baseline.device_id,session=baseline.session)


def test_a_baseline_cannot_be_built_from_the_changed_desired_image(baseline):
    with pytest.raises(ValueError):baseline_state(baseline.desired,device_id=baseline.device_id,session=baseline.session)


def object_refs(app,number):
    return [r for r in app.object_refs() if app.object_ref(r).number==number]


def last_object_context(monkeypatch):
    """1.1.7 with only its last object (number == count) active; the capture itself has no link there."""
    app,old=SystemBExecution(RAW.read_bytes()).source()
    snapshot=old['source_snapshot'];last=snapshot['group_object_table']['count']
    refs=set(object_refs(app,last))
    monkeypatch.setattr('knxplain.configuration.object_activation.object_activation',
                        lambda app_,values:{r:r in refs for r in app_.object_refs()})
    monkeypatch.setattr(app,'visible_object_refs',lambda values:sorted(refs))
    return app,old,last


def test_rebuild_accepts_a_link_on_the_last_object_and_rejects_object_zero(monkeypatch):
    app,old,last=last_object_context(monkeypatch)
    def rebuild(number):
        return build_image(app,old['source_snapshot'],{},address=old['address'],product_sha256=old['product_sha256'],
                           table_configuration={'links':[[number,'3/0/1']],'flags':{}})
    assert rebuild(last)['tables']['links']==[[last,'3/0/1']]
    with pytest.raises(ValueError,match='Deskriptor'):rebuild(0)

