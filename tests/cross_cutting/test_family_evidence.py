"""Synthetic offline evidence per mask family (tests/fixtures/evidence/families) and its verification script.

No hardware evidence and no bus access; the archives come from tests/family_evidence.py.
"""
import asyncio
import hashlib
import importlib.util
import io
import json
import zipfile

import pytest

from family_evidence import CASES, MASK_FILES, build
from fixture_data import ROOT

FAMILIES = ROOT / 'families'
SCRIPT = ROOT.parents[2] / 'scripts/verification/verify_offline_programming.py'


def script():
    spec = importlib.util.spec_from_file_location('verify_offline_programming', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def manifest():
    return json.loads((FAMILIES / 'manifest.json').read_text())


def test_every_family_archive_matches_its_manifest_and_is_marked_synthetic():
    data = manifest()
    assert data['synthetic'] is True and data['hardware_verified'] is False and data['bus_accessed'] is False
    assert {row['source'] for row in data['files']} == {f'{name}.zip' for name in CASES}
    for row in data['files']:
        raw = (FAMILIES / row['source']).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row['sha256'] and len(raw) == row['bytes'], row['source']
    masks = {row['mask_file']: row['mask_sha256'] for row in data['files'] if 'mask_file' in row}
    assert set(masks) == set(MASK_FILES.values())
    for name, digest in masks.items():
        assert hashlib.sha256((FAMILIES / name).read_bytes()).hexdigest() == digest, name


@pytest.mark.parametrize('name, suffix', [('coupler-0910-mask.xml', b'\n'), ('system1-tp-0012.zip', b'\0')],
                         ids=['synthetic_mask_file', 'family_archive'])
def test_a_changed_family_file_is_refused(tmp_path, name, suffix):
    for path in FAMILIES.iterdir():
        (tmp_path / path.name).write_bytes(path.read_bytes())
    target = tmp_path / name
    target.write_bytes(target.read_bytes() + suffix)
    with pytest.raises(ValueError, match='hash mismatch'):
        asyncio.run(script().verify_families(tmp_path))


def members(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def content(raw):
    """Archive content without the run-dependent parts: zip timestamps, capture times and the digests over them."""
    parts = members(raw)
    product = members(parts['product.knxprod'])
    reading = json.loads(parts['reading.json'])
    for key in ('started', 'finished', 'source_sha256'):
        reading.pop(key)
    return product, reading, json.loads(parts['offline-image.json'])['tables']


@pytest.mark.parametrize('name', sorted(CASES))
def test_the_generator_reproduces_the_archive_content(name):
    assert content(build(name)) == content((FAMILIES / f'{name}.zip').read_bytes())


def test_the_verification_runs_every_family_case_offline():
    report = asyncio.run(script().verify_families(FAMILIES))
    by_source = {case['source']: case for case in report}
    assert set(by_source) == {f'{name}.zip' for name in CASES}
    for name, (_, model, mask, _, configuration) in CASES.items():
        case = by_source[f'{name}.zip']
        assert case['success'] and case['simulation_only'] and case['hardware_verified'] is False, case
        assert case['model'] == model and case['mask'] == mask and case['written'] is False
        assert case['fresh_tables_equal_image'] and case['before_matches_source'], case
        assert case['table_change'] == (configuration is not None)
