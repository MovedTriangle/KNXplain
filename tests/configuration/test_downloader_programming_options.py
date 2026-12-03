"""Normal durable jobs bind chosen selectors and automatic scope to the preview."""
from fixture_data import current_archive
import hashlib
import io
import json
import zipfile
from xml.etree import ElementTree as E

import pytest
from fastapi.testclient import TestClient
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.products.application import Application, _child, _local_name
from programming.test_programming import finished
from device_fixtures import key as device_key
import programming.test_programming_system_b as helpers
pytestmark = pytest.mark.e2e

def test_automatic_scope_is_fixed_in_preview_and_executes_sparse_parameter_job(tmp_path):
    server,_=helpers.setup(tmp_path,'1.1.7')
    with TestClient(server) as client:
        address=device_key('1.1.7')
        data=client.get(f'/api/devices/{address}/configuration').json()
        r=client.post(f'/api/devices/{address}/programming/preview',json={'fingerprint':data['fingerprint'],
            'parameters':{helpers.KEY:'1'},'mode':'simulation','download_mode':'auto'})
        assert r.status_code==200,r.text
        preview=r.json()
        assert preview['download_mode']=='par' and preview['automatic_selection']['mode']=='par'
        assert preview['execution_contract']['scope']['relative_bytes']==1
        assert not preview['execution_contract']['write_authorized']
        start=client.post(f'/api/devices/{address}/programming/execute',json={'review_token':preview['review_token'],
            'approval_digest':preview['approval_digest'],'confirmed':True})
        assert start.status_code==202,start.text
        report=finished(client,start.json()['job_id'])
        assert report['status']=='simulation_completed',report
        workflow=json.loads((server.state.programming.folder(report['job_id'])/'workflow.json').read_text())
        assert workflow['bytes_verified']==1 and report['download_mode']=='par'
        assert report['difference_baseline']['simulation_only']
        assert (server.state.programming.folder(report['job_id'])/report['difference_baseline']['path']).is_file()


def selector_archive():
    raw=current_archive('1.1.7')
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        old=json.loads(outer.read('offline-image.json'));product=outer.read('product.knxprod')
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(product)) as source,zipfile.ZipFile(output,'w') as target:
        for name in source.namelist():
            data=source.read(name)
            if name.endswith('/'+old['application']+'.xml'):
                root=E.fromstring(data);program=next(n for n in root.iter() if _local_name(n.tag)=='ApplicationProgram')
                static=_child(program,'Static')
                typ=E.SubElement(_child(static,'ParameterTypes'),'ParameterType',Id='POLICY_TYPE')
                restriction=E.SubElement(typ,'TypeRestriction',Base='Value',SizeInBit='1')
                E.SubElement(restriction,'Enumeration',Value='0',Text='A');E.SubElement(restriction,'Enumeration',Value='1',Text='B')
                E.SubElement(_child(static,'Parameters'),'Parameter',Id='POLICY_VALUE',Name='Explicit policy',ParameterType='POLICY_TYPE',Value='0')
                E.SubElement(_child(static,'ParameterRefs'),'ParameterRef',Id='POLICY',RefId='POLICY_VALUE')
                E.SubElement(_child(program,'Dynamic'),'ParameterRefRef',RefId='POLICY')
                procedure=next(n for n in _child(static,'LoadProcedures') if _local_name(n.tag)=='LoadProcedure')
                choice=E.SubElement(procedure,'choose',ParamRefId='POLICY')
                E.SubElement(E.SubElement(choice,'when',test='1'),'LdCtrlProgressText',TextId='1')
                E.SubElement(choice,'when',default='true')
                data=E.tostring(root)
            target.writestr(name,data)
    product=output.getvalue();snapshot=old['source_snapshot'];snapshot['source_sha256']=hashlib.sha256(product).hexdigest()
    with zipfile.ZipFile(io.BytesIO(product)) as archive:app=Application.from_archive(archive,old['application'])
    image=build_image(app,snapshot,{},address=old['address'],product_sha256=snapshot['source_sha256'])
    return package_image(image,product,json.dumps(snapshot).encode())


def test_explicit_selector_runs_through_normal_programming_job(tmp_path,monkeypatch):
    target=tmp_path/'selector.zip';target.write_bytes(selector_archive())
    original=helpers.current_archive
    monkeypatch.setattr(helpers,'current_archive',lambda address:target.read_bytes() if address=='1.1.7' else original(address))
    server,_=helpers.setup(tmp_path,'1.1.7')
    with TestClient(server) as client:
        address=device_key('1.1.7');data=client.get(f'/api/devices/{address}/configuration').json()
        r=client.post(f'/api/devices/{address}/programming/preview',json={'fingerprint':data['fingerprint'],
            'parameters':{},'download_options':{'POLICY':'1'},'mode':'simulation'})
        assert r.status_code==200,r.text
        preview=r.json()
        start=client.post(f'/api/devices/{address}/programming/execute',json={'review_token':preview['review_token'],
            'approval_digest':preview['approval_digest'],'confirmed':True})
        assert start.status_code==202,start.text
        report=finished(client,start.json()['job_id'])
        assert report['status']=='simulation_completed',report
        assert report['download_options']=={'POLICY':'1'}
        workflow=json.loads((server.state.programming.folder(report['job_id'])/'workflow.json').read_text())
        assert workflow['progress_contexts'][0]['text_id']==1
