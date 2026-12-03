"""Imported-product recipe artifacts are never prepared-image authorization."""
from fixture_data import current_archive_path
from fixture_data import fixture_path
import copy
import hashlib
import io
import json
from xml.etree import ElementTree as E
from zipfile import ZipFile

import pytest

from knxplain.downloads.candidate import archive_input
from knxplain.diagnostics.ets_reference import SOURCE_API, compare_imported_recipe

pytestmark = pytest.mark.research  # ETS research tool, run with -m research

ARCHIVE=current_archive_path('1.1.7')


def capture(tmp_path, change=False):
    image,_=archive_input(ARCHIVE.read_bytes())
    root=E.Element('LoadProcedures')
    full=E.SubElement(root,'LoadProcedure',LoadType='Full')
    for op in image['bound_load_plan']['operations']:
        if op['operation']=='LdCtrlWriteProp' and op['property_request']['property_id']==27:
            E.SubElement(full,'LdCtrlWriteProp',**op['attributes'])
    if change:
        for node in full:node.set('InlineData',node.get('InlineData')[:-4])
    raw=E.tostring(root,encoding='utf-8',xml_declaration=True)
    directory=tmp_path/'capture';directory.mkdir()
    (directory/'load-procedures.xml').write_bytes(raw)
    manifest={'format':'knxplain-ets-imported-recipe','version':1,'stage':'imported_product_recipe',
        'source_api':SOURCE_API,'identity_binding':'caller_declared','prepared_image':False,'bus_access_performed':False,
        'ets_version':'6.4 synthetic fixture','sdk_version':'6.4.0 synthetic fixture','application_id':image['application'],
        'product_sha256':image['product_sha256'],'files':{'load-procedures.xml':hashlib.sha256(raw).hexdigest()}}
    (directory/'manifest.json').write_text(json.dumps(manifest))
    return directory,manifest


def test_consistent_imported_recipe_is_compared_without_authorization(tmp_path):
    directory,_=capture(tmp_path)
    before={p.name:p.read_bytes() for p in directory.iterdir()}
    report=compare_imported_recipe(ARCHIVE.read_bytes(),directory)
    assert report['status']=='imported_recipe_observed' and report['changed_targets']==0
    assert len(report['comparison'])==8 and all(row['captured_bytes']==10 for row in report['comparison'])
    assert report['identity_binding']=='caller_declared_not_ETS_attested'
    assert not report['prepared_standard_image_proven'] and not report['pid27_wire_transformation_proven']
    assert report['selected_execution_crc'] is None
    assert not report['download_ready'] and not report['restore_ready'] and not report['written'] and not report['spec_conformant']
    assert before=={p.name:p.read_bytes() for p in directory.iterdir()}


def test_changed_recipe_is_observed_but_not_promoted_to_proven_wire_conversion(tmp_path):
    directory,_=capture(tmp_path,change=True)
    report=compare_imported_recipe(ARCHIVE.read_bytes(),directory)
    assert report['changed_targets']==8
    assert all(row['captured_bytes']==8 and row['source_bytes']==10 for row in report['comparison'])
    assert not report['pid27_wire_transformation_proven'] and not report['prepared_standard_image_proven']
    assert not report['download_ready']


@pytest.mark.parametrize('field,value', [('format','other'),('version',True),('stage','prepared_standard_image'),
    ('source_api','Root.StartDownload'),('identity_binding','ETS_attested'),('prepared_image',True),
    ('bus_access_performed',True),('ets_version',''),('sdk_version',None),
    ('application_id','M-0064_A-1841-10-2560'),('product_sha256','0'*64),
    ('files',{'../outside.xml':'0'*64}),('files',[]),('files',{'load-procedures.xml':'0'*64})])
def test_wrong_stage_identity_provenance_or_hash_is_not_accepted(tmp_path,field,value):
    directory,manifest=capture(tmp_path)
    manifest[field]=value
    (directory/'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError):compare_imported_recipe(ARCHIVE.read_bytes(),directory)


def change_first_target(change):
    def rewrite(raw):
        root=E.fromstring(raw)
        change(root[0])
        return E.tostring(root)
    return rewrite


def drop_the_first_target(full):full.remove(full[0])
def repeat_the_first_target(full):full.append(copy.deepcopy(full[0]))
def point_the_first_target_elsewhere(full):full[0].set('ObjIdx','99')
def move_the_first_data_out_of_line(full):full[0].attrib.pop('InlineData')
def empty_the_first_data(full):full[0].set('InlineData','')


@pytest.mark.parametrize('rewrite,message',[
    pytest.param(lambda raw:b'<not-closed','Ungültiges erfasstes XML',id='bad_xml'),
    pytest.param(lambda raw:b'<!DOCTYPE x><LoadProcedures/>','DTD is outside',id='dtd'),
    pytest.param(change_first_target(repeat_the_first_target),'Ambiguous duplicate PID27 target',id='duplicate_target'),
    pytest.param(change_first_target(drop_the_first_target),'target set differs',id='missing_target'),
    pytest.param(change_first_target(point_the_first_target_elsewhere),'target set differs',id='unknown_target'),
    pytest.param(change_first_target(move_the_first_data_out_of_line),'not inline',id='external_data'),
    pytest.param(change_first_target(empty_the_first_data),'Empty captured property data',id='empty_inline')])
def test_incomplete_or_ambiguous_recipe_xml_is_rejected(tmp_path,rewrite,message):
    directory,manifest=capture(tmp_path)
    path=directory/'load-procedures.xml'
    raw=rewrite(path.read_bytes())
    path.write_bytes(raw)
    manifest['files']['load-procedures.xml']=hashlib.sha256(raw).hexdigest()
    (directory/'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match=message):compare_imported_recipe(ARCHIVE.read_bytes(),directory)


def remove_the_manifest(directory,manifest):(directory/'manifest.json').unlink()
def remove_the_xml(directory,manifest):(directory/'load-procedures.xml').unlink()
def make_the_manifest_a_list(directory,manifest):(directory/'manifest.json').write_text('[]')
def repeat_a_manifest_field(directory,manifest):
    text=json.dumps(manifest)
    (directory/'manifest.json').write_text('{"stage":"prepared_standard_image",'+text[1:])


@pytest.mark.parametrize('damage,message',[
    pytest.param(remove_the_manifest,'Incomplete recipe capture',id='missing_manifest'),
    pytest.param(remove_the_xml,'Incomplete recipe capture',id='missing_xml'),
    pytest.param(make_the_manifest_a_list,'must be an object',id='list_manifest'),
    pytest.param(repeat_a_manifest_field,'Duplicate manifest field',id='duplicate_json')])
def test_incomplete_or_ambiguous_manifest_is_rejected(tmp_path,damage,message):
    directory,manifest=capture(tmp_path)
    damage(directory,manifest)
    with pytest.raises(ValueError,match=message):compare_imported_recipe(ARCHIVE.read_bytes(),directory)


def test_symlinked_capture_member_is_not_read_as_local_export(tmp_path):
    directory,_=capture(tmp_path)
    xml=directory/'load-procedures.xml'
    outside=tmp_path/'external.xml';outside.write_bytes(xml.read_bytes())
    xml.unlink();xml.symlink_to(outside)
    with pytest.raises(ValueError,match='regular local'):compare_imported_recipe(ARCHIVE.read_bytes(),directory)



def test_cli_creates_comparison_only(tmp_path):
    import subprocess
    import sys
    directory,_=capture(tmp_path)
    target=tmp_path/'result.json'
    command=[sys.executable,'scripts/offline/compare_ets_reference.py',str(ARCHIVE),str(directory),'--output',str(target)]
    result=subprocess.run(command,capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    report=json.loads(target.read_text())
    assert report['changed_targets']==0 and not report['prepared_standard_image_proven']
    assert subprocess.run(command,capture_output=True,text=True).returncode==2
