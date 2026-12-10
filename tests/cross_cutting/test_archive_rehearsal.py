from fixture_data import current_compiler_directory
from pathlib import Path

import pytest
from knxplain.diagnostics.archive_rehearsal import rehearse_archive, ArchiveMemory

pytestmark = pytest.mark.research  # ETS research tool, run with -m research

ROOT=current_compiler_directory()


@pytest.mark.parametrize('address',['1.1.1','1.1.4','1.1.7','1.1.11','1.1.14','1.1.19'])
def test_actual_native_archive_profiles_roundtrip_captured_bytes(address):
    report=rehearse_archive((ROOT/(address+'.zip')).read_bytes())
    assert report['address']==address and report['captured_memory_rehearsal_success']
    assert report['bytes_verified']>0
    changed={s['segment'] for s in report['segments'] if s['changed']}
    policy={c['target'][1] for c in report['parameter_policy_changes'] if c['target'][0]=='segment'}
    assert changed==policy
    assert not report['written'] and not report['download_ready'] and not report['full_transaction_executed']
    assert not report['full_recipe_blockers']


# Archives re-read for plan B3 are rebuilt by the current compiler: their plan keeps no historical blockers
@pytest.mark.parametrize('address',['1.1.4','1.1.7','1.1.11','1.1.19'])
def test_regenerated_b3_archives_keep_no_historical_recipe_diagnostics(address):
    report=rehearse_archive((ROOT/(address+'.zip')).read_bytes())
    assert report['historical_recipe_diagnostics']==[]


def test_archive_114_reports_the_derived_segment_outside_the_capture():
    report=rehearse_archive((ROOT/'1.1.4.zip').read_bytes())
    assert report['derived_segments_outside_capture'][0]['address']==19373
    assert report['derived_segments_outside_capture'][0]['size']==2
    assert not any(s['address']==19373 for s in report['segments'])


def test_outside_capture_and_conflicting_aliases_are_rejected():
    with pytest.raises(ValueError,match='Widersprüchliche erfasste Bytes'):
        ArchiveMemory([{'address':1,'size':1,'data_hex':'00'},{'address':1,'size':1,'data_hex':'01'}])
    from knxplain.transport.apdu import encode_request
    model=ArchiveMemory([{'address':1,'size':1,'data_hex':'00'}])
    with pytest.raises(ValueError,match='außerhalb der erfassten Archivbytes'):
        model.exchange(encode_request({'service':'MemoryWrite','address':2,'count':1,'data':b'\x01'},limit=16))
