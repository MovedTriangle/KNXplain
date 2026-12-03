import hashlib
import json
from pathlib import Path

import pytest

from knxplain.diagnostics.specifications import audit

ROOT = Path(__file__).resolve().parent.parent.parent


def _defined(node_id):
    path, name = node_id.split('::')
    return f'def {name}(' in (ROOT / path).read_text()


def test_the_real_catalog_matches_its_sources_and_names_existing_tests():
    """The requirement tests run in the normal suite; the junit handling is covered by the isolated cases below."""
    r = audit(ROOT)
    assert r['metadata_valid'] and r['problems'] == []
    assert sum(r['status_counts'].values()) == r['registered_rules'] == len(r['requirements'])
    assert {q['test'] for q in r['requirements'] if q.get('test') and not _defined(q['test'])} == set()
    assert not r['all_applicable_rules_verified'] and not r['whole_corpus_review_complete']


def fixture_catalog(root):
    (root / 'docs/specs/knx-specifications/data').mkdir(parents=True)
    (root / 'tests/specification').mkdir(parents=True)
    (root / 'sample.txt').write_text('A normative anchor\n')
    (root / 'implementation.py').write_text('value = 1\n')
    (root / 'tests/specification/test_requirements.py').write_text('def test_rule():\n    assert True\n')
    checksum = hashlib.sha256((root / 'sample.txt').read_bytes()).hexdigest()
    catalog = {'scope': 'isolated auditor fixture', 'whole_corpus_review_complete': False,
               'sources': {'S': {'path': 'sample.txt', 'sha256': checksum}}, 'inventory': [],
               'sample_archive': {'path': 'sample.txt', 'sha256': checksum},
               'requirements': [{'id': 'R1', 'status': 'verified_local', 'source': {'source': 'S', 'anchor': 'normative', 'line': 1},
                                 'implementation': 'implementation.py', 'test': 'tests/specification/test_requirements.py::test_rule',
                                 'evidence_kind': 'isolated_behavior_test'}]}
    (root / 'docs/specs/knx-specifications/data/knx-download-requirements.json').write_text(json.dumps(catalog))


def test_auditor_rejects_changed_sources_without_updating_expected_hashes(tmp_path):
    fixture_catalog(tmp_path)
    r = audit(tmp_path)
    assert r['metadata_valid'] and not r['tests_passed']
    (tmp_path / 'sample.txt').write_text('changed source\n')
    r = audit(tmp_path)
    assert not r['metadata_valid'] and any('checksum mismatch' in p for p in r['problems'])


@pytest.mark.parametrize('child', ['<skipped/>', '<failure/>', '<error/>'], ids=['skipped', 'failure', 'error'])
def test_skipped_or_failed_tests_do_not_count_as_verified_evidence(tmp_path, child):
    fixture_catalog(tmp_path)
    junit = tmp_path / 'tests.xml'
    junit.write_text('<testsuite><testcase classname="tests.specification.test_requirements" name="test_rule">'+child+'</testcase></testsuite>')
    r = audit(tmp_path, junit=junit)
    assert not r['tests_passed'] and not r['all_registered_rules_locally_verified']
