"""Current compiler, immutable archive evidence and source-derived controls."""
from fixture_data import current_compiler_directory
from fixture_data import ets_rules, fixture_path
import asyncio
import copy
import hashlib
import io
import json
from pathlib import Path
import zipfile
from xml.etree import ElementTree as E

import pytest

from knxplain.products.application import Application, _child
from knxplain.configuration.archive import package_image, verify_archive
from knxplain.configuration.image import build_image, digest, verify_image
from knxplain.downloads.load_rules import CONTROL_DEFAULTS, memory_write_option
from knxplain.simulation.system7 import System7Execution
from knxplain.simulation.adapter.system7 import simulate_system7_archive

ROOT=current_compiler_directory()


def test_write_options_match_all_statically_derived_ets_paths():
    cases=ets_rules('write-options')['cases']
    assert len(cases)==96
    for row in cases:
        state={**CONTROL_DEFAULTS,'EnableMemoryAutoVerify':row['auto'],'EnableOptimisticWrite':row['optimistic']}
        assert memory_write_option(state,verify=row['verify'],address_space=row['space'],
            relative=row['relative'],supports_verify_mode=row['supports'])==row['option'],row


def _legacy_style(mask):
    # ETS runtime enum0/legacy is selected by Constant1, not Constant2.
    for resource in mask.iter():
        if resource.get('Name')=='ManagementStyle':
            _child(resource,'Location').set('StartAddress','1')


def legacy_mask_file(monkeypatch):
    """The mask file is the authority for bus access, so the legacy variant is a patched mask file.
    modified_archive(legacy_context=True) applies the same change to the newer product master data,
    as after a mask file update; otherwise the newer differing master data would block programming."""
    from types import SimpleNamespace
    from knxplain.devices.masks.inventory import DEFINITIONS
    module=DEFINITIONS['MV-0705']
    mask=E.fromstring(module.DEFINITION_XML)
    _legacy_style(mask)
    attributes={k:getattr(module,k) for k in dir(module) if k.isupper()}
    monkeypatch.setitem(DEFINITIONS,'MV-0705',SimpleNamespace(**{**attributes,'DEFINITION_XML':E.tostring(mask).decode()}))


def modified_archive(*,controls=(),legacy_context=False,master_mutation=None):
    """Synthetic product variant, with every evidence hash regenerated honestly."""
    with zipfile.ZipFile(ROOT/'1.1.4.zip') as outer:
        old=json.loads(outer.read('offline-image.json'))
        source=outer.read('product.knxprod')
    result=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(source)) as original,zipfile.ZipFile(result,'w') as changed:
        for member in original.namelist():
            raw=original.read(member)
            if member=='knx_master.xml' and (master_mutation is not None or legacy_context):
                master=E.fromstring(raw)
                if legacy_context:
                    _legacy_style(next(n for n in master.iter() if n.get('Id')=='MV-0705'))
                if master_mutation is not None:master_mutation(master)
                raw=E.tostring(master)
            if member.endswith('/'+old['application']+'.xml'):
                xml=E.fromstring(raw)
                program=next(n for n in xml.iter() if n.tag.endswith('ApplicationProgram'))
                if legacy_context:
                    _child(_child(program,'Static'),'Options').set('LegacyPatchManufacturerIdInTaskSegment','true')
                procedure=next(n for n in program.iter() if n.tag.endswith('LoadProcedure'))
                for offset,(key,value) in enumerate(controls):
                    procedure.insert(offset+1,E.Element('LdCtrlSetControlVariable',Name=key,Value=value))
                raw=E.tostring(xml)
            changed.writestr(member,raw)
    product=result.getvalue()
    snapshot=copy.deepcopy(old['source_snapshot'])
    snapshot['source_sha256']=hashlib.sha256(product).hexdigest()
    with zipfile.ZipFile(io.BytesIO(product)) as archive:
        app=Application.from_archive(archive,old['application'])
    image=build_image(app,snapshot,{},address=old['address'],product_sha256=snapshot['source_sha256'])
    return package_image(image,product,json.dumps(snapshot).encode())


@pytest.mark.parametrize('name',sorted(p.name for p in ROOT.glob('*.zip')))
def test_original_archives_stay_unchanged_but_only_their_current_rebuild_verifies(name):
    baseline=json.loads(fixture_path('archives/ets-native-integration/verification.json').read_text())
    # Archives re-read with object resolution (plan B3) carry their new hash in the provenance record
    regenerated={Path(r['path']).name:r['sha256'] for r in json.loads(fixture_path('regenerated-b3.json').read_text())['files']
                 if r['path'].startswith('evidence/archives/download-compiler-v5/')}
    original=fixture_path('archives/download-compiler-v5/'+name).read_bytes()
    assert hashlib.sha256(original).hexdigest()==regenerated.get(name,baseline['native_archive_hashes_unchanged'][name])
    with pytest.raises(ValueError,match='liest nur Format'):
        verify_archive(original)
    assert verify_archive((ROOT/name).read_bytes())['address']==name[:-4]


def test_current_image_cannot_be_forged_by_rehashing_a_changed_prepared_value():
    app,old=System7Execution((ROOT/'1.1.4.zip').read_bytes()).source()
    image=build_image(app,old['source_snapshot'],{},address=old['address'],product_sha256=old['product_sha256'])
    assert image['version']==11
    assert not image['bound_load_plan']['blockers']
    image['bound_load_plan']['absolute_transfers'][0]['data_hex']='00'*27
    image['sha256']=digest({k:v for k,v in image.items() if k!='sha256'})
    with pytest.raises(ValueError):
        verify_image(app,image,address=old['address'],product_sha256=old['product_sha256'])


def test_all_four_control_variables_are_consumed_in_order():
    raw=modified_archive(controls=[('EnableSegmentWrite','false'),('EnableSegmentWrite','true'),
        ('EnableVerifyOnWriteDirect','true'),('EnableOptimisticWrite','false'),('EnableMemoryAutoVerify','false')])
    candidate=System7Execution(raw).candidate()
    state={**CONTROL_DEFAULTS,'EnableVerifyOnWriteDirect':True,'EnableOptimisticWrite':False,'EnableMemoryAutoVerify':False}
    operations=candidate['bound_load_plan']['operations']
    assert operations[0]['control_state']==CONTROL_DEFAULTS
    assert all(op['control_state']==state for op in operations[1:])
    assert all(op['operation']!='LdCtrlSetControlVariable' for op in operations)
    assert {t['write_option'] for t in candidate['bound_load_plan']['absolute_transfers']}=={1}


def test_system7_explicit_auto_verify_is_rejected_before_any_connection():
    raw=modified_archive(controls=[('EnableMemoryAutoVerify','true')])
    with pytest.raises(ValueError,match='m112_verify_mode_forbidden'):
        System7Execution(raw).candidate()


@pytest.mark.parametrize('optimistic',[False,True])
def test_gira_policy_bytes_and_optimistic_writes_really_execute(optimistic):
    raw=modified_archive(controls=[('EnableOptimisticWrite',str(optimistic).lower()),('EnableVerifyOnWriteDirect','true')])
    report=asyncio.run(simulate_system7_archive(raw,cemi=True))
    assert report['success'],report['error']
    assert report['fresh_readback_complete'] and report['bytes_verified']==3124
    segment=report['derived_parameter_segments'][0]
    assert (segment['data_hex'],segment['readback_hex'])==('0101','0001')  # AS-4BAD: the firmware resets the marker
    assert segment['device_values'] is False
    assert segment['readback_source']=='fresh_configuration_reader'
    assert segment['mapping_verified'] is False
    options=report['memory_write_options']
    assert {r['option'] for r in options}=={2 if optimistic else 1}
    assert any(r['write_skipped'] for r in options)==optimistic


def test_legacy_online_task_context_that_is_stale_is_refused_before_mutation(monkeypatch):
    legacy_mask_file(monkeypatch)
    raw=modified_archive(legacy_context=True)
    context={'online_task_identity_hex':'000a20cd11'}
    report=asyncio.run(simulate_system7_archive(raw,load_context=context,cemi=True))
    assert not report['success'] and not report['mutation_attempted']
    assert 'stale' in report['error']['message'].lower()
    assert report['channel_closed']


@pytest.mark.parametrize('context',[None,{'online_task_identity_hex':'000820cd11'}],ids=['read from the device','matching supplied context'])
def test_legacy_online_task_context_is_fresh_and_written(monkeypatch,context):
    legacy_mask_file(monkeypatch)
    raw=modified_archive(legacy_context=True)
    report=asyncio.run(simulate_system7_archive(raw,load_context=context,cemi=True))
    assert report['success'],report['error']
    assert report['online_task_context'][0]['data_hex']=='000820cd11'
    assert report['online_task_context'][0]['fresh_model_read']
    assert any(r['service']=='MemoryWrite' and r['address']==260 and r['data'].endswith('00080000ff') for r in report['trace'])
    assert report['channel_closed']
