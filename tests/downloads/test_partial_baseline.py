from fixture_data import current_archive, current_archive_path
import asyncio
import copy
from pathlib import Path

from xknx.telegram import apci
import pytest
from knxplain.downloads.partial_baseline import metadata, collect_partial_baseline
from knxplain.downloads.partial import PartialExecution
from projects.test_download_preflight import Connection,Management

RAW=current_archive('1.1.7')


class BaselineConnection(Connection):
    async def request(self,payload):
        if type(payload) is apci.PropertyValueRead and payload.property_id==7:
            self.sent.append(payload)
            from types import SimpleNamespace
            from xknx.telegram import IndividualAddress
            reply=apci.PropertyValueResponse(object_index=payload.object_index,property_id=7,
                start_index=payload.start_index,count=payload.count,
                data=(0 if payload.object_index==self.mapping[5] else 0x1000*payload.object_index).to_bytes(4,'big'))
            return SimpleNamespace(source_address=IndividualAddress('1.1.7'),payload=reply)
        return await super().request(payload)


def test_two_read_rounds_and_configuration_read_never_activate_or_mutate(monkeypatch):
    _,image,_=PartialExecution(RAW,'par').source()
    conn=BaselineConnection()
    manager=Management(conn)
    async def snapshot(*args):return copy.deepcopy(image['source_snapshot'])
    monkeypatch.setattr('knxplain.downloads.partial_baseline.read_configuration',snapshot)
    result=asyncio.run(collect_partial_baseline(RAW,manager))
    assert result['complete'],result.get('error')
    assert result['partial_plan']['preliminaries']['decision']=='partial'
    assert manager.opened==manager.closed==2
    assert all(type(p) in {apci.DeviceDescriptorRead,apci.PropertyValueRead} for p in conn.sent)
    assert not result['written'] and not result['download_ready'] and not result['hardware_verified']


def test_baseline_drift_stops_binding(monkeypatch):
    conn=BaselineConnection()
    manager=Management(conn)
    _,image,_=PartialExecution(RAW,'par').source()
    async def snapshot(*args):
        conn.types[3]=11
        return image['source_snapshot']
    monkeypatch.setattr('knxplain.downloads.partial_baseline.read_configuration',snapshot)
    result=asyncio.run(collect_partial_baseline(RAW,manager))
    assert not result['complete'] and 'partial_plan' not in result
    assert result['observations'][1]['error']


def test_changed_fresh_payload_is_captured_but_old_archive_is_blocked(monkeypatch):
    _,image,_=PartialExecution(RAW,'par').source()
    async def changed(*args):
        snapshot=copy.deepcopy(image['source_snapshot'])
        raw=bytearray.fromhex(snapshot['segments'][0]['data_hex'])
        raw[0]^=1
        snapshot['segments'][0]['data_hex']=raw.hex()
        return snapshot
    monkeypatch.setattr('knxplain.downloads.partial_baseline.read_configuration',changed)
    result=asyncio.run(collect_partial_baseline(RAW,Management(BaselineConnection())))
    assert result['complete'] and not result['archive_parameter_payload_matches']
    assert 'fresh_parameter_payload_differs_from_archive' in {b['code'] for b in result['partial_plan']['blockers']}
    assert not result['partial_plan']['resource_binding_complete']


@pytest.mark.research
def test_gateway_connection_failure_is_saved_without_device_requests(monkeypatch,tmp_path):
    import importlib.util
    import json
    import sys
    spec=importlib.util.spec_from_file_location('partial_baseline_cli',Path('scripts/diagnostics/read_partial_baseline.py'))
    cli=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    class Unavailable:
        def __init__(self,**kwargs):pass
        async def __aenter__(self):raise ConnectionError('Gateway unreachable')
        async def __aexit__(self,*args):raise AssertionError('No opened gateway')
    monkeypatch.setattr(cli,'XKNX',Unavailable)
    output=tmp_path/'failed.json'
    monkeypatch.setattr(sys,'argv',['read_partial_baseline.py',str(current_archive_path('1.1.7')),
        '--gateway','10.10.1.61','--output',str(output)])
    assert cli.main()==1
    report=json.loads(output.read_text())
    assert not report['complete'] and not report['written'] and report['observations']==[]
    assert report['error']['type']=='ConnectionError'
