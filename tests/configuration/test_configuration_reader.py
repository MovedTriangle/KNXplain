from device_fixtures import reading_device
from resolution_evidence import resolve_by_object_type
import asyncio
from contextlib import asynccontextmanager
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionTimeout
from fastapi.testclient import TestClient
from cross_cutting.test_controls import FakeBus
from cross_cutting.test_parameter_memory import fixture
from cross_cutting.test_configuration import project_raw

from xknx.telegram import apci
from knxplain.web import app as app_module
from knxplain.web.routes import devices as devices_routes
from knxplain.configuration import reader as reader
from knxplain.devices.table_data import RawTables
from knxplain.configuration.decoding import decode_snapshot
from knxplain.projects.storage import ProjectStore


class Connection:
    def __init__(self, version=16):
        self.sent=[]
        self.version=version
        self.session_level=15  # what the free-key A_Authorize answers; None: no answer
    async def request(self,payload,**kwargs):
        self.sent.append(payload)
        if isinstance(payload,apci.AuthorizeRequest):
            if self.session_level is None:raise ManagementConnectionTimeout('no answer')
            return SimpleNamespace(payload=SimpleNamespace(level=self.session_level))
        if isinstance(payload,apci.DeviceDescriptorRead):
            return SimpleNamespace(payload=SimpleNamespace(descriptor=0,value=0x0705))
        if isinstance(payload,apci.PropertyDescriptionRead):
            raise ManagementConnectionTimeout('no serial answer')
        if isinstance(payload,apci.MemoryRead):
            raw=bytes.fromhex('01 ff fe 00 aa')
            return SimpleNamespace(payload=SimpleNamespace(address=payload.address,data=raw[payload.address-4096:payload.address-4096+payload.count]))
        if isinstance(payload,apci.PropertyValueRead):
            if payload.property_id==1:data=(3 if payload.object_index==3 else payload.object_index).to_bytes(2,'big')
            elif payload.property_id==13:data=b'\x00\x01\x00\x01'+bytes([self.version])
            elif payload.property_id==5:data=b'\x01'
            else:raise AssertionError(payload)
            return SimpleNamespace(payload=SimpleNamespace(data=data,count=1))
        raise AssertionError(payload)


class Management:
    def __init__(self,conn):self.conn=conn
    @asynccontextmanager
    async def connection(self,address):yield self.conn


async def tables(*args):
    return RawTables('property',b'',b'')


def _read_common_snapshot(tmp_path,monkeypatch):
    _,app,sample=fixture(tmp_path)
    monkeypatch.setattr(reader,'read_raw_tables',tables)
    conn=Connection()
    snapshot=asyncio.run(reader.read_configuration(Management(conn),'1.1.1',app,sample['source_sha256']))
    return app,sample,snapshot,conn


def test_common_reader_sends_only_read_requests(tmp_path,monkeypatch):
    _,_,snapshot,conn=_read_common_snapshot(tmp_path,monkeypatch)
    assert snapshot['complete'] and not snapshot['written']
    assert all(type(p) in reader.READ_APCI for p in conn.sent)


def test_common_reader_snapshot_can_be_decoded(tmp_path,monkeypatch):
    app,sample,snapshot,_=_read_common_snapshot(tmp_path,monkeypatch)
    assert decode_snapshot(app,snapshot,address='1.1.1',product_sha256=sample['source_sha256'])['values']


def test_saving_a_second_reading_keeps_the_first_as_history_and_as_the_active_reading(tmp_path,monkeypatch):
    app,_,snapshot,_=_read_common_snapshot(tmp_path,monkeypatch)
    directory=tmp_path/'readings'
    first=reader.save_reading(directory,snapshot,app, device=reading_device(snapshot))
    before=(directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_bytes()
    second=reader.save_reading(directory,snapshot,app, device=reading_device(snapshot))
    assert first['snapshot']!=second['snapshot']
    assert len(list((tmp_path/'device-readings'/'history').glob('*.json')))>=2
    assert (directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_bytes()==before


def test_a_failed_reading_saved_without_activation_leaves_the_active_reading_unchanged(tmp_path,monkeypatch):
    app,_,snapshot,_=_read_common_snapshot(tmp_path,monkeypatch)
    directory=tmp_path/'readings'
    reader.save_reading(directory,snapshot,app, device=reading_device(snapshot))
    before=(directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_bytes()
    failed=copy.deepcopy(snapshot);failed.update(complete=False,error='timeout')
    reader.save_reading(directory,failed,app,activate=False, device=reading_device(failed))
    assert (directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_bytes()==before


def test_wrong_device_version_stops_before_memory_and_preserves_diagnostic_capture(tmp_path,monkeypatch):
    _,app,sample=fixture(tmp_path)
    monkeypatch.setattr(reader,'read_raw_tables',tables)
    conn=Connection(version=17)
    with pytest.raises(reader.ConfigurationReadError) as error:
        asyncio.run(reader.read_configuration(Management(conn),'1.1.1',app,sample['source_sha256']))
    assert error.value.snapshot['complete'] is False
    assert not any(isinstance(p,apci.MemoryRead) for p in conn.sent)


def test_guard_blocks_alarm_writes_and_restart_before_dispatch():
    conn=Connection()
    guarded=reader.ReadOnlyConnection(conn)
    for payload in [apci.GroupValueWrite(value=1),apci.MemoryWrite(address=4096,data=b'1')]:
        with pytest.raises(reader.ConfigurationReadError):asyncio.run(guarded.request(payload))
    assert conn.sent==[]


def test_full_live_table_allocations_are_crc_checked_and_preserved(tmp_path,monkeypatch):
    import binascii
    import hashlib
    from xml.etree import ElementTree as E
    from knxplain.configuration.image import build_image
    _,app,sample=fixture(tmp_path)
    procedure=E.SubElement(E.SubElement(app.program.find('Static'),'LoadProcedures'),'LoadProcedure')
    for index in (1,2): E.SubElement(procedure,'LdCtrlLoadImageProp',ObjIdx=str(index),PropId='27')
    address=b'\x01\x11\x01'
    association=b'\x00\xaa\xbb\xcc'  # allocated bytes beyond the active count

    class TableConnection(Connection):
        async def request(self,payload,**kwargs):
            if isinstance(payload,apci.PropertyDescriptionRead):
                self.sent.append(payload)
                return SimpleNamespace(payload=SimpleNamespace(property_id=27,type_=24,max_count=1))
            if isinstance(payload,apci.PropertyValueRead) and payload.property_id==27:
                self.sent.append(payload)
                raw=address if payload.object_index==1 else association
                data=b'\x00\x01' if payload.start_index==0 else len(raw).to_bytes(4,'big')+b'\x00\xf2'+binascii.crc_hqx(raw,0xffff).to_bytes(2,'big')
                return SimpleNamespace(payload=SimpleNamespace(data=data,count=payload.count))
            if isinstance(payload,apci.MemoryRead) and payload.address in {100,200}:
                self.sent.append(payload)
                raw=address if payload.address==100 else association
                return SimpleNamespace(payload=SimpleNamespace(address=payload.address,data=raw[:payload.count]))
            return await super().request(payload,**kwargs)

    async def live_tables(conn,mask):
        a=await reader._memory(conn,100,3)
        b=await reader._memory(conn,200,1)
        return RawTables('memory',a,b,100,200)
    monkeypatch.setattr(reader,'read_raw_tables',live_tables)
    conn=TableConnection()
    snapshot=asyncio.run(reader.read_configuration(Management(conn),'1.1.1',app,sample['source_sha256']))
    assert snapshot['table_segments'][1]['data_hex']=='00aabbcc'
    image=build_image(app,snapshot,{},address='1.1.1',product_sha256=sample['source_sha256'])
    assert image['table_segments']==snapshot['table_segments']
    bad=copy.deepcopy(snapshot)
    raw=b'\x00\xaa\xbb\xcd'
    bad['table_segments'][1].update(data_hex=raw.hex(),sha256=hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError,match='MCB-CRC'):
        build_image(app,bad,{},address='1.1.1',product_sha256=sample['source_sha256'])


def test_relative_segment_and_property_are_compiled_from_metadata(tmp_path):
    _,app,sample=fixture(tmp_path)
    from xml.etree import ElementTree as E
    segment=app.program.find('.//Code/AbsoluteSegment')
    segment.tag='RelativeSegment';segment.attrib.pop('Address');segment.set('LoadStateMachine','4');segment.set('Offset','2')
    E.SubElement(app.program.find('.//Parameters/Parameter'),'Property',ObjectIndex='0',PropertyId='78',Offset='0',BitOffset='0')
    plan=reader.compile_read_plan(app)
    assert plan['segments'][0]['kind']=='relative' and plan['segments'][0]['object_index']==4
    assert plan['properties']==[(0,78)]


def _links(path):
    document=json.loads(path.read_text())
    return {key:device['links'] for key,device in document['devices'].items()},document['group_addresses']


READ_URL='/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read'


@pytest.fixture
def read_api(tmp_path,monkeypatch):
    fixture(tmp_path)
    monkeypatch.setattr(reader,'read_raw_tables',tables)
    bus=FakeBus();bus.management=Management(Connection())
    monkeypatch.setattr(app_module,'BusMonitor',lambda *a,**kw:bus)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    before=_links(store.path)
    with TestClient(app_module.create_app(store=store,products=[tmp_path / 'product-data'],gateway_ip='test')) as client:
        data=client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        yield SimpleNamespace(client=client,store=store,bus=bus,configuration=data,body={'fingerprint':data['fingerprint']},links_before=before)


def test_read_api_reports_that_the_device_supports_reading(read_api):
    assert read_api.configuration['read_support']['supported']


def test_read_api_rejects_a_foreign_origin(read_api):
    response=read_api.client.post(READ_URL,json=read_api.body,headers={'Origin':'https://foreign.example'})
    assert response.status_code==403


def test_read_api_saves_the_reading_and_reports_the_object_precedence(read_api):
    response=read_api.client.post(READ_URL,json=read_api.body)
    assert response.status_code==200,response.text
    result=response.json()
    assert result['saved'] and not result['written'] and result['configuration']['reading']['available']
    assert any('Vorrang' in note for note in result['object_changes'])


def test_read_api_offers_the_saved_reading_as_a_download(read_api):
    assert read_api.client.post(READ_URL,json=read_api.body).status_code==200
    download=read_api.client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/reading')
    assert download.status_code==200 and 'attachment' in download.headers['content-disposition']
    assert download.json()['snapshot']['complete']


def test_read_api_rejects_a_second_read_with_the_stale_fingerprint(read_api):
    assert read_api.client.post(READ_URL,json=read_api.body).status_code==200
    assert read_api.client.post(READ_URL,json=read_api.body).status_code==422


def test_read_api_lets_the_device_decide_the_links_of_the_project(read_api):
    assert read_api.client.post(READ_URL,json=read_api.body).status_code==200
    links,groups=_links(read_api.store.path)
    assert links['2917dbd20f7b5633ba519ca8077600e1']=={} and links['d956304dff2b56398d1da7d0929d43d1']==read_api.links_before[0]['d956304dff2b56398d1da7d0929d43d1']


def test_read_api_writes_nothing_to_the_bus(read_api):
    assert read_api.client.post(READ_URL,json=read_api.body).status_code==200
    assert read_api.bus.writes==[]


def test_read_api_handles_failure_without_replacing_previous_reading(tmp_path,monkeypatch):
    _,app,sample=fixture(tmp_path)
    directory=tmp_path/'device-profiles';reader.save_reading(directory,sample,app, device=reading_device(sample))
    before=json.loads((directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_text())['reading']
    bus=FakeBus();bus.management=Management(Connection(version=17))
    monkeypatch.setattr(app_module,'BusMonitor',lambda *a,**kw:bus)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    with TestClient(app_module.create_app(store=store,products=[tmp_path / 'product-data'],gateway_ip='test')) as client:
        data=client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        response=client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read',json={'fingerprint':data['fingerprint']})
        assert response.status_code==422 and 'bisherige Auslesung' in response.json()['detail']
    assert json.loads((directory/'acme_a4_2917dbd20f7b5633ba519ca8077600e1.json').read_text())['reading']==before


def _adopt_from_bus_search(tmp_path, monkeypatch, conn, version=16):
    from knxplain.devices import acquisition
    from knxplain.devices.acquisition import DeviceReport
    from knxplain.devices.discovery import DiscoveryService
    from knxplain.devices.reader import ProgramVersion
    from knxplain.devices.tables import DeviceTables
    from knxplain.web.routes import bus as bus_routes
    fixture(tmp_path)
    monkeypatch.setattr(reader,'read_raw_tables',tables)
    async def report(*args,**kwargs):
        return DeviceReport(0x0705,ProgramVersion(1,1,version),'',DeviceTables('1.1.9',(),frozenset()))
    monkeypatch.setattr(bus_routes,'read_device_report',report)
    monkeypatch.setattr(acquisition,'read_manufacturer_name',lambda *a:'Acme')
    monkeypatch.setattr(DiscoveryService,'observation',lambda self,_id:{'address':'1.1.9'})
    bus=FakeBus();bus.management=Management(conn)
    monkeypatch.setattr(app_module,'BusMonitor',lambda *a,**kw:bus)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    with TestClient(app_module.create_app(store=store,products=[tmp_path / 'product-data'],gateway_ip='test')) as client:
        response=client.post('/api/discovery/adopt',json={'observation_id':'5320a44e489c544fa2b5c63adab3a7eb'})
        assert response.status_code==200,response.text
        device_id=response.json()['device']['id']
        configuration=client.get(f'/api/devices/{device_id}/configuration').json()
    assert bus.writes==[]
    return response.json(),configuration


def test_bus_search_adoption_reads_the_parameters_once(tmp_path,monkeypatch):
    result,configuration=_adopt_from_bus_search(tmp_path,monkeypatch,Connection())
    assert configuration['reading']['available']
    assert any('Parameter ausgelesen' in message for message in result['messages'])


def test_bus_search_adoption_keeps_the_device_when_the_parameter_read_fails(tmp_path,monkeypatch):
    result,configuration=_adopt_from_bus_search(tmp_path,monkeypatch,Connection(version=17))
    assert not configuration['reading']['available']
    assert any('Parameter wurden nicht ausgelesen' in message for message in result['messages'])


def test_bus_search_adoption_without_product_data_does_not_read_parameters(tmp_path,monkeypatch):
    conn=Connection()
    result,_=_adopt_from_bus_search(tmp_path,monkeypatch,conn,version=17)
    assert conn.sent==[]
    assert not any('Parameter' in message and 'ausgelesen' in message for message in result['messages'])


def test_no_bus_connection_does_not_attempt_an_acquisition(tmp_path):
    fixture(tmp_path)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    with TestClient(app_module.create_app(store=store,products=[tmp_path / 'product-data'])) as client:
        data=client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        assert client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read',json={'fingerprint':data['fingerprint']}).status_code==409


def test_relative_memory_resolution_and_extended_read_audit_can_be_decoded(tmp_path):
    _,app,snapshot=fixture(tmp_path)
    segment=app.program.find('.//Code/AbsoluteSegment')
    segment.tag='RelativeSegment';segment.attrib.pop('Address');segment.set('LoadStateMachine','4');segment.set('Offset','2')
    snapshot['segments'][0].update(kind='relative',object_index=4,object_reference=4,offset=2,base_address=65536,
                                   reference_hex='00010000',address=65538)
    snapshot['audit']=[{'type':'PropertyValueRead','object_index':4,'property_id':7,'count':1,'start_index':1},
                       {'type':'MemoryExtendedRead','address':65538,'count':5}]
    resolve_by_object_type(snapshot, 4)
    result=decode_snapshot(app,snapshot,address='1.1.1',product_sha256=snapshot['source_sha256'])
    assert result['visible_parameters_complete']
    snapshot['segments'][0]['base_address']=65537
    with pytest.raises(ValueError):decode_snapshot(app,snapshot,address='1.1.1',product_sha256=snapshot['source_sha256'])


@pytest.mark.integration
def test_common_bus_lock_prevents_concurrent_reads_and_switch_actions(tmp_path,monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    _,app,snapshot=fixture(tmp_path)
    started=threading.Event();release=threading.Event()
    async def slow(*args):
        started.set()
        while not release.is_set():await asyncio.sleep(.01)
        return snapshot
    monkeypatch.setattr(devices_routes,'read_configuration',slow)
    bus=FakeBus();bus.management=Management(Connection());monkeypatch.setattr(app_module,'BusMonitor',lambda *a,**kw:bus)
    store=ProjectStore.create(tmp_path/'project.json',project_raw(),'Test')
    with TestClient(app_module.create_app(store=store,products=[tmp_path / 'product-data'],gateway_ip='test')) as client:
        data=client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json();body={'fingerprint':data['fingerprint']}
        with ThreadPoolExecutor(max_workers=1) as executor:
            running=executor.submit(client.post,'/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read',json=body)
            try:
                assert started.wait(3)
                assert client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read',json=body).status_code==409
                assert client.post('/api/controls/anything/read').status_code==409
            finally:release.set()
            assert running.result(timeout=5).status_code==200


def test_a_reading_is_decoded_and_stored_off_the_event_loop(tmp_path, monkeypatch):
    # Decoding with the product formulas takes seconds; on the event loop it would stall the tunnel acknowledgements
    product, app, sample = fixture(tmp_path)
    monkeypatch.setattr(reader, 'read_raw_tables', tables)
    conn = Connection(); bus = FakeBus(); bus.management = Management(conn)
    monkeypatch.setattr(app_module, 'BusMonitor', lambda *a, **kw: bus)
    threads = []
    original = devices_routes.save_reading

    def recording(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            threads.append('event loop')
        except RuntimeError:
            threads.append('worker')
        return original(*args, **kwargs)

    monkeypatch.setattr(devices_routes, 'save_reading', recording)
    store = ProjectStore.create(tmp_path / 'project.json', project_raw(), 'Test')
    with TestClient(app_module.create_app(store=store, products=[tmp_path / 'product-data'], gateway_ip='test')) as client:
        data = client.get('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration').json()
        response = client.post('/api/devices/2917dbd20f7b5633ba519ca8077600e1/configuration/read',
                               json={'fingerprint': data['fingerprint']})
        assert response.status_code == 200, response.text
    assert threads and set(threads) == {'worker'}
