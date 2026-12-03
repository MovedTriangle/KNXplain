import copy

import pytest

from knxplain.downloads.tasks import encode_task_event, bind_task_events
from downloads.test_download_absolute import prepare


@pytest.mark.parametrize('name,attrs,expected',[
    ('LdCtrlTaskSegment',{'Address':'4660'},'03021234010083001532'),
    ('LdCtrlTaskPtr',{'InitPtr':'4660','SavePtr':'22136','SerialPtr':'39612'},'0303123456789abc0000'),
    ('LdCtrlTaskCtrl1',{'Address':'4660','Count':'2'},'03041234020000000000'),
    ('LdCtrlTaskCtrl2',{'Callback':'4660','Address':'22136','Seg0':'39612','Seg1':'57072'},'0305123456789abcdef0'),
])
def test_task_events_match_standard_golden_bytes(name,attrs,expected):
    result=encode_task_event(name,dict(attrs,LsmIdx='3'),identity={'pei_type':1,'manufacturer':0x83,'number':0x15,'version':0x32})
    assert result['data_hex']==expected and len(bytes.fromhex(result['data_hex']))==10
    assert result['target']=={'kind':'runtime_lsm_object','lsm_index':3}
    assert result['property_id']==5 and not result['object_resolved']


def test_object_type_target_is_symbolic_and_not_confused_with_lsm_index():
    result=encode_task_event('LdCtrlTaskPtr',{'ObjType':'3','Occurrence':'1','InitPtr':'0','SavePtr':'0','SerialPtr':'0'})
    assert result['target']=={'kind':'runtime_object_type','object_type':3,'occurrence':1}


@pytest.mark.parametrize('mutation',['missing','overflow','negative','both_targets','missing_target','missing_identity'])
def test_invalid_task_fields_never_default_to_zero(mutation):
    attrs={'LsmIdx':'3','InitPtr':'1','SavePtr':'2','SerialPtr':'3'}
    name='LdCtrlTaskPtr'
    if mutation=='missing':attrs.pop('SavePtr')
    elif mutation=='overflow':attrs['InitPtr']='65536'
    elif mutation=='negative':attrs['SerialPtr']='-1'
    elif mutation=='both_targets':attrs['ObjType']='3'
    elif mutation=='missing_target':attrs.pop('LsmIdx')
    else:name='LdCtrlTaskSegment';attrs={'LsmIdx':'3','Address':'1'}
    with pytest.raises(ValueError):encode_task_event(name,attrs)


def test_table_task_does_not_receive_application_identity():
    app,image,plan=prepare('<LdCtrlTaskSegment LsmIdx="1" Address="16384"/>',[])
    original=copy.deepcopy(plan)
    result=bind_task_events(app,image,plan)
    assert result['operations'][0]['prepared_load_event']['data_hex']=='03024000000000000000'
    assert result['task_bindings'][0]['identity']=={'pei_type':0,'manufacturer':0,'number':0,'version':0}
    assert plan==original


def test_typed_table_task_uses_table_identity_and_preserves_occurrence():
    app,image,plan=prepare('<LdCtrlTaskSegment ObjType="2" Occurrence="1" Address="16384"/>',[])
    result=bind_task_events(app,image,plan)
    assert result['operations'][0]['prepared_load_event']['data_hex']=='03024000000000000000'
    assert result['operations'][0]['prepared_load_event']['target']=={'kind':'runtime_object_type','object_type':2,'occurrence':1}


def _task_app():
    app,image,plan=prepare('<LdCtrlTaskSegment LsmIdx="3" Address="19375"/>',[])
    app.id='M-0008_A-20CD-11-AAAA'
    app.program.attrib.update(ApplicationNumber='8397',ApplicationVersion='17',PeiType='0',OriginalManufacturer='M-000A')
    image['source_snapshot']={'application_object':3}
    return app,image,plan


def add_legacy_patch(app):
    from xml.etree import ElementTree as E
    E.SubElement(app.program.find('Static'),'Options',LegacyPatchManufacturerIdInTaskSegment='true')


def keep_the_application(app):
    pass


@pytest.mark.parametrize('change',[keep_the_application,add_legacy_patch],ids=['without legacy patch','with legacy patch'])
def test_task_identity_needs_a_verified_management_style_even_with_legacy_patch(change):
    app,image,plan=_task_app()
    app.mask_definition=None  # mask outside the mask files: no verified style
    change(app)
    result=bind_task_events(app,image,plan)
    assert any(b['code']=='task_management_style_unresolved' for b in result['blockers'])
    assert 'prepared_load_event' not in result['operations'][0]


def test_mask_file_style_two_keeps_the_own_identity_despite_legacy_patch():
    from xml.etree import ElementTree as E
    app,image,plan=_task_app()  # MV-0705 mask file: ManagementStyle Constant 2
    expected='03024baf00000820cd11'
    assert bind_task_events(app,image,plan)['operations'][0]['prepared_load_event']['data_hex']==expected
    E.SubElement(app.program.find('Static'),'Options',LegacyPatchManufacturerIdInTaskSegment='true')
    result=bind_task_events(app,image,plan)
    assert not result['blockers'] and result['operations'][0]['prepared_load_event']['data_hex']==expected


def test_special_resource_five_is_not_turned_into_a_property_write():
    app,image,plan=prepare('<LdCtrlTaskSegment LsmIdx="5" Address="17407"/>',[])
    # MV-0705 has no group-object LSM: ETS drops the task instead of writing a property.
    assert plan['operations']==[]
    assert [r['rule'] for r in image['load_plan']['native_execution_preparation']]==['ets_optional_group_object_control_absent']
