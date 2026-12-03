from fixture_data import current_project
from fixture_data import fixture_path
"""Read-only cEMI and candidate-route diagnostics, no device access."""
import asyncio
import copy
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.cemi import CEMIFrame, CEMIMessageCode, CEMIMPropInfo, CEMIMPropReadResponse
from xknx.exceptions import CommunicationError
from xknx.profile.const import ResourceObjectType
from xknx.telegram import IndividualAddress, apci

from knxplain.transport.apdu import APDUError
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.downloads.path import LocalCapacityReader, LocalPropertyProblem, coupler_candidates, inspect_local, inspect_router, summarize_path
from knxplain.downloads.adapter.read_only import ReadOnlyManagementAdapter
from knxplain.downloads.preflight import inspect_archive
from projects.test_download_preflight import ARCHIVE, Connection, candidate


class LocalConnection:
    def __init__(self, address='1.1.20', hook=None, capacity=100, bus=80, own=15):
        self.address = address
        address = IndividualAddress(address).raw
        self.values = {(0, 57): bytes([address >> 8]), (0, 58): bytes([address & 255]),
                       (0, 56): capacity.to_bytes(2, 'big'), (8, 68): bus.to_bytes(2, 'big'),
                       (8, 69): own.to_bytes(2, 'big')}
        self.sent, self.hook = [], hook

    async def request(self, frame, *, matches):
        assert frame.code == CEMIMessageCode.M_PROP_READ_REQ
        self.sent.append(copy.deepcopy(frame))
        info = frame.data.property_info
        reply = CEMIFrame(code=CEMIMessageCode.M_PROP_READ_CON,
            data=CEMIMPropReadResponse(property_info=copy.deepcopy(info), data=self.values[info.object_type, info.property_id]))
        if self.hook: await self.hook(frame, reply)
        return reply


class LocalContext:
    def __init__(self, connection): self.conn, self.opened, self.closed = connection, 0, 0
    async def __aenter__(self):
        self.opened += 1
        return self.conn
    async def __aexit__(self, *args): self.closed += 1


class RouterConnection:
    def __init__(self, address, *, mask=0x091a, types=(0, 6), hook=None):
        self.address, self.mask, self.types, self.hook, self.sent = address, mask, types, hook, []
    async def request(self, payload):
        request = payload
        self.sent.append(request)
        if type(request) is apci.DeviceDescriptorRead:
            reply = apci.DeviceDescriptorResponse(value=self.mask)
        elif type(request) is apci.PropertyDescriptionRead:
            reply = apci.PropertyDescriptionResponse(object_index=request.object_index,
                property_id=request.property_id, type_=4, max_count=len(self.types) if request.property_id == 71 else 1, access=255)
        elif type(request) is apci.PropertyValueRead:
            if request.property_id == 71:
                data = (len(self.types).to_bytes(2, 'big') if request.start_index == 0 else
                        b''.join(t.to_bytes(2, 'big') for t in self.types[request.start_index-1:request.start_index-1+request.count]))
            elif request.property_id == 1: data = self.types[request.object_index].to_bytes(2, 'big')
            elif request.property_id == 58: data = b'\x00\x3c'
            else: raise AssertionError(request)
            reply = apci.PropertyValueResponse(object_index=request.object_index, property_id=request.property_id,
                start_index=request.start_index, count=request.count, data=data)
        else: raise AssertionError(request)
        telegram = SimpleNamespace(payload=reply, source_address=IndividualAddress(self.address))
        if self.hook: await self.hook(request, telegram)
        return telegram


class Management:
    def __init__(self, routers=None):
        self.target, self.routers = Connection(), routers or {}
        self.opened, self.closed = [], []
    @asynccontextmanager
    async def connection(self, address):
        address = str(address)
        self.opened.append(address)
        try: yield self.target if address == '1.1.7' else self.routers[address]
        finally: self.closed.append(address)


def description_of(address, **changes):
    return {'endpoint': '10.10.1.61:3671', 'individual_address': address, 'serial_number': '008379400c71',
            'secure': {'supports': False, 'tunnelling_required': False, 'routing_required': False},
            'read_only': True, **changes}


def inspect(local=None, management=None, epoch=None, tunnel='1.1.241', described=None, **kwargs):
    """`described=None` lets the fake description name the router address of the fake local interface."""
    local = local or LocalConnection()
    context = LocalContext(local)
    management = management or Management()
    async def scenario():
        lock = asyncio.Lock()
        async def reader(timeout):
            assert lock.locked()  # the description is read under the shared bus lock
            return described if described is not None else description_of(local.address)
        report = await inspect_archive(ARCHIVE.read_bytes(), management, bus_lock=lock,
            local_management_factory=lambda: context,
            gateway_endpoint={'host':'10.10.1.61', 'port':3671, 'transport':'TUNNELING'},
            connection_epoch=epoch or (lambda: 'session-1'),
            tunnel_address=None if tunnel is None else (lambda: tunnel),
            description_reader=reader, **kwargs)
        assert not lock.locked()
        return report
    report = asyncio.run(scenario())
    assert context.opened == context.closed
    assert management.opened == management.closed
    return report


def test_the_preflight_records_the_connection_epoch_of_its_session():
    report = inspect(LocalConnection(), epoch=lambda: 'session-1')
    assert report['path_capacity']['local_interface']['connection_epoch'] == 'session-1'


def test_local_probe_uses_device56_and_preserves_bus68_vs_own69_roles():
    connection = LocalConnection()
    report = inspect(connection)
    path = report['path_capacity']
    assert report['complete'] and report['identity_matches']
    local = path['local_interface']
    assert local['address'] == '1.1.20' and local['endpoint']['host'] == '10.10.1.61'
    assert local['device_capacity']['value'] == 100
    assert local['bus_access']['value'] == 80 and local['own_management']['value'] == 15
    assert [(f.data.property_info.object_type, f.data.property_info.property_id) for f in connection.sent] == [(0,57),(0,58),(0,56),(8,68),(8,69)]
    assert path['candidates'] == [] and path['status'] == 'direct_line'
    assert path['route_verified'] is True and path['target_address'] == '1.1.7'
    assert datetime.fromisoformat(path['finished']).tzinfo is not None and path['session_consistent'] is True
    assert path['usable_download_budget'] == path['observed_minimum']
    assert report['apdu_capacity']['request_limit'] == 16


def test_own_management_limit_never_lowers_remote_observation_minimum():
    path = {'local_interface':{'status':'present', 'device_capacity':{'status':'present','value':100},
                              'bus_access':{'status':'present','value':80},
                              'own_management':{'status':'present','value':15}},
            'target':{'status':'present','value':90}, 'candidate_observations':[{'status':'present','value':60}]}
    summarize_path(path, local_address='1.1.20', target='1.1.7')
    assert path['observed_minimum'] == 60 and path['usable_download_budget'] is None


def observed_path(local=240, target=55, bus=None, consistent=True, router='1.1.250', tunnel='1.1.241', described='1.1.250'):
    path = {'local_interface': {'status': 'present', 'device_capacity': {'status': 'present', 'value': local},
                                'bus_access': {'status': 'present', 'value': local if bus is None else bus},
                                'router_address': router, 'tunnel_address': tunnel,
                                'knxnetip_description': None if described is None else description_of(described)},
            'target': {'status': 'present', 'value': target}, 'candidate_observations': []}
    if consistent is not None: path['session_consistent'] = consistent
    return path


def test_same_line_path_is_verified_with_minimum_budget():
    path = observed_path()
    summarize_path(path, local_address='1.1.250', target='1.1.7')
    assert path['status'] == 'direct_line' and path['route_verified'] is True
    assert path['usable_download_budget'] == path['observed_minimum'] == 55
    assert path['target_address'] == '1.1.7'


@pytest.mark.parametrize('local,routers,active_host,blocked', [
    pytest.param('1.1.20', (), '10.10.1.61', False, id='same line'),
    pytest.param('1.1.20', (), '10.10.1.62', True, id='same line, other gateway host'),
    pytest.param('1.2.20', ('1.2.0', '1.1.0'), '10.10.1.61', True, id='coupler path')])
def test_preflight_record_of_a_same_line_target_opens_the_gate_blocker_and_a_coupler_one_does_not(local, routers, active_host, blocked):
    from datetime import timezone
    from knxplain.programming.release_gate import GateEvidence, inspect_release_evidence
    from cross_cutting.test_release_gate_baseline import RAW
    management = Management({a: RouterConnection(a) for a in routers})
    report = inspect(LocalConnection(address=local), management)
    gateway = {'host': active_host, 'port': 3671, 'transport': 'TUNNELING'}
    evidence = GateEvidence(path=report['path_capacity'], gateway=gateway)
    gate = inspect_release_evidence(RAW, evidence, datetime.now(timezone.utc))
    assert ('ACTIVE_PATH' in {row['code'] for row in gate['blockers']}) is blocked


def test_other_line_path_stays_unresolved():
    path = observed_path()
    summarize_path(path, local_address='1.2.250', target='1.1.7')
    assert path['status'] == 'unresolved' and path['route_verified'] is False
    assert path['usable_download_budget'] is None and path['observed_minimum'] == 55


@pytest.mark.parametrize('consistent', [False, None])
def test_inconsistent_session_keeps_path_unresolved(consistent):
    path = observed_path(consistent=consistent)
    summarize_path(path, local_address='1.1.250', target='1.1.7')
    assert path['status'] == 'unresolved' and path['route_verified'] is False
    assert path['usable_download_budget'] is None


@pytest.mark.parametrize('change', [
    lambda p: p.update(target={'status': 'timeout'}),
    lambda p: p.update(target=None),
    lambda p: p.update(local_interface={'status': 'timeout'}),
    lambda p: p['local_interface'].update(bus_access={'status': 'property_problem'}),
    lambda p: p['local_interface'].update(device_capacity={'status': 'unsupported_value', 'value': 3})])
def test_missing_local_or_target_capacity_keeps_same_line_unresolved(change):
    path = observed_path()
    change(path)
    summarize_path(path, local_address='1.1.250', target='1.1.7')
    assert path['status'] == 'unresolved' and path['route_verified'] is False
    assert path['usable_download_budget'] is None


@pytest.mark.parametrize('local', [None, 'garbage'])
def test_unknown_local_address_keeps_path_unresolved(local):
    path = observed_path()
    summarize_path(path, local_address=local, target='1.1.7')
    assert path['status'] == 'unresolved' and path['route_verified'] is False


@pytest.mark.parametrize('local,target,expected', [
    ('1.1.20','1.1.7',[]), ('1.2.20','1.1.7',['1.2.0','1.1.0']),
    ('2.2.20','1.1.7',['2.2.0','2.0.0','1.0.0','1.1.0']),
    ('1.0.20','1.1.7',['1.1.0']), ('2.0.0','1.1.7',['1.0.0','1.1.0']),
])
def test_candidate_addresses_are_bounded_and_explicitly_not_route_proof(local,target,expected):
    assert coupler_candidates(local,target) == expected


@pytest.mark.parametrize('kind', ['code','type','object','instance','property','start','count','short','trailing','negative_short','negative_trailing'])
def test_local_malformed_or_mismatched_reply_is_protocol_error(kind):
    async def corrupt(request, reply):
        info = reply.data.property_info
        if kind == 'code': reply.code = CEMIMessageCode.M_PROP_INFO_IND
        if kind == 'type': reply.data = request.data
        if kind == 'object': info.object_type = ResourceObjectType.OBJECT_CEMI_SERVER
        if kind == 'instance': info.object_instance = 2
        if kind == 'property': info.property_id = 99
        if kind == 'start': info.start_index = 2
        if kind == 'count': info.number_of_elements = 2
        if kind == 'short': reply.data.data = b''
        if kind == 'trailing': reply.data.data += b'\x00'
        if kind.startswith('negative'):
            info.number_of_elements = 0
            reply.data.data = b'' if kind == 'negative_short' else b'\x00\x00'
    connection = LocalConnection(hook=corrupt)
    report = inspect(connection)
    assert report['path_capacity']['local_interface']['status'] == 'protocol_error'
    assert len(connection.sent) == 1 and not report['complete']
    assert report['path_capacity']['usable_download_budget'] is None


def problem_in(pid):
    async def negative(request, reply):
        if request.data.property_info.property_id == pid:
            reply.data.property_info.number_of_elements = 0
            reply.data.data = b'\x07'
    return inspect(LocalConnection(hook=negative))


def test_a_local_problem_response_for_the_device_capacity_blocks_the_probe():
    report = problem_in(56)
    assert report['path_capacity']['local_interface']['status'] == 'property_problem' and not report['complete']
    assert report['path_capacity']['status'] == 'unresolved'


# PID69 (own management) is irrelevant to a remote download; a missing PID68 leaves the budget unproven.
@pytest.mark.parametrize('pid,key,path_status', [(68, 'bus_access', 'unresolved'), (69, 'own_management', 'direct_line')])
def test_local_problem_response_never_becomes_absence_or_default(pid, key, path_status):
    report = problem_in(pid)
    local = report['path_capacity']['local_interface']
    assert local[key]['status'] == 'property_problem'
    assert 'value' not in local[key]
    assert report['path_capacity']['status'] == path_status


@pytest.mark.parametrize('exception,status', [(TimeoutError,'timeout'),(ConnectionError,'disconnected'),(CommunicationError,'communication_error')])
def test_local_channel_failure_is_not_retried(exception,status):
    async def fail(request,reply): raise exception('test local failure')
    connection = LocalConnection(hook=fail)
    report = inspect(connection)
    assert report['path_capacity']['local_interface']['status'] == status
    assert len(connection.sent) == 1 and not report['complete']


@pytest.mark.parametrize('value', [0,14,255,256])
def test_local_non_normal_capacity_is_unresolved_without_fallback(value):
    connection = LocalConnection(capacity=value)
    report = inspect(connection)
    assert report['path_capacity']['local_interface']['status'] == 'unsupported_value'
    assert not report['complete'] and len(connection.sent) == 3


def test_router_candidate_reads_unique_type6_pid58_and_retains_unknown_route():
    routers = {a:RouterConnection(a) for a in ('1.2.0','1.1.0')}
    management = Management(routers)
    report = inspect(LocalConnection(address='1.2.20'), management)
    path = report['path_capacity']
    assert report['complete'] and path['candidates'] == ['1.2.0','1.1.0']
    assert all(p['status']=='present' and p['value']==60 and p['property_id']==58 for p in path['candidate_observations'])
    assert all(not p['direction_verified'] and p['route_membership']=='unverified' for p in path['candidate_observations'])
    assert path['status']=='unresolved' and path['usable_download_budget'] is None
    assert all(not any(getattr(r,'property_id',None)==56 for r in c.sent) for c in routers.values())


@pytest.mark.parametrize('mask', [0x0910,0x0911])
def test_legacy_router_mask_stops_after_descriptor(mask):
    connection = RouterConnection('1.2.0',mask=mask)
    image,contract=candidate()
    reader=DownloadWorkflow(image,ReadOnlyManagementAdapter(connection,'1.2.0'),.1,contract=contract)
    result=asyncio.run(inspect_router(reader))
    assert result['status']=='standard_only' and result['value']==15 and len(connection.sent)==1


@pytest.mark.parametrize('types', [(0,), (0,6,6)])
def test_no_arbitrary_router_instance_selected(types):
    connection=RouterConnection('1.2.0',types=types)
    image,contract=candidate()
    reader=DownloadWorkflow(image,ReadOnlyManagementAdapter(connection,'1.2.0'),.1,contract=contract)
    result=asyncio.run(inspect_router(reader))
    assert result['status']=='router_object_unresolved'
    assert not any(getattr(r,'property_id',None)==58 for r in connection.sent)


def test_negative_router_description_stops_without_device56_fallback_or_next_candidate():
    async def negative(request,telegram):
        if type(request) is apci.PropertyDescriptionRead and request.property_id==58:
            telegram.payload.type_,telegram.payload.max_count,telegram.payload.access=0,0,0
    connection=RouterConnection('1.2.0',hook=negative)
    management=Management({'1.2.0':connection})
    report=inspect(LocalConnection(address='1.2.20'),management)
    path=report['path_capacity']
    assert path['candidate_observations'][0]['status']=='description_problem'
    assert management.opened==['1.1.7','1.2.0']
    assert not report['complete'] and report['status']=='path_observation_incomplete'
    assert connection.sent[-1].property_id==58
    assert not any(getattr(r,'property_id',None)==56 for r in connection.sent)


def test_reconnect_invalidates_local_evidence_before_target_connection():
    epoch={'value':'initial'}
    async def reconnect(request,reply): epoch['value']='new'
    management=Management()
    report=inspect(LocalConnection(hook=reconnect),management,epoch=lambda:epoch['value'])
    assert report['status']=='mismatch' and not report['complete'] and not management.opened
    assert report['path_capacity']['route_verified'] is False and report['path_capacity']['status']=='unresolved'


def test_local_reader_has_no_generic_write_escape():
    connection=LocalConnection()
    reader=LocalCapacityReader(connection,.1)
    with pytest.raises(APDUError): asyncio.run(reader.read(0,99))
    assert not connection.sent


def test_cancelled_local_read_releases_context_and_shared_lock():
    async def scenario():
        entered=asyncio.Event()
        async def block(request,reply):
            entered.set()
            await asyncio.Future()
        context=LocalContext(LocalConnection(hook=block))
        lock=asyncio.Lock()
        task=asyncio.create_task(inspect_archive(ARCHIVE.read_bytes(),Management(),bus_lock=lock,
            local_management_factory=lambda:context,gateway_endpoint={'host':'test','port':3671},
            connection_epoch=lambda:'epoch'))
        await asyncio.wait_for(entered.wait(),1)
        assert lock.locked()
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert not lock.locked() and context.opened==context.closed==1
    asyncio.run(scenario())


@pytest.mark.parametrize('tcp,constructor', [(False,'UDPDeviceManagementConnection'), (True,'TCPDeviceManagementConnection')])
def test_bus_binds_local_management_to_configured_gateway_without_tunnel_ia(monkeypatch,tcp,constructor):
    from knxplain.transport import monitor as bus_module
    monitor=bus_module.BusMonitor('10.10.1.61',tcp=tcp)
    calls=[]
    sentinel=object()
    def create(*args,**kwargs):
        calls.append((args,kwargs))
        return sentinel
    monkeypatch.setattr(bus_module,constructor,create)
    assert monitor.local_management() is sentinel
    assert calls[0][0]==('10.10.1.61',3671)
    assert monitor.gateway_endpoint['host']=='10.10.1.61'
    assert all('individual_address' not in kwargs for _,kwargs in calls)


@pytest.mark.integration
def test_local_capacity_api_calls_use_same_bus_lock_and_gateway_endpoint(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from knxplain.web import app as app_module
    from knxplain.web.routes import devices as devices_routes
    from knxplain.configuration.service import ConfigurationDraft
    from knxplain.projects.storage import ProjectStore
    from knxplain.projects.format import read_project
    def project_raw():
        return current_project()
    from cross_cutting.test_controls import FakeBus
    captured={}
    async def locked(request,reply): assert captured['lock'].locked()
    local=LocalConnection(hook=locked)
    context=LocalContext(local)
    bus=FakeBus()
    bus.management=Management()
    bus.local_management=lambda:context
    bus.gateway_endpoint={'host':'10.10.1.61','port':3671,'transport':'TUNNELING'}
    bus.tunnel_address='1.1.241'
    async def describe(host,port,*,timeout):
        assert captured['lock'].locked() and (host,port)==('10.10.1.61',3671)
        return description_of('1.1.20')
    monkeypatch.setattr(devices_routes,'read_gateway_description',describe)
    original=devices_routes.inspect_archive
    async def inspect_api(*args,**kwargs):
        captured['lock']=kwargs['bus_lock']
        assert kwargs['gateway_endpoint']==bus.gateway_endpoint
        return await original(*args,**kwargs)
    monkeypatch.setattr(devices_routes,'inspect_archive',inspect_api)
    monkeypatch.setattr(app_module,'BusMonitor',lambda *a,**kw:bus)
    monkeypatch.setattr(ConfigurationDraft,'offline_archive',lambda *args:ARCHIVE.read_bytes())
    monkeypatch.setattr(ConfigurationDraft,'describe',lambda *args:{})
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Local capacity')
    before=store.path.read_bytes()
    app=app_module.create_app(store=store,gateway_ip='test')
    with TestClient(app) as client:
        response=client.post('/api/devices/929a318b0985597bb2521292262c1dee/configuration/download-preflight',json={'fingerprint':'current'})
        assert response.status_code==200,response.text
        result=response.json()
        # the programming service keeps the observed path for the release gate of a later real preview
        assert app.state.programming.observed_paths['929a318b0985597bb2521292262c1dee']==result['path_capacity']
        assert result['complete'] and result['path_capacity']['local_interface']['address']=='1.1.20'
        assert result['path_capacity']['local_interface']['tunnel_address']=='1.1.241'
        assert result['path_capacity']['address_conflict'] is False
        assert result['path_capacity']['status']=='direct_line' and result['path_capacity']['usable_download_budget']==15
        assert not result['download_ready'] and not result['written']
    assert context.opened==context.closed==1 and len(local.sent)==5
    assert not captured['lock'].locked() and not bus.writes and store.path.read_bytes()==before


def test_local_cleanup_failure_cannot_leave_complete_capacity_observation():
    class BrokenContext(LocalContext):
        async def __aexit__(self,*args):
            await super().__aexit__(*args)
            raise CommunicationError('local disconnect failed')
    async def scenario():
        context=BrokenContext(LocalConnection())
        lock=asyncio.Lock()
        report=await inspect_archive(ARCHIVE.read_bytes(),Management(),bus_lock=lock,
            local_management_factory=lambda:context,gateway_endpoint={'host':'test','port':3671},
            connection_epoch=lambda:'epoch')
        assert not report['complete'] and not lock.locked()
        assert report['path_capacity']['local_interface']['status']=='communication_error'
        assert context.opened==context.closed==1
    asyncio.run(scenario())


def test_reconnect_during_target_observation_invalidates_all_session_evidence():
    epoch={'value':'initial'}
    async def reconnect(request,telegram): epoch['value']='new'
    management=Management()
    management.target=Connection(reconnect)
    report=inspect(management=management,epoch=lambda:epoch['value'])
    assert report['status']=='mismatch' and not report['complete']
    assert report['path_capacity']['usable_download_budget'] is None
    assert report['path_capacity']['route_verified'] is False and report['path_capacity']['status']=='unresolved'


def test_new_capacity_source_evidence_matches_original_documents():
    import hashlib
    import json
    matrix=json.loads(Path('docs/specs/knx-specifications/data/knx-path-capacity-evidence.json').read_text())
    for source in matrix['sources'].values():
        assert hashlib.sha256(Path(source['path']).read_bytes()).hexdigest()==source['sha256']
    for finding in matrix['findings']:
        content=Path(matrix['sources'][finding['source']]['path']).read_text().splitlines()
        assert finding['anchor'] in content[finding['line']-1]
