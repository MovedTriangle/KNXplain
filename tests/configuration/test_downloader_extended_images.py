import base64
import copy
import hashlib
import io
import json
import zipfile
from xml.etree import ElementTree as E
import pytest

from knxplain.configuration.calculations import calculate_parameters
from knxplain.configuration.project_image import build_project_image
from knxplain.configuration.fixups import apply_fixups
from knxplain.configuration.image import build_image
from knxplain.configuration.object_activation import object_activation
from knxplain.downloads.contracts import execution_preview
from knxplain.products.application import Application
from cross_cutting.test_parameter_memory import fixture, ENABLE, LIMIT, READ
from configuration.test_decoding_formats import replace_type, replace_data


def calculation(app, identifier, source, target, text):
    static=app.program.find('Static'); container=static.find('ParameterCalculations')
    if container is None:container=E.SubElement(static,'ParameterCalculations')
    calc=E.SubElement(container,'ParameterCalculation',Id=identifier,Language='JavaScript')
    E.SubElement(E.SubElement(calc,'LParameters'),'ParameterRefRef',RefId=source,AliasName='a')
    E.SubElement(E.SubElement(calc,'RParameters'),'ParameterRefRef',RefId=target,AliasName='b')
    E.SubElement(calc,'LRTransformation').text=text


def test_cyclic_parameter_calculations_block(tmp_path):
    _,app,_=fixture(tmp_path)
    calculation(app,'A',ENABLE,LIMIT,'a+1'); calculation(app,'B',LIMIT,ENABLE,'a+1')
    with pytest.raises(ValueError,match='cycle'):calculate_parameters(app,{}, {ENABLE:'1'})


def test_calculation_with_a_missing_explicit_project_input_blocks(tmp_path):
    _,app,_=fixture(tmp_path)
    calculation(app,'A',ENABLE,LIMIT,'a+1')
    with pytest.raises(ValueError,match='Missing explicit'):calculate_parameters(app,{}, {ENABLE:'missing'})


def project_application():
    return Application(E.fromstring('''<ApplicationProgram Id="M-0001_A-0001-10-AAAA" MaskVersion="MV-0705" LoadProcedureStyle="ProductProcedure">
      <Static><Code><AbsoluteSegment Id="S" Address="4096" Size="1"><Data>AA==</Data></AbsoluteSegment></Code>
      <ParameterTypes><ParameterType Id="BYTE"><TypeNumber Type="unsignedInt" SizeInBit="8"/></ParameterType></ParameterTypes>
      <Parameters><Parameter Id="P" ParameterType="BYTE" Value="0"><Memory CodeSegment="S" Offset="0"/></Parameter></Parameters>
      <ParameterRefs><ParameterRef Id="R" RefId="P"/></ParameterRefs>
      <LoadProcedures><LoadProcedure><LdCtrlConnect/><LdCtrlWriteMem Address="4096" Size="1"/><LdCtrlRestart/></LoadProcedure></LoadProcedures></Static>
      <Dynamic><ParameterRefRef RefId="R"/></Dynamic></ApplicationProgram>'''))


def test_product_project_build_never_invents_original_values_or_a_capture():
    app=project_application()
    missing=build_project_image(app,{},product_sha256='a'*64)
    assert {'code':'project_parameter_value_required','id':'R'} in missing['blockers']
    image=build_project_image(app,{'R':'42'},product_sha256='a'*64)
    assert image['segments'][0]['data_hex']=='2a' and not image['blockers']
    assert image['source_snapshot'] is None and not image['original_project_values_inferred']
    session={'identity_hex':'07050001000110','connection_epoch':'model-1','route_evidence_digest':'local-model', 'load_states':{3:0}}
    preview=execution_preview(image,operating_case='first_programming',session=session)
    assert preview['required_initial_state']=='Unloaded'
    assert preview['scope']['absolute_bytes']==1
    assert preview['blockers']==['qualified_execution_profile_required']
    assert not preview['hardware_qualified'] and not preview['write_authorized']


def test_unbound_property_payload_is_an_explicit_preview_blocker():
    image={'source_snapshot':None,'load_plan':{'operations':[{'operation':'LdCtrlWriteProp','attributes':{}}]}}
    preview=execution_preview(image)
    assert 'property_payload_unresolved' in preview['blockers']
    assert preview['scope']['property_payload_bytes'] is None
    image['load_plan']['operations'][0].update(prepared_data_hex='01020304',write_mask_hex='ff000000',property_request={'count':2})
    assert execution_preview(image)['scope']['property_payload_bytes']==2


@pytest.mark.integration
def test_product_project_archive_and_cli_reproduce_explicit_context(tmp_path,capsys):
    from knxplain.configuration.archive import package_project_image,verify_project_archive,verify_archive
    from knxplain.configuration.cli.build_image import main
    import sys
    app=project_application();root=E.Element('KNX');container=E.SubElement(E.SubElement(root,'ManufacturerData'),'Manufacturer',RefId='M-0001')
    E.SubElement(container,'ApplicationPrograms').append(app.program)
    product=io.BytesIO()
    with zipfile.ZipFile(product,'w') as archive:archive.writestr('M-0001/'+app.id+'.xml',E.tostring(root))
    raw=product.getvalue();checksum=hashlib.sha256(raw).hexdigest()
    image=build_project_image(app,{'R':'42'},product_sha256=checksum)
    bundled=package_project_image(image,raw)
    assert verify_project_archive(bundled)['checks']['device_reading_synthesized'] is False
    with pytest.raises(ValueError):verify_archive(bundled)
    product_path=tmp_path/'product.knxprod';product_path.write_bytes(raw)
    values=tmp_path/'values.json';values.write_text('{"R":"42"}')
    output=tmp_path/'candidate.json';bundle=tmp_path/'candidate.zip'
    from unittest.mock import patch
    args=['build_image',str(values),'--product',str(product_path),'--generation-mode','product-project',
          '--application',app.id,'--output',str(output),'--bundle',str(bundle)]
    with patch.object(sys,'argv',args):main()
    assert json.loads(output.read_text())==image
    assert verify_project_archive(bundle.read_bytes())['generation_mode']=='product_project'
    with patch.object(sys,'argv',['build_image',str(bundle),'--generation-mode','product-project','--verify']):main()


def test_fixup_word_vector_bounds_and_masks():
    app=project_application();app.mask_definition=E.fromstring('<MaskVersion><MaskEntries><MaskEntry Name="FN" Address="4660"/></MaskEntries></MaskVersion>')
    fixup=E.SubElement(E.SubElement(app.program.find('Static'),'Fixups'),'Fixup',CodeSegment='S',FunctionRef='FN')
    E.SubElement(fixup,'Offset').text='1'
    source=[{'id':'S','size':4,'data_hex':'aa0000bb','write_mask_hex':'ff0000ff'}]
    result,proof=apply_fixups(app,source)
    assert result[0]['data_hex']=='aa1234bb' and result[0]['write_mask_hex']=='ffffffff'
    assert source[0]['data_hex']=='aa0000bb' and proof[0]['source']=='product_fixup_and_mask_entry'
    fixup.find('Offset').text='3'
    with pytest.raises(ValueError):apply_fixups(app,source)


@pytest.mark.parametrize('tag,attrs,raw,value,expected',[
    ('TypeTime',{'Unit':'Seconds','SizeInBit':'16','minInclusive':'0','maxInclusive':'300'},'003c000000','120','0078000000'),
    ('TypeFloat',{'Encoding':'DPT 9','minInclusive':'-100','maxInclusive':'100'},'07d0000000','10','03e8000000'),
    ('TypeText',{'SizeInBit':'8'},'4100000000','B','4200000000')])
def test_extended_parameter_encoding_preserves_other_bytes(tmp_path,tag,attrs,raw,value,expected):
    _,app,snapshot=fixture(tmp_path);replace_type(app,tag,**attrs);replace_data(snapshot,bytes.fromhex(raw))
    result=build_image(app,snapshot,{ENABLE:value},address=snapshot['address'],product_sha256=snapshot['source_sha256'])
    assert result['segments'][0]['data_hex']==expected
