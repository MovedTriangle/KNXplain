from fixture_data import ets_rules, fixture_path
import io
import json
from pathlib import Path
import zipfile
from xml.etree import ElementTree as E

import pytest
from knxplain.products.application import Application
from knxplain.downloads.plan import compile_load_plan
from knxplain.downloads.selection import transform_auto


ABS_MODES={1:'par',2:'grp',3:'par,grp'}
WRITE_MEM={'operation':'LdCtrlWriteMem','attributes':{'AddressSpace':'Standard','Address':'123','Size':'8','Verify':'true'}}


def abs_case(key,expected):
    """One saved CIL row: the key reads object type / partial flags / memory type / segment write enabled / has AP2.
    A dict row is the replacement by a memory write, any other row says whether the segment is kept as it is."""
    typ,flags,mem,enabled,ap2=map(int,key.split('/'))
    attrs={'ObjType':str(typ),'MemType':str(mem),'Address':'123','Size':'8'}
    context={'expected_ap2':{'manufacturer':1,'number':1,'version':1} if ap2 else None,
             'load_control_variables':{'EnableSegmentWrite':bool(enabled)}}
    result=WRITE_MEM if isinstance(expected,dict) else expected=='self'
    return pytest.param(attrs,ABS_MODES[flags],context,result,id=key)


ABS_CASES=[abs_case(key,expected) for key,expected in ets_rules('remaining-auto')['abs_segment'].items()]


@pytest.mark.parametrize('attrs,mode,context,expected',ABS_CASES)
def test_remaining_abs_transform_matches_all_saved_cil_cases(attrs,mode,context,expected):
    app=Application(E.fromstring('<ApplicationProgram Id="T"><Static/></ApplicationProgram>'))
    actual=transform_auto(app,'LdCtrlAbsSegment',attrs,mode,context)
    assert actual==expected and type(actual) is type(expected)


@pytest.mark.parametrize('name',['EnableSegmentWrite','EnableVerifyOnWriteDirect','EnableOptimisticWrite','EnableMemoryAutoVerify'])
def test_control_variables_change_only_named_state(name):
    app=Application(E.fromstring('<ApplicationProgram Id="T"><Static/></ApplicationProgram>'))
    state={}
    assert transform_auto(app,'LdCtrlSetControlVariable',{'Name':name,'Value':'false'},'par',state)
    assert state=={'load_control_variables':{name:False}}
    with pytest.raises(ValueError): transform_auto(app,'LdCtrlSetControlVariable',{'Name':name,'Value':'maybe'},'par',state)


def test_sequential_control_and_abs_replacement_bind_real_source_bytes():
    root=E.fromstring('''<ApplicationProgram Id="M-0001_A-0001-01-0000" LoadProcedureStyle="ProductProcedure">
    <Static><LoadProcedures><LoadProcedure>
    <LdCtrlSetControlVariable Name="EnableSegmentWrite" Value="false"/>
    <LdCtrlAbsSegment ObjType="3" MemType="3" Address="100" Size="2"/>
    <LdCtrlSetControlVariable Name="EnableSegmentWrite" Value="true"/>
    <LdCtrlAbsSegment ObjType="3" MemType="3" Address="100" Size="2"/>
    </LoadProcedure></LoadProcedures></Static></ApplicationProgram>''')
    plan=compile_load_plan(Application(root),{'segments':[{'id':'S','kind':'absolute','address':100,'size':2,'data_hex':'abcd'}]},mode='par')
    transfers=[o for o in plan['operations'] if o['operation']=='LdCtrlWriteMem']
    assert len(transfers)==1 and transfers[0]['attributes']['Verify']=='true'
    assert transfers[0]['image_bindings'][0]['data_hex']=='abcd'
    assert transfers[0]['transformed_from']['operation']=='LdCtrlAbsSegment'


def product(refs,pei_type='PeiProgram',pei_version='2'):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as z:
        z.writestr('M-0001/M-0001_A-0001-01-0000.xml','<ApplicationProgram Id="M-0001_A-0001-01-0000" ProgramType="ApplicationProgram" ApplicationNumber="1" ApplicationVersion="1"><Static/></ApplicationProgram>')
        z.writestr('M-0001/M-0001_A-0002-02-0000.xml',f'<ApplicationProgram Id="M-0001_A-0002-02-0000" ProgramType="{pei_type}" ApplicationNumber="2" ApplicationVersion="{pei_version}"><Static/></ApplicationProgram>')
        xml='<KNX><Hardware2Program>'+''.join(f'<ApplicationProgramRef RefId="{r}"/>' for r in refs)+'</Hardware2Program></KNX>'
        z.writestr('M-0001/Hardware.xml',xml)
    return buf.getvalue()


@pytest.mark.parametrize('reverse',[False,True])
def test_native_ap2_is_selected_by_type_not_reference_order(reverse):
    refs=['M-0001_A-0001-01-0000','M-0001_A-0002-02-0000']
    with zipfile.ZipFile(io.BytesIO(product(refs[::-1] if reverse else refs))) as z:
        app=Application.from_archive(z,refs[0])
    assert app.download_program_context['expected_ap2']=={'manufacturer':1,'number':2,'version':2}


@pytest.mark.parametrize('typ,version',[('ApplicationProgram','2'),('PeiProgram','999'),('unknown','2')])
def test_invalid_secondary_program_does_not_infer_ap2(typ,version):
    refs=['M-0001_A-0001-01-0000','M-0001_A-0002-02-0000']
    with zipfile.ZipFile(io.BytesIO(product(refs,typ,version))) as z:app=Application.from_archive(z,refs[0])
    assert 'expected_ap2' not in app.download_program_context
