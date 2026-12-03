"""Python serialization replaces the C# helper without claiming ETS access."""
from fixture_data import current_archive_path
import hashlib
import json
from pathlib import Path

import pytest

from knxplain.downloads.candidate import archive_input
from knxplain.diagnostics.ets_reference import compare_imported_recipe, export_recipe_xml
from cross_cutting.test_ets_reference import capture

pytestmark = pytest.mark.research  # ETS research tool, run with -m research

ARCHIVE=current_archive_path('1.1.7')


def export(raw,directory,**kwargs):
    image,_=archive_input(ARCHIVE.read_bytes())
    return export_recipe_xml(raw,directory,application_id=image['application'],
                             product_sha256=image['product_sha256'],**kwargs)


def test_python_export_preserves_bytes_and_roundtrips_without_sdk_provenance(tmp_path):
    original,_=capture(tmp_path)
    raw=(original/'load-procedures.xml').read_bytes()
    target=tmp_path/'python'
    manifest=export(raw,target)
    assert (target/'load-procedures.xml').read_bytes()==raw
    assert manifest['files']['load-procedures.xml']==hashlib.sha256(raw).hexdigest()
    assert manifest['source_api']=='provided_xml' and manifest['sdk_version']=='not_accessed'
    report=compare_imported_recipe(ARCHIVE.read_bytes(),target)
    assert report['status']=='supplied_recipe_compared' and report['changed_targets']==0
    assert report['ETS_access_performed_by_exporter'] is False
    assert not report['prepared_standard_image_proven'] and not report['pid27_wire_transformation_proven']
    assert not report['download_ready'] and not report['written']


def test_existing_capture_is_not_overwritten(tmp_path):
    target=tmp_path/'existing';target.mkdir()
    file=target/'load-procedures.xml';file.write_bytes(b'keep me')
    with pytest.raises(FileExistsError):export(b'<LoadProcedures/>',target)
    assert file.read_bytes()==b'keep me' and not (target/'manifest.json').exists()


@pytest.mark.parametrize('raw',[b'',b'<broken',b'<!DOCTYPE x><LoadProcedures/>'])
def test_invalid_xml_creates_no_capture(tmp_path,raw):
    target=tmp_path/'output'
    with pytest.raises(ValueError):export(raw,target)
    assert not target.exists()


def test_supplied_xml_cannot_relabel_itself_as_sdk_observation(tmp_path):
    original,_=capture(tmp_path)
    target=tmp_path/'python'
    manifest=export((original/'load-procedures.xml').read_bytes(),target)
    manifest['stage']='imported_product_recipe'
    (target/'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='provenance'):compare_imported_recipe(ARCHIVE.read_bytes(),target)


def test_python_cli_needs_no_csharp_build(tmp_path):
    import subprocess
    import sys
    original,_=capture(tmp_path)
    target=tmp_path/'python'
    command=[sys.executable,'scripts/offline/export_ets_recipe.py',str(ARCHIVE),str(original/'load-procedures.xml'),
             '--output-directory',str(target)]
    result=subprocess.run(command,capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)['collection_method']=='python_packaging_without_ETS_access'
    assert compare_imported_recipe(ARCHIVE.read_bytes(),target)['changed_targets']==0
    assert subprocess.run(command,capture_output=True,text=True).returncode==2
