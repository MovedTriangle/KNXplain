"""Historical data remains stable while working project and run output change."""
import hashlib
import json

from fixture_data import ROOT, fixture_path


def test_historical_fixture_bytes_match_the_recorded_inventory():
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    for entry in manifest['files']:
        raw = fixture_path(entry['source']).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == entry['sha256'], entry['source']


PROPERTY_GROUPS = ('properties', 'load_properties', 'resource_properties', 'reference_properties', 'write_properties')


def fixture_snapshots():
    """Every reading embedded in a fixture: house readings, offline images and archives."""
    import io
    import zipfile
    fixtures = ROOT.parent
    for path in sorted(fixtures.rglob('*.json')):
        document = json.loads(path.read_text())
        if isinstance(document, dict):
            for snapshot in (document.get('snapshot'), document.get('source_snapshot')):
                if isinstance(snapshot, dict):
                    yield path.relative_to(fixtures), snapshot
    for path in sorted(fixtures.rglob('*.zip')):
        with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as archive:
            if 'offline-image.json' in archive.namelist():
                yield path.relative_to(fixtures), json.loads(archive.read('offline-image.json'))['source_snapshot']


def test_regenerated_fixtures_name_their_origin():
    provenance = json.loads((ROOT / 'regenerated-b3.json').read_text())
    assert provenance['files']
    for row in provenance['files']:
        raw = (ROOT.parent / row['path']).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row['sha256'], row['path']
        real = row['source'].startswith('real capture')  # A4 Step 2: 1.1.7, A5 Step 3: 1.1.11 replaced by real readings
        assert row['hardware_verified'] is real and row['values_verified'] is real
        assert real or row['source'] == 'simulator re-read of historical capture'
    assert [row['path'] for row in provenance['files'] if row['hardware_verified']] == [
        'evidence/projects/haus/device-readings/1.1.7.json', 'evidence/projects/haus/device-readings/1.1.11.json']


def test_every_fixture_reading_with_property_reads_carries_its_object_resolution():
    evidence = {'io_list': 'io_list', 'object_type': 'object_types', 'fixed': None}
    for name, snapshot in fixture_snapshots():
        if any(snapshot.get(group) for group in PROPERTY_GROUPS):
            assert snapshot.get('object_resolution') in evidence, name
            assert evidence[snapshot['object_resolution']] in (None, *snapshot), name


def test_fixture_resolution_does_not_depend_on_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert fixture_path('archives/download-compiler-v5/1.1.7.zip').is_file()
    import pytest
    with pytest.raises(ValueError):
        fixture_path('../../../../projects/haus/project.json')
