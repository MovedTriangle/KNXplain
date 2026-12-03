import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from knxplain.web.virtual import create_virtual_app
from knxplain.simulation.virtual_device import run_journey
from simulation.test_virtual_configuration_api import read


@pytest.mark.parametrize('cemi',[False,True])
@pytest.mark.parametrize('mode,parameters,links,amount,retention',[
    ('par',{'delay':'9'},None,12,True),('grp',{},[[1,'1/1/2']],20,True),
    ('par,grp',{'switch':'1'},[[1,'1/1/2']],32,False)])
def test_named_changes_use_selected_regions_and_fresh_readback(tmp_path,cemi,mode,parameters,links,amount,retention):
    result=asyncio.run(run_journey(tmp_path/'device.json',parameters,table_additions=links,cemi=cemi,mode=mode))
    assert result['success'],result['workflow']['error']
    assert result['workflow']['bytes_verified']==amount
    assert result['unrequested_bits_preserved'] and result['fresh_connection']
    assert bool(result['workflow'].get('retention_checks'))==retention
    assert not result['written'] and not result['hardware_verified']


def test_reviewed_api_scope_is_consumed_and_cannot_be_replaced_on_execute(tmp_path):
    with TestClient(create_virtual_app(tmp_path)) as client:
        token=read(client)
        preview=client.post('/api/virtual/preview',json={'fingerprint':token,'parameters':{'delay':'9'},'download_mode':'par'})
        assert preview.status_code==200,preview.text
        review=preview.json()
        assert review['selected_objects']==[4]
        body={k:review[k] for k in ('fingerprint','candidate_id','image_sha256')}
        assert client.post('/api/virtual/execute',json=dict(body,download_mode='full')).status_code==422
        result=client.post('/api/virtual/execute',json=body).json()
        assert result['success'] and result['download_mode']=='par'
        assert result['after_values']['delay']=='9' and result['workflow']['bytes_verified']==12
        assert client.post('/api/virtual/execute',json=body).status_code==409


@pytest.mark.parametrize('mode,parameters,links',[('par',{},[[1,'1/1/2']]),('grp',{'delay':'9'},None)])
def test_changes_outside_scope_are_refused_before_preview(tmp_path,mode,parameters,links):
    with TestClient(create_virtual_app(tmp_path)) as client:
        token=read(client)
        reply=client.post('/api/virtual/preview',json={'fingerprint':token,'parameters':parameters,
            'table_additions':links,'download_mode':mode})
        assert reply.status_code==422
        assert client.app.state.pending is None
