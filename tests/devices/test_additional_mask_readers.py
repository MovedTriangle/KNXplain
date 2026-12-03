"""Independent byte vectors: resource addresses are literals, not read from schemas.

Synthetic protocol peers; no hardware evidence. Expected data follows Resources
03.05.01 and the pinned ETS master definitions (see fixtures/mask-readers).
"""
import asyncio
from types import SimpleNamespace

import pytest
from xknx.telegram import apci

from knxplain.devices import reader
from knxplain.devices.masks.access import DeviceAccess
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.memory_tables import ByteTables

from mask_peers import ADDRESS, ASSOCIATION, PROGRAM, Management, Peer, WirePeer
from family_products import (LEGACY_PARAMETER, SYSTEM300_PARAMETER, SYSTEM_B_IO_LIST, SYSTEM_B_PARAMETER,
                             with_procedure_memory)


def parameter_property(mask, descriptor):
    """(reference in the product, runtime index the peer answers) of the synthetic parameter property."""
    if mask != 0x0300:
        return SYSTEM_B_PARAMETER
    return LEGACY_PARAMETER if descriptor == '01000000000000000000' else SYSTEM300_PARAMETER


def tables_ok(raw):
    actual = raw.decode()
    assert actual.group_addresses == ('1/1/1', '2/2/52')
    assert actual.links == {(4, '1/1/1'), (7, '2/2/52'), (8, '1/1/1')}


@pytest.mark.parametrize('mask', [0x0010,0x0011,0x0012,0x0013,0x1011,0x1012,0x1013])
def test_bcu1_memory_identity_and_page1_pointer(mask):
    pl = mask in {0x1011,0x1012,0x1013}
    addresses = bytes.fromhex('03110189011234') if pl else ADDRESS
    peer = Peer(memory={260: PROGRAM[1:], 273: b'\x80', 278: addresses, 384: ASSOCIATION})
    profile = MaskCatalog().resolve(mask)
    module = reader.READERS[profile.family]
    assert asyncio.run(module.read_program(peer, profile)) == (None, PROGRAM)
    raw = asyncio.run(module.read_tables(peer, profile))
    tables_ok(raw)
    assert raw.address_location == 278 and raw.association_location == 384
    if pl:
        assert raw.details()['pl_responders'] == [True, False]
    assert all(c[0] == 'memory' for c in peer.calls)
    assert not profile.supports('order_info')


@pytest.mark.parametrize('mask', [0x0020,0x0021,0x0025])
@pytest.mark.parametrize('style', ['simple','lsm'])
def test_bcu2_distinguishes_simple_and_lsm_pointers(mask, style):
    from knxplain.devices.masks.system2 import reader as family
    profile = MaskCatalog().resolve(mask)
    peer = Peer(memory={273: b'\x80', 278: ADDRESS, 384: ASSOCIATION, 512: ADDRESS, 768: ASSOCIATION},
                properties={(3,13):PROGRAM, (1,5):b'\1', (2,5):b'\1', (1,7):b'\2\0', (2,7):b'\3\0'})
    assert asyncio.run(family.read_program(peer, profile)) == (3, PROGRAM)
    raw = asyncio.run(family.read_tables(peer, profile, style=style))
    tables_ok(raw)
    assert raw.address_location == (278 if style == 'simple' and mask != 0x0025 else 512)
    assert raw.association_location == (384 if style == 'simple' and mask != 0x0025 else 768)


@pytest.mark.parametrize('mask,program_memory,lsm_memory,pointer_memory', [
    (0x0700, True, True, True), (0x0701, False, True, False),
    (0x2705, False, False, False), (0x5705, False, True, False)])
def test_other_system7_masks_use_their_concrete_resources(mask, program_memory, lsm_memory, pointer_memory):
    profile = MaskCatalog().resolve(mask)
    memory = {16384: ADDRESS, 16640: ASSOCIATION}
    props = {}
    if program_memory:
        memory[46821] = PROGRAM
    else:
        props[3,13] = PROGRAM
    if lsm_memory:
        memory[46826] = b'\1\1'
    else:
        props.update({(1,5):b'\1',(2,5):b'\1'})
    if pointer_memory:
        memory[46840] = b'\x41\0'
    else:
        props[2,7] = b'\x41\0'
    peer = Peer(memory=memory, properties=props)
    family = reader.READERS['system7']
    assert asyncio.run(family.read_program(peer, profile))[1] == PROGRAM
    tables_ok(asyncio.run(family.read_tables(peer, profile)))
    assert profile.supports('communication_tables') and profile.supports('offline_download')


@pytest.mark.parametrize('mask', [0x17B0,0x27B0,0x57B0])
def test_system_b_media_use_typed_properties_without_compact_heuristics(mask):
    profile = MaskCatalog().resolve(mask)
    peer = Peer(properties={(1,1):b'\0\1',(2,1):b'\0\2',(4,1):b'\0\3',(4,13):PROGRAM,
                            (1,5):b'\1',(2,5):b'\1',
                            (1,23):(2,ADDRESS[3:]),(2,23):(4,bytes.fromhex('000100040002000700010008'))},
                descriptions={(1,23):4,(2,23):20})
    family = reader.READERS['system_b']
    assert asyncio.run(family.read_program(peer, profile)) == (4, PROGRAM)
    tables_ok(asyncio.run(family.read_tables(peer, profile)))
    assert profile.supports('communication_tables') and profile.supports('offline_download')


@pytest.mark.parametrize('descriptor', ['01000000000000000000','01000001000000000000'])
def test_system300_live_descriptor_then_exact_variant(monkeypatch, descriptor):
    modern = descriptor == '01000001000000000000'
    io_list = bytes.fromhex('00000009000300020001')  # types 9,3,2,1 deliberately reordered
    props = {(0,72):bytes.fromhex(descriptor),(0,71):(2,io_list)}
    if modern:
        props.update({(2,13):PROGRAM,(4,5):b'\1',(3,5):b'\1',
                      (4,23):(2,ADDRESS[3:]),(3,23):(4,bytes.fromhex('000100040002000700010008'))})
        descriptions={(4,23):0x12,(3,23):20}  # PDT_GENERIC_02 as the mask declares
    else:
        props.update({(7,13):PROGRAM,(1,5):b'\1',(6,5):b'\1',(1,23):(1,ADDRESS),(6,23):(1,ASSOCIATION)})
        descriptions={}
    peer=Peer(properties=props, descriptions=descriptions)
    monkeypatch.setattr(reader, 'access_for', lambda conn:peer)
    profile=asyncio.run(reader.resolve_live_profile(None, 0x0300))
    assert peer.calls == [('property',0,72,1,1)]
    assert profile.management_descriptor == descriptor
    assert asyncio.run(reader.read_program_version(None, profile)).as_dict() == {'manufacturer':1,'number':258,'version':3}
    tables_ok(asyncio.run(reader.read_raw_tables(None, profile)))


def read_coupler_filter_table(monkeypatch, mask, size, service, address):
    """Run the family reader against a peer that holds a filter table: GA 0/0/1, 0/0/232 and the last bit set."""
    raw = bytearray(size)
    raw[0] = 3  # zero is broadcast, ignored; address one is included
    raw[29] = 1  # Resources example 021D -> GA 0/232 = 0/0/232
    raw[-1] = 128
    peer = Peer(memory={address:bytes(raw)},properties={(0,71):(2,bytes.fromhex('0000000600090006')),
                (1,5):b'\1',(3,5):b'\1',(3,7):address.to_bytes(4,'big'),(3,67):b'\1'})
    async def router_memory(start,count):
        assert service == 'router'
        peer.calls.append(('router',start,count))
        return bytes(raw)
    peer.router_memory = router_memory
    monkeypatch.setattr(reader,'access_for',lambda conn:peer)
    profile = MaskCatalog().resolve(mask)
    result = asyncio.run(reader.read_family_details(None,profile))['filter_table']
    assert result['raw'] == bytes(raw).hex() and result['size'] == size
    return result, peer, profile


@pytest.mark.parametrize('mask,size,service,address,last_group_address,expected_call', [
    (0x0900,3584,'router',512,'13/7/255',('router',512,3584)),
    (0x0910,3584,'router',512,'13/7/255',('router',512,3584)),
    (0x0911,3584,'router',512,'13/7/255',('router',512,3584)),
    (0x0912,8192,'router',512,'31/7/255',('router',512,8192)),
    (0x091A,8192,'router',512,'31/7/255',('router',512,8192)),
    (0x1900,4096,'memory',16387,'15/7/255',('memory',16387,4096))])
def test_couplers_read_their_own_service_size_and_object_occurrence(monkeypatch,mask,size,service,address,
                                                                    last_group_address,expected_call):
    result, peer, profile = read_coupler_filter_table(monkeypatch, mask, size, service, address)
    assert result['group_addresses'] == ['0/0/1','0/0/232',last_group_address]
    assert result['use'] is None
    assert ('property',3,67,1,1) not in peer.calls
    assert not profile.supports('tables')
    assert expected_call in peer.calls
    assert not profile.supports('offline_download')


def test_relative_memory_coupler_reads_the_filter_table_use_flag(monkeypatch):
    result, peer, profile = read_coupler_filter_table(monkeypatch, 0x2920, 8192, 'relative', 0x12345)
    assert result['group_addresses'] == ['0/0/1','0/0/232','31/7/255']
    assert result['use'] == {'raw': '01', 'in_use': True}
    assert ('property',3,67,1,1) in peer.calls
    assert not profile.supports('tables')
    assert ('memory',0x12345,8192) in peer.calls
    assert not profile.supports('offline_download')


def test_coupler_reports_unused_filter_table(monkeypatch):
    # ETS CommunicationTableFormatterRouter writes no filter table if this value is 0.
    raw = bytes(8192)
    peer = Peer(memory={0x12345: raw}, properties={(0,71):(2,bytes.fromhex('0000000600090006')),
                (3,5):b'\1',(3,7):(0x12345).to_bytes(4,'big'),(3,67):b'\0'})
    monkeypatch.setattr(reader,'access_for',lambda conn:peer)
    result = asyncio.run(reader.read_family_details(None,MaskCatalog().resolve(0x2920)))['filter_table']
    assert result['use'] == {'raw': '00', 'in_use': False}
    assert result['raw'] == raw.hex()


@pytest.mark.parametrize('mask', [0x0310,0x1310])
def test_cemi_server_reads_type8_and_no_application(monkeypatch,mask):
    peer = Peer(properties={(0,71):(2,bytes.fromhex('0000000b0008')),
                            (2,51):b'\0\x12',(2,52):b'\0',(2,53):b'\0\2'})
    monkeypatch.setattr(reader,'access_for',lambda conn:peer)
    profile=MaskCatalog().resolve(mask)
    info=asyncio.run(reader.read_family_details(None,profile))
    assert info['object_index'] == 2
    assert info['properties']['medium_type']['value'] == 18
    assert not profile.supports('program_identity')
    assert not any(c[0] == 'memory' or c[0] == 'property' and c[2] in {5,13,23} for c in peer.calls)


def test_dummy_makes_no_followup_request(monkeypatch):
    monkeypatch.setattr(reader,'access_for',lambda conn:object())
    assert asyncio.run(reader.read_family_details(None,0x0001))['status'] == 'not_applicable'


@pytest.mark.parametrize('mask,expected_paths', [
    (0x6800, ['/dev/sn','/dev/ia','/dev/mid','/dev/model','/dev/fwv','/dev/hwv','/ap/pv','/a/lsm','/fp/g','/fp/r','/fp/p','/p','/fp/gm']),
    (0x6900, ['/dev/sn','/dev/ia','/dev/mid','/dev/model','/p/netip/mcast','/p/netip/ttl','/p/netip/ipassignmentmethod','/p/netip/ipaddress','/p/netip/subnetmask','/p/netip/defaultgateway'])])
def test_iot_paths_json_decoding_and_no_classic_management(mask,expected_paths):
    class CoapPeer:
        calls=[]
        async def get_resource(self,path,*,accept):
            self.calls.append((path,accept))
            if path in {'/fp/g','/fp/r','/fp/p','/p','/fp/gm'}:
                return 40,b''
            return 50,b'{"1":42}'
    peer=CoapPeer()
    result=asyncio.run(reader.read_family_details(peer,mask))
    assert peer.calls == [(p,40 if p in {'/fp/g','/fp/r','/fp/p','/p','/fp/gm'} else 50) for p in expected_paths]
    assert all((x['raw'] == '7b2231223a34327d' and x['value'] == {'1':42}) if x['content_format']==50
               else x['raw']=='' and x['value']==[] for x in result['resources'].values())
    assert result['written'] is False


@pytest.mark.parametrize('mask',[0x6800,0x6900])
def test_iot_does_not_fall_back_to_classic_management(mask):
    with pytest.raises(UnsupportedMask, match='CoAP'):
        asyncio.run(reader.read_family_details(object(),mask))


@pytest.mark.parametrize('address,association',[(b'',ASSOCIATION),(ADDRESS[:-1],ASSOCIATION),(ADDRESS,ASSOCIATION[:-1]),(ADDRESS,b'\1\3\0')])
def test_bad_byte_tables_are_rejected(address,association):
    with pytest.raises(UnsupportedLayout):
        ByteTables(address,association).decode()


def test_pointer_cycle_is_rejected_before_a_memory_read():
    from dataclasses import replace
    from knxplain.devices.masks.resources import ResourceAccess
    profile=MaskCatalog().resolve(0x0010)
    profile=replace(profile, resources=(b'<Resource Name="x" Access="remote"><Location AddressSpace="Pointer" PtrResource="x"/><ResourceType Length="1" Flavour="Ptr_StandardMemory100"/><AccessRights Read="Runtime"/></Resource>',))
    peer=Peer()
    with pytest.raises(UnsupportedLayout,match='Zyklische'):
        asyncio.run(ResourceAccess(peer,profile).read('x'))
    assert peer.calls == []


@pytest.mark.parametrize('extended',[False,True])
def test_real_memory_service_codec_chunking_and_response_validation(extended):
    class Wire:
        calls=[]
        async def request(self,*,payload):
            self.calls.append(payload)
            assert len(payload.to_knx()) <= 6
            if extended:
                return SimpleNamespace(payload=apci.MemoryExtendedReadResponse(return_code=0,address=payload.address,data=b'x'*payload.count))
            return SimpleNamespace(payload=apci.RouterMemoryResponse(memory_address=payload.memory_address,data=b'x'*payload.number))
    wire=Wire()
    access=DeviceAccess(wire,None,None)
    result=asyncio.run(access.memory(0x12345,19) if extended else access.router_memory(512,19))
    assert result == b'x'*19 and len(wire.calls) == 3


CONFIG_CASES = [
    (0x0010,None),(0x0011,None),(0x0012,None),(0x0013,None),
    (0x1011,None),(0x1012,None),(0x1013,None),
    (0x0020,None),(0x0021,None),(0x0025,None),
    (0x0700,None),(0x0701,None),(0x2705,None),(0x5705,None),
    (0x17B0,None),(0x27B0,None),(0x57B0,None),
    (0x0300,'01000000000000000000'),(0x0300,'01000001000000000000')]


def parameter_case(mask, descriptor):
    """Independent response map and mutable copy of a stable synthetic product."""
    from pathlib import Path
    from xml.etree import ElementTree as E
    from knxplain.products.application import Application
    from knxplain.devices.masks.inventory import DEFINITIONS
    root=E.parse(Path(__file__).parents[1]/'fixtures'/'mask-readers'/'application.xml').getroot()
    identifier=f'MV-{mask:04X}' + (f'-{descriptor}' if descriptor else '')
    root.set('MaskVersion',identifier)
    property_parameters=mask in {0x0300,0x17B0,0x27B0,0x57B0}
    if property_parameters:
        root.find('Static/Code').clear()
        parameter=root.find('Static/Parameters/Parameter')
        parameter.remove(parameter.find('Memory'))
        E.SubElement(parameter,'Property',ObjectIndex=str(parameter_property(mask,descriptor)[0]),PropertyId='80',
                     Offset='0',BitOffset='0')
    app=Application(root)
    app.mask_definition=E.fromstring(DEFINITIONS[identifier.upper()].DEFINITION_XML)
    memory={4096:b'\x2a'}
    at=parameter_property(mask,descriptor)[1],80
    props={at:(1,b'\x2a'),(0,56):b'\0\x0f',(0,15):b'TEST      '}
    descriptions={at:2}
    if mask in {0x0010,0x0011,0x0012,0x0013,0x1011,0x1012,0x1013}:
        memory.update({260:PROGRAM[1:],273:b'\x80',278:ADDRESS,384:ASSOCIATION,96:b'\x30'})
    elif mask in {0x0020,0x0021,0x0025}:
        memory.update({512:ADDRESS,768:ASSOCIATION,277:b'\0'})
        props.update({(3,13):PROGRAM,(3,5):b'\1',(1,5):b'\1',(2,5):b'\1',(1,7):b'\2\0',(2,7):b'\3\0'})
    elif mask in {0x0700,0x0701,0x2705,0x5705}:
        memory.update({16384:ADDRESS,16640:ASSOCIATION})
        if mask == 0x0700:
            memory.update({46821:PROGRAM,46840:b'\x41\0',46599:b'OLDORDER '})
        else:
            props.update({(3,13):PROGRAM,(2,7):b'\x41\0'})
        if mask == 0x2705:
            props.update({(1,5):b'\1',(2,5):b'\1',(3,5):b'\1'})
        else:
            memory[46826]=b'\1\1'
        if mask == 0x5705:
            props[3,5]=b'\1'  # PropertyMappedLsms: the load state of the application object
        memory[46828]=b'\1'
    elif mask in {0x17B0,0x27B0,0x57B0}:
        props.update({(0,71):SYSTEM_B_IO_LIST,(1,1):b'\0\1',(2,1):b'\0\2',(3,1):b'\0\x09',(4,1):b'\0\3',(4,13):(5,PROGRAM),
                      (4,5):b'\1',(1,5):b'\1',(2,5):b'\1',(1,23):(2,ADDRESS[3:]),
                      (2,23):(4,bytes.fromhex('000100040002000700010008')),(3,23):(2,b'\0\0'),
                      (5,1):b'\0\4',(5,13):(5,bytes(5))})
        # Program identity resources ApplicationId (object 4) and PeiprogId (object 5), PDT_GENERIC_05
        descriptions.update({(1,23):4,(2,23):20,(3,23):18,(4,13):21,(5,13):21})
        if mask == 0x17B0:  # GroupAcknowledgeTable, PDT_BITSET8
            props[1,53], descriptions[1,53] = (1,b'\0'), 51
    elif descriptor == '01000000000000000000':
        props.update({(0,72):bytes.fromhex(descriptor),(7,13):PROGRAM,(7,5):b'\1',
                      (1,5):b'\1',(6,5):b'\1',(1,23):(1,ADDRESS),(6,23):(1,ASSOCIATION)})
    else:
        props.update({(0,72):bytes.fromhex(descriptor),(0,71):(2,bytes.fromhex('00000009000300020001')),
                      (2,13):PROGRAM,(2,5):b'\1',(4,5):b'\1',(3,5):b'\1',
                      (4,23):(2,ADDRESS[3:]),(3,23):(4,bytes.fromhex('000100040002000700010008')),
                      (1,51):(6,bytes(6))})
        descriptions.update({(4,23):0x12,(3,23):20,(1,51):0x16})  # PDT_GENERIC_02 as the mask declares
    # System 1/2 mask procedures write the system area from the image; the capture reads those ranges too
    memory=with_procedure_memory(app,memory,'lsm' if mask in {0x0020,0x0021,0x0025} else None)
    return app,Peer(memory=memory,properties=props,descriptions=descriptions)



# Masks without property-mapped LSMs (BCU1, 0700, 0701) prove their state through the family resource;
# every other mask reports the load state of the application object.
RESOURCE_STATE_CASES = [
    (0x0010,None),(0x0011,None),(0x0012,None),(0x0013,None),
    (0x1011,None),(0x1012,None),(0x1013,None),
    (0x0700,None),(0x0701,None)]
PROPERTY_LSM_CASES = [
    (0x0020,None),(0x0021,None),(0x0025,None),
    (0x2705,None),(0x5705,None),
    (0x17B0,None),(0x27B0,None),(0x57B0,None),
    (0x0300,'01000000000000000000'),(0x0300,'01000001000000000000')]


def capture_parameter_case(mask,descriptor):
    from knxplain.configuration.reader import read_configuration
    app,peer=parameter_case(mask,descriptor)
    wire=WirePeer(mask,peer)
    snapshot=asyncio.run(read_configuration(Management(wire),'1.1.1',app,'a'*64))
    return app,wire,snapshot


@pytest.mark.parametrize('mask,descriptor',CONFIG_CASES)
def test_new_family_capture_decodes_offline_to_the_parameter_value(mask,descriptor):
    from knxplain.configuration.decoding import decode_snapshot
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    decoded=decode_snapshot(app,snapshot,address='1.1.1',product_sha256='a'*64)
    assert decoded['values'] == {'M-0001_A-0102-03-0000_P-1_R-1':'42'}


@pytest.mark.parametrize('mask,descriptor',CONFIG_CASES)
def test_new_family_capture_is_complete_and_unwritten(mask,descriptor):
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    assert snapshot['complete'] and snapshot['written'] is False


@pytest.mark.parametrize('mask,descriptor',CONFIG_CASES)
def test_new_family_capture_names_the_mask_family_of_the_catalog(mask,descriptor):
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    assert snapshot['mask_family'] == MaskCatalog().resolve(mask).family


@pytest.mark.parametrize('mask,descriptor',RESOURCE_STATE_CASES)
def test_masks_without_property_lsms_capture_unchanged_state_evidence(mask,descriptor):
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    assert snapshot['application_state_evidence']['before'] == snapshot['application_state_evidence']['after']


@pytest.mark.parametrize('mask,descriptor',PROPERTY_LSM_CASES)
def test_masks_with_property_lsms_capture_the_loaded_state_before_and_after(mask,descriptor):
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    assert snapshot['application_load_state_before'] == snapshot['application_load_state_after'] == '01'


@pytest.mark.parametrize('mask,descriptor',CONFIG_CASES)
def test_new_family_capture_sends_only_read_telegrams_starting_with_the_descriptor(mask,descriptor):
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    assert type(wire.sent[0]) is apci.DeviceDescriptorRead
    assert all(type(p) in {apci.DeviceDescriptorRead,apci.PropertyValueRead,apci.PropertyDescriptionRead,apci.MemoryRead} for p in wire.sent)


@pytest.mark.parametrize('mask,descriptor',RESOURCE_STATE_CASES)
def test_decoding_rejects_a_snapshot_whose_state_evidence_changed(mask,descriptor):
    from knxplain.configuration.decoding import decode_snapshot, SnapshotError
    import copy
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    changed=copy.deepcopy(snapshot)
    changed['application_state_evidence']['after']='00'
    with pytest.raises(SnapshotError):
        decode_snapshot(app,changed,address='1.1.1',product_sha256='a'*64)


@pytest.mark.parametrize('mask,descriptor',PROPERTY_LSM_CASES)
def test_decoding_rejects_a_snapshot_whose_load_state_changed(mask,descriptor):
    from knxplain.configuration.decoding import decode_snapshot, SnapshotError
    import copy
    app,wire,snapshot=capture_parameter_case(mask,descriptor)
    changed=copy.deepcopy(snapshot)
    changed['application_load_state_after']='00'
    with pytest.raises(SnapshotError):
        decode_snapshot(app,changed,address='1.1.1',product_sha256='a'*64)


@pytest.mark.parametrize('mask,descriptor',CONFIG_CASES)
def test_new_family_capture_rejects_changed_program_after_parameter_read(mask,descriptor):
    from knxplain.configuration.reader import read_configuration
    from knxplain.configuration.errors import ConfigurationReadError
    app,peer=parameter_case(mask,descriptor)
    original_memory,original_property=peer.memory,peer.property
    async def memory(address,count,max_apdu=15):
        raw=await original_memory(address,count,max_apdu)
        if address == 4096:
            if mask in {0x0010,0x0011,0x0012,0x0013,0x1011,0x1012,0x1013}:
                peer.patch(260,bytes.fromhex('01010204'))
            elif mask == 0x0700:
                peer.data[46821]=PROGRAM[:-1]+b'\4'
            else:
                peer.props[3,13]=PROGRAM[:-1]+b'\4'
        return raw
    async def property(index,pid,count=1,start=1,max_apdu=15):
        raw=await original_property(index,pid,count,start,max_apdu)
        if (index,pid,start)==(parameter_property(mask,descriptor)[1],80,1):
            application_index=4 if mask != 0x0300 else 7 if descriptor=='01000000000000000000' else 2
            peer.props[application_index,13]=PROGRAM[:-1]+b'\4'
        return raw
    peer.memory,peer.property=memory,property
    with pytest.raises(ConfigurationReadError,match='Programmidentität') as failure:
        asyncio.run(read_configuration(Management(WirePeer(mask,peer)),'1.1.1',app,'a'*64))
    assert failure.value.snapshot['complete'] is False


def inspect_parameter_case(mask,descriptor):
    from knxplain.devices.discovery import inspect_device
    _,peer=parameter_case(mask,descriptor)
    wire=WirePeer(mask,peer)
    return asyncio.run(inspect_device(Management(wire),'1.1.1',{},{})), wire


# The address table as the reader sees it: whole for memory layouts, without its 3-byte header for typed properties.
WHOLE, WITHOUT_HEADER = ADDRESS.hex(), ADDRESS[3:].hex()
DISCOVERY_CASES = [(mask,descriptor,WHOLE) for mask,descriptor in CONFIG_CASES[:14]] + [
    (0x17B0,None,WITHOUT_HEADER),(0x27B0,None,WITHOUT_HEADER),(0x57B0,None,WITHOUT_HEADER),
    (0x0300,'01000000000000000000',WHOLE),(0x0300,'01000001000000000000',WITHOUT_HEADER)]


@pytest.mark.parametrize('mask,descriptor,address_table',DISCOVERY_CASES)
def test_discovery_uses_the_same_additional_family_readers(mask,descriptor,address_table):
    observation,wire=inspect_parameter_case(mask,descriptor)
    assert observation['problem'] is None, observation
    assert observation['program'] == {'manufacturer':1,'number':258,'version':3}
    assert observation['tables']['links'] == [[4,'1/1/1'],[7,'2/2/52'],[8,'1/1/1']]
    assert observation['table_reading']['address'] == address_table
    assert type(wire.sent[0]) is apci.DeviceDescriptorRead


@pytest.mark.parametrize('descriptor',['01000000000000000000','01000001000000000000'])
def test_discovery_of_a_system300_device_probes_the_management_descriptor_first(descriptor):
    _,wire=inspect_parameter_case(0x0300,descriptor)
    assert type(wire.sent[1]) is apci.PropertyValueRead and wire.sent[1].property_id == 72


def test_discovery_of_a_system7_device_with_old_order_info_reads_it_from_memory():
    observation,wire=inspect_parameter_case(0x0700,None)
    assert observation['order_info'] == 'OLDORDER '
    assert not any(isinstance(p,apci.PropertyValueRead) and p.property_id == 15 for p in wire.sent)


@pytest.mark.parametrize('mask',[0x0310,0x1310,0x0001])
def test_discovery_keeps_special_devices_without_application_probes(mask):
    from knxplain.devices.discovery import inspect_device
    peer=Peer(properties={(0,71):(2,bytes.fromhex('00000008000b')),(1,51):b'\0\x12',(1,52):b'\0',(1,53):b'\0\2'})
    wire=WirePeer(mask,peer)
    observation=asyncio.run(inspect_device(Management(wire),'1.1.1',{},{}))
    assert observation['problem'] is None
    assert observation['program'] is None and observation['tables'] is None
    if mask == 0x0001:
        assert len(wire.sent) == 1
    else:
        assert observation['family_details']['properties']['medium_type']['value'] == 18


def test_unknown_system300_descriptor_stops_before_program_or_table_requests(monkeypatch):
    peer=Peer(properties={(0,72):b'\xff'*10})
    monkeypatch.setattr(reader,'access_for',lambda conn:peer)
    with pytest.raises(UnsupportedMask,match='Descriptor-Variante'):
        asyncio.run(reader.resolve_live_profile(None,0x0300))
    assert peer.calls == [('property',0,72,1,1)]


@pytest.mark.parametrize('payload',[b'{"1":1,"1":2}',b'{"1":NaN}',b'\xff',b'[',b' '*65537])
def test_iot_rejects_ambiguous_non_json_and_oversized_responses(payload):
    from knxplain.devices.masks.iot_point_api.reader import decode_json
    with pytest.raises(UnsupportedLayout):
        decode_json(payload)


@pytest.mark.parametrize('mask',[0x0020,0x0021])
@pytest.mark.parametrize('style_byte,address_location,association_location',[(0,512,768),(0x80,278,384)])
def test_bcu2_automatically_selects_only_the_reported_management_style(mask,style_byte,address_location,association_location):
    from knxplain.devices.masks.system2 import reader as family
    peer=Peer(memory={277:bytes([style_byte]),273:b'\x80',278:ADDRESS,384:ASSOCIATION,
                      512:ADDRESS,768:ASSOCIATION},
              properties={(1,5):b'\1',(2,5):b'\1',(1,7):b'\2\0',(2,7):b'\3\0'})
    raw=asyncio.run(family.read_tables(peer,MaskCatalog().resolve(mask)))
    tables_ok(raw)
    assert (raw.address_location,raw.association_location)==(address_location,association_location)
    assert peer.calls[0] == ('memory',277,1)
    if style_byte:
        assert all(c[0] == 'memory' for c in peer.calls)


def test_iot_reads_link_collection_before_the_individual_json_resources():
    from knxplain.devices.masks.iot_point_api.reader import read_resources
    class Coap:
        calls=[]
        async def get_resource(self,path,*,accept):
            self.calls.append((path,accept))
            return {'/fp/g':(40,b'<0>;ct=50;rt="a,b",</fp/g/2>;ct=50'),
                    '/fp/g/0':(50,b'{"id":0,"ga":[2305],"cflags":3}'),
                    '/fp/g/2':(50,b'{"id":2,"ga":[4660],"cflags":1}')}[path]
    peer=Coap()
    result=asyncio.run(read_resources(peer,{}, {'group_objects':'/fp/g'}))
    assert peer.calls==[('/fp/g',40),('/fp/g/0',50),('/fp/g/2',50)]
    entries=result['resources']['group_objects']['value']
    assert [x['value']['ga'] for x in entries]==[[2305],[4660]]
    assert entries[0]['raw']==b'{"id":0,"ga":[2305],"cflags":3}'.hex()


@pytest.mark.parametrize('payload',[b'<../auth/at>',b'<coap://other/fp/g/1>',b'</auth/at>',b'</fp/g/1>,</fp/g/1>',
                                   b'<1>,',b'<1>;ct="unfinished',b'<%2e%2e%2fauth%2fat>',b'<1>,garbage'])
def test_iot_rejects_foreign_ambiguous_or_malformed_collection_links(payload):
    from knxplain.devices.masks.iot_point_api.reader import collection_paths
    with pytest.raises(UnsupportedLayout):
        collection_paths(payload,'/fp/g')
