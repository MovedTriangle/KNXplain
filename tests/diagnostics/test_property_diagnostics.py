import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.telegram import apci

from knxplain.diagnostics.properties import read_system_b_group_object_sample

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.research  # ETS research tool, run with -m research


class Peer:
    def __init__(self, *, maximum=255, count=0x7300, fault=None):
        self.maximum, self.count, self.fault = maximum, count, fault
        self.requests = []
        self.descriptions = 0
        self.sample_indices = []

    async def request(self, payload, **kwargs):
        self.requests.append(payload)
        if type(payload) is apci.DeviceDescriptorRead:
            return SimpleNamespace(payload=apci.DeviceDescriptorResponse(value=0x07b0))
        if type(payload) is apci.PropertyDescriptionRead:
            self.descriptions += 1
            response = apci.PropertyDescriptionResponse(object_index=3, property_id=23,
                property_index=3, type_=0x92, max_count=self.maximum, access=255)
            if self.fault == 'description' and self.descriptions == 2:
                response.max_count -= 1
            if self.fault == 'wrong_description_object':
                response.object_index = 2
            return SimpleNamespace(payload=response)
        assert type(payload) is apci.PropertyValueRead
        pid, start = payload.property_id, payload.start_index
        if pid == 1:
            data = b'\x00\x09' if self.fault != 'wrong_object' else b'\x00\x03'
        elif pid == 5:
            data = b'\x01' if self.fault != 'unloaded' else b'\x00'
        elif start == 0:
            data = self.count.to_bytes(2, 'big')
        else:
            self.sample_indices.append(start)
            data = b'\x73\x00'
            if self.fault == 'negative':
                return SimpleNamespace(payload=apci.PropertyValueResponse(
                    object_index=3, property_id=23, count=0, start_index=start))
            if self.fault == 'width':
                data += b'\x00'
            if self.fault == 'changed_sample' and len(self.sample_indices) > 4:
                data = b'\x73\x01'
            if self.fault == 'cancel':
                raise asyncio.CancelledError()
        response = apci.PropertyValueResponse(object_index=3, property_id=pid,
            count=1, start_index=start, data=data)
        if self.fault == 'wrong_start' and pid == 23 and start > 0:
            response.start_index += 1
        return SimpleNamespace(payload=response)


def test_contradiction_preserved_bounded_repeated_sample_is_never_configuration():
    peer = Peer()
    report = asyncio.run(read_system_b_group_object_sample(peer, element_limit=4))
    assert report['status'] == 'stable_diagnostic_sample'
    assert report['metadata_before']['reported_count'] == 29440
    assert report['metadata_before']['count_data_hex'] == '7300'
    assert report['metadata_before']['count_exceeds_maximum']
    assert report['sample_bound'] == 4
    assert peer.sample_indices == [1, 2, 3, 4] * 2
    assert not report['complete'] and not report['configuration_complete']
    assert report['diagnostic_only'] and not report['count_corrected']
    assert all(type(p) in (apci.DeviceDescriptorRead, apci.PropertyDescriptionRead,
        apci.PropertyValueRead) for p in peer.requests)
    assert report['exchanges'][4]['response_hex'] == '03d6031710007300'


@pytest.mark.parametrize('maximum,count,bound', [(2,29440,2), (255,2,2), (255,0,0), (0,29440,0)])
def test_sample_never_crosses_capacity_or_consistent_current_count(maximum,count,bound):
    peer = Peer(maximum=maximum,count=count)
    report = asyncio.run(read_system_b_group_object_sample(peer,element_limit=4))
    assert report['sample_bound'] == bound
    assert peer.sample_indices == list(range(1,bound+1)) * 2
    assert not report['complete']


@pytest.mark.parametrize('fault', ['wrong_object','unloaded','wrong_description_object',
                                  'negative','width','wrong_start'])
def test_wrong_identity_and_bad_responses_retain_diagnostic_failure(fault):
    peer=Peer(fault=fault)
    report=asyncio.run(read_system_b_group_object_sample(peer,element_limit=4))
    assert report['status']=='diagnostic_failed'
    assert report['exchanges'] and report['error']
    assert not report['complete']
    if fault in {'wrong_object','unloaded','wrong_description_object'}:
        assert not peer.sample_indices


@pytest.mark.parametrize('fault', ['description','changed_sample'])
def test_changed_metadata_or_data_is_reported(fault):
    report=asyncio.run(read_system_b_group_object_sample(Peer(fault=fault),element_limit=4))
    assert report['status']=='changed_during_diagnosis'
    assert not report['complete']


@pytest.mark.parametrize('limit', [0,65,-1,True,1.5])
def test_invalid_limits_fail_before_dispatch(limit):
    peer=Peer()
    with pytest.raises(ValueError):
        asyncio.run(read_system_b_group_object_sample(peer,element_limit=limit))
    assert not peer.requests


def test_cancellation_preserves_mutable_capture_without_promoting_it():
    capture={}
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(read_system_b_group_object_sample(Peer(fault='cancel'),capture=capture))
    assert capture['samples'] and capture['exchanges']
    assert not capture['complete'] and not capture['configuration_complete']
    assert capture['finished']
    assert capture['status']=='diagnostic_interrupted'


def run_command(tmp_path, monkeypatch, fails):
    """Run the gateway diagnostic command against a local fake tunnel; returns (exit code, args, peer, command)."""
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('gateway_diagnostic', ROOT / 'scripts/diagnostics/diagnose_gateway_property.py')
    command = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(command)
    peer = Peer()
    class Management:
        @asynccontextmanager
        async def connection(self,address):
            assert str(address)=='1.1.20'
            yield peer
    class LocalXKNX:
        def __init__(self,**kwargs): self.management=Management()
        async def __aenter__(self):
            if fails: raise OSError('local fake tunnel failure')
            return self
        async def __aexit__(self,*args): pass
    monkeypatch.setattr(command,'XKNX',LocalXKNX)
    args=SimpleNamespace(address='1.1.20',gateway='local-fixture',elements=4,output=tmp_path/'diagnosis')
    return asyncio.run(command.acquire(args)), args, peer, command


def test_command_saves_a_separate_report_and_preserves_existing_output(tmp_path,monkeypatch):
    code,args,peer,command=run_command(tmp_path,monkeypatch,fails=False)
    assert code == 0
    path=args.output/'report.json'
    original=path.read_bytes()
    report=json.loads(original)
    assert not report['complete'] and not report['configuration_complete']
    assert report['diagnostic_only'] and not report['written']
    assert report['diagnostic']['metadata_before']['count_data_hex']=='7300'
    with pytest.raises(FileExistsError):
        asyncio.run(command.acquire(args))
    assert path.read_bytes()==original


def test_command_saves_a_failed_report_without_a_request_and_preserves_existing_output(tmp_path,monkeypatch):
    code,args,peer,command=run_command(tmp_path,monkeypatch,fails=True)
    assert code == 2
    path=args.output/'report.json'
    original=path.read_bytes()
    report=json.loads(original)
    assert not report['complete'] and not report['configuration_complete']
    assert report['diagnostic_only'] and not report['written']
    assert not peer.requests and 'OSError' in report['error']
    with pytest.raises(FileExistsError):
        asyncio.run(command.acquire(args))
    assert path.read_bytes()==original
