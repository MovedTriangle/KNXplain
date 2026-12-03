"""Read-only traceability checks for the bounded KNX download requirement set.

A passing blocker test is reported separately from a verified requirement.
This module never executes tests, updates expectations or contacts a device.
"""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from xml.etree import ElementTree


STATES = {'verified_local', 'blocked', 'conflict'}


def audit(root: Path, *, junit: Path | None = None) -> dict:
    catalog = json.loads((root / 'docs/specs/knx-specifications/data/knx-download-requirements.json').read_text())
    problems = []

    def file_record(record):
        path = root / record['path']
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
            problems.append('Source/fixture checksum mismatch: ' + record['path'])
        return path

    for source in catalog['sources'].values():
        file_record(source)
        if 'pdf' in source: file_record(source['pdf'])
    for item in catalog['inventory']: file_record(item)
    file_record(catalog['sample_archive'])
    results = {}
    if junit is not None:
        for case in ElementTree.parse(junit).iter('testcase'):
            key = case.get('classname', '') + '.' + re.sub(r'\[.*$', '', case.get('name', ''))
            results.setdefault(key, []).append(
                not any(case.find(n) is not None for n in ('failure', 'error', 'skipped'))
            )
    rows, ids, tests = [], set(), set()
    for rule in catalog['requirements']:
        if rule['id'] in ids or rule['test'] in tests: problems.append('Duplicate rule/test: ' + rule['id'])
        ids.add(rule['id']); tests.add(rule['test'])
        if rule['status'] not in STATES: problems.append('Unknown rule status: ' + rule['id'])
        source = root / catalog['sources'][rule['source']['source']]['path']
        content = source.read_text()
        if rule['source']['anchor'] not in content: problems.append('Missing source anchor: ' + rule['id'])
        line = rule['source']['line']
        source_lines = content.splitlines()
        if (
            type(line) is not int
            or not 1 <= line <= len(source_lines)
            or rule['source']['anchor'] not in source_lines[line - 1]
        ):
            problems.append('Source line changed: ' + rule['id'])
        for implementation in [rule['implementation']]:
            if not (root / implementation).is_file(): problems.append('Missing implementation: ' + rule['id'])
        path, name = rule['test'].split('::')
        tree = ast.parse((root / path).read_text())
        functions = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if name not in functions: problems.append('Missing test: ' + rule['id'])
        key = path[:-3].replace('/', '.') + '.' + name
        evidence = results.get(key, [])
        rows.append(
            {
                'id': rule['id'],
                'status': rule['status'],
                'test': rule['test'],
                'test_result': 'not_run'
                if junit is None
                else 'passed'
                if evidence and all(evidence)
                else 'failed_or_missing',
                'test_cases': len(evidence),
                'evidence_kind': rule['evidence_kind'],
            }
        )
    registered_functions = {r['test'].split('::')[1] for r in catalog['requirements']}
    actual_functions = {n.name for n in ast.parse((root / 'tests/specification/test_requirements.py').read_text()).body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith('test_')}
    if registered_functions != actual_functions: problems.append('Requirement/test registry is not one-to-one')
    tests_passed = junit is not None and all(r['test_result'] == 'passed' for r in rows)
    counts = dict(Counter(r['status'] for r in rows))
    all_registered_verified = not problems and tests_passed and all(r['status'] == 'verified_local' for r in rows)
    return {'format': 'knxplain-specification-audit', 'version': 1, 'scope': catalog['scope'],
            'metadata_valid': not problems, 'problems': problems, 'requirements': rows, 'status_counts': counts,
            'registered_rules': len(rows), 'source_documents': len(catalog['sources']),
            'test_cases': sum(r['test_cases'] for r in rows), 'tests_passed': tests_passed,
            'all_registered_rules_locally_verified': all_registered_verified,
            'whole_corpus_review_complete': catalog['whole_corpus_review_complete'],
            'all_applicable_rules_verified': all_registered_verified and catalog['whole_corpus_review_complete'],
            'written': False, 'download_ready': False, 'restore_ready': False}
