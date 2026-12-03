import asyncio
import copy
import hashlib
from types import SimpleNamespace
from xml.etree import ElementTree as E

import pytest
from xknx.telegram import apci

from knxplain.products.application import Application
from knxplain.downloads.evidence import identity_read_targets, validated_identity_properties
from knxplain.downloads.resources import build_resources, bind_load_plan
from knxplain.configuration.image import build_image, verify_image
from knxplain.configuration import reader as reader
from configuration.test_configuration_reader import Connection, Management, tables
from downloads.test_download_resources import setup_resources
from cross_cutting.test_parameter_memory import fixture


def with_identity_mappings(app):
    resources = app.mask_definition.find('.//Resources')
    for name,index in [('ApplicationId','4'),('PeiprogId','5')]:
        r = E.SubElement(resources,'Resource',Name=name,Access='remote')
        E.SubElement(r,'Location',AddressSpace='SystemProperty',InterfaceObjectRef=index,PropertyID='13',StartAddress='0')
        E.SubElement(r,'ResourceType',Length='5')
    return app


def capture_snapshot():
    raw=bytes.fromhex('0000000000')  # Actually read zero identity, not an assumed default.
    record={'object_index':5,'object_reference':5,'property_id':13,'object_type':4,'count':1,'data_type':21,
            'data_hex':raw.hex(),'sha256':hashlib.sha256(raw).hexdigest()}
    def read(pid):
        return {'type':'PropertyValueRead','object_index':5,'property_id':pid,'start_index':1,'count':1}
    desc={'type':'PropertyDescriptionRead','object_index':5,'property_id':13}
    return {'resource_properties':[{'before':record,'after':copy.deepcopy(record)}],
            'audit':[read(1),desc,read(13),{'type':'MemoryRead','address':100,'count':1},read(1),desc,read(13)]}


def test_only_correctly_mapped_program_resources_are_requested():
    app,_=setup_resources();with_identity_mappings(app)
    assert identity_read_targets(app)==[(4,13),(5,13)]
    app.mask_definition.find('.//Resource[@Name="PeiprogId"]/Location').set('InterfaceObjectRef','4')
    assert identity_read_targets(app)==[(4,13)]


def captured_object_five():
    """The mapped application, its image and the captured snapshot of the stable object-five identity."""
    app,image=setup_resources();with_identity_mappings(app)
    snapshot=capture_snapshot();image['source_snapshot'].update(snapshot)
    return app,image,snapshot


def test_stable_object_five_identity_is_real_captured_data():
    app,_,snapshot=captured_object_five()
    result=validated_identity_properties(app,snapshot)
    assert result[0]['object_type']==4 and result[0]['data_hex']=='0000000000'
    assert result[0]['source']=='stable_profile_resource_capture'


def test_captured_identity_resources_are_ignored_by_v3_and_used_by_v4():
    app,image,_=captured_object_five()
    # Existing v3 semantics ignore new captured resources; v4 explicitly uses them.
    old=build_resources(app,image)
    new=build_resources(app,image,captured_identities=True)
    assert all(p['object_index']!=5 for p in old['properties'])
    assert any(p['object_index']==5 for p in new['properties'])


def test_a_captured_object_five_identity_binds_the_missing_profile_property():
    app,image,_=captured_object_five()
    new=build_resources(app,image,captured_identities=True)
    op=copy.deepcopy(image['load_plan']['operations'][-1]);op['attributes']['ObjIdx']='5';op['property_request']['object_index']=5
    op['index']=len(image['load_plan']['operations']);image['load_plan']['operations'].append(op)
    image['load_plan']['blockers'].append({'code':'profile_image_property_unbound','index':op['index']})
    plan=bind_load_plan(app,image,new)
    assert plan['operations'][-1]['prepared_data_hex']=='0000000000' and not plan['blockers']


@pytest.mark.parametrize('mutation',['changed','wrong_type','wrong_pdt','bad_hash','missing_read','missing_description','no_bracket','wrong_object','duplicate','wrong_size','early_type_reads','boolean_count'])
def test_unproven_or_malformed_program_resources_are_rejected(mutation):
    app,_=setup_resources();with_identity_mappings(app);s=capture_snapshot()
    record=s['resource_properties'][0]
    if mutation=='changed': record['after']['data_hex']='0000000001'
    elif mutation=='wrong_type': record['before']['object_type']=3;record['after']=copy.deepcopy(record['before'])
    elif mutation=='wrong_pdt': record['before']['data_type']=20;record['after']=copy.deepcopy(record['before'])
    elif mutation=='bad_hash': record['before']['sha256']='0'*64;record['after']=copy.deepcopy(record['before'])
    elif mutation=='missing_read': s['audit'].pop()
    elif mutation=='missing_description': s['audit'].pop(5)
    elif mutation=='no_bracket': s['audit'].append({'type':'MemoryRead','address':100,'count':1})
    elif mutation=='wrong_object': record['before']['object_index']=6;record['after']=copy.deepcopy(record['before'])
    elif mutation=='duplicate': s['resource_properties'].append(copy.deepcopy(record))
    elif mutation=='wrong_size': record['before']['data_hex']='00';record['after']=copy.deepcopy(record['before'])
    elif mutation=='boolean_count': record['before']['count']=True;record['after']=copy.deepcopy(record['before'])
    else: s['audit'].insert(0,s['audit'].pop(4))
    with pytest.raises(ValueError): validated_identity_properties(app,s)


def bracketed_reader(tmp_path,monkeypatch,change_after):
    """The application, the fake connection and the product sample of a read; with change_after the identity of object 5
    differs from the second read on."""
    _,original,sample=fixture(tmp_path)
    original.program.set('MaskVersion','MV-07B0');app=Application(original.program)
    mapped,_=setup_resources();with_identity_mappings(mapped);app.mask_definition=mapped.mask_definition
    monkeypatch.setattr(reader,'read_raw_tables',tables)
    original_property=reader._property
    async def property_read(conn,index,pid,**kwargs):
        if pid==23:
            return {'object_index':3,'property_id':23,'count':0,'data_hex':'','data_type':18,'sha256':hashlib.sha256(b'').hexdigest()}
        return await original_property(conn,index,pid,**kwargs)
    monkeypatch.setattr(reader,'_property',property_read)
    class ResourceConnection(Connection):
        def __init__(self): super().__init__();self.object_five_reads=0
        async def request(self,payload,**kwargs):
            if isinstance(payload,apci.DeviceDescriptorRead):
                self.sent.append(payload);return SimpleNamespace(payload=SimpleNamespace(descriptor=0,value=0x07B0))
            if isinstance(payload,apci.PropertyDescriptionRead):
                self.sent.append(payload);return SimpleNamespace(payload=SimpleNamespace(property_id=13,type_=21,max_count=1))
            if isinstance(payload,apci.PropertyValueRead):
                if payload.property_id==1:
                    self.sent.append(payload);kind={3:9,4:3,5:4}.get(payload.object_index,payload.object_index)
                    return SimpleNamespace(payload=SimpleNamespace(data=kind.to_bytes(2,'big'),count=1))
                if payload.property_id==13:
                    self.sent.append(payload)
                    data=bytes.fromhex('0001000110') if payload.object_index==4 else bytes(5)
                    if payload.start_index==0: data=b'\x00\x01'
                    elif payload.object_index==5:
                        self.object_five_reads+=1
                        if change_after and self.object_five_reads>1: data=bytes.fromhex('0000000001')
                    return SimpleNamespace(payload=SimpleNamespace(data=data,count=1))
            return await super().request(payload,**kwargs)
    return app,ResourceConnection(),sample


def test_reader_refuses_a_program_resource_that_changes_between_the_brackets(tmp_path,monkeypatch):
    app,conn,sample=bracketed_reader(tmp_path,monkeypatch,change_after=True)
    with pytest.raises(reader.ConfigurationReadError,match='Programm-Ressource'):
        asyncio.run(reader.read_configuration(Management(conn),'1.1.1',app,sample['source_sha256']))
    assert all(type(p) in reader.READ_APCI for p in conn.sent)


def test_reader_brackets_program_resources_and_never_dispatches_writes(tmp_path,monkeypatch):
    app,conn,sample=bracketed_reader(tmp_path,monkeypatch,change_after=False)
    s=asyncio.run(reader.read_configuration(Management(conn),'1.1.1',app,sample['source_sha256']))
    assert len(validated_identity_properties(app,s))==2
    assert s['resource_properties'][1]['before']['object_type']==4
    image=build_image(app,s,{},address='1.1.1',product_sha256=sample['source_sha256'])
    assert any(p['object_index']==5 for p in image['download_resources']['properties'])
    verify_image(app,image,address='1.1.1',product_sha256=sample['source_sha256'])
    assert all(type(p) in reader.READ_APCI for p in conn.sent)
