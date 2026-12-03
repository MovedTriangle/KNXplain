import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import apci


def module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path('scripts').resolve()))
    spec=importlib.util.spec_from_file_location('management_diagnostic',
        'scripts/diagnostics/diagnose_management_reachability.py')
    result=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class Management:
    def __init__(self): self.sent=[]
    @asynccontextmanager
    async def connection(self,address):
        address=str(address)
        async def request(payload,**kwargs):
            assert type(payload) is apci.DeviceDescriptorRead and payload.descriptor==0
            self.sent.append((address,payload))
            if address in {'1.1.16','1.1.21'}:
                raise ManagementConnectionTimeout('No ACK received for repeated telegram.')
            return SimpleNamespace(payload=apci.DeviceDescriptorResponse(value=0x07b0))
        yield SimpleNamespace(request=request)


def test_two_fresh_tunnels_isolate_failures_and_preserve_existing_output(tmp_path,monkeypatch):
    m=module(monkeypatch)
    sessions=[]
    class FakeXKNX:
        def __init__(self,**kwargs):
            self.management=Management()
            self.current_address='1.1.250'
            self.closed=False
            sessions.append(self)
        async def __aenter__(self): return self
        async def __aexit__(self,*args): self.closed=True
    monkeypatch.setattr(m,'XKNX',FakeXKNX)
    args=SimpleNamespace(rounds=2,gateway='fixture',output=tmp_path/'new')
    report=asyncio.run(m.acquire(args))
    assert len(sessions)==2 and all(s.closed for s in sessions)
    assert not report['configuration_complete'] and not report['written']
    for row in report['rounds']:
        assert [r['status'] for r in row['probes']]==['answered','failed','failed','answered']
        assert [r['address'] for r in row['probes']]==['1.1.20','1.1.16','1.1.21','1.1.20']
        assert all(r['audit']==[{'type':'DeviceDescriptorRead'}] for r in row['probes'])
        assert row['probes'][1]['error_type']=='ManagementConnectionTimeout'
    path=args.output/'report.json'
    original=path.read_bytes()
    assert json.loads(original)==report
    with pytest.raises(FileExistsError): asyncio.run(m.acquire(args))
    assert path.read_bytes()==original and len(sessions)==2


def test_tunnel_failure_is_preserved_for_each_round(tmp_path,monkeypatch):
    m=module(monkeypatch)
    class FailedXKNX:
        def __init__(self,**kwargs): pass
        async def __aenter__(self): raise OSError('tunnel unavailable')
        async def __aexit__(self,*args): pass
    monkeypatch.setattr(m,'XKNX',FailedXKNX)
    report=asyncio.run(m.acquire(SimpleNamespace(rounds=2,gateway='fixture',output=tmp_path/'new')))
    assert len(report['rounds'])==2
    assert all('OSError' in r['error'] and not r['probes'] for r in report['rounds'])


@pytest.mark.parametrize('rounds',[0,3,True])
def test_invalid_rounds_do_not_create_output(tmp_path,monkeypatch,rounds):
    m=module(monkeypatch)
    path=tmp_path/'new'
    with pytest.raises(ValueError):
        asyncio.run(m.acquire(SimpleNamespace(rounds=rounds,gateway='fixture',output=path)))
    assert not path.exists()
