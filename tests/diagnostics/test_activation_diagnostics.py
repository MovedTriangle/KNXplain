from fixture_data import current_fixture_archive, fixture_path
import collections
import copy
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as E

import pytest

from knxplain.diagnostics.activation import inspect_activation
from knxplain.products.application import Application

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.research  # ETS research tool, run with -m research


def case(dynamic):
    app = Application(E.fromstring('<KNX><ApplicationProgram Id="A"><Static/><Dynamic>' + dynamic + '</Dynamic></ApplicationProgram></KNX>'))
    app.defaults.update(K='0', U='0', V='1')
    report = {'application': 'A', 'values': {'K': '0'}, 'visibility_reliable': False,
        'unverified_selectors': ['U', 'V'], 'parameters': [
            {'id': 'K', 'status': 'decoded', 'value': '0', 'memory_backed': True},
            {'id': 'U', 'status': 'unknown', 'value': None, 'memory_backed': False},
            {'id': 'V', 'status': 'unknown', 'value': None, 'memory_backed': False}]}
    return app, report


def test_known_condition_excludes_one_branch_without_guessing_selected_unknown():
    app, decoded = case('<choose ParamRefId="K"><when test="0"><choose ParamRefId="U"/></when><when test="1"><choose ParamRefId="V"/></when></choose>')
    before = copy.deepcopy(decoded)
    r = inspect_activation(app, decoded)
    assert r['occurrence_status_counts'] == {'evaluated': 1, 'unresolved': 1, 'excluded_by_known_condition': 1}
    assert [x['id'] for x in r['encountered_unknown_selectors']] == ['U']
    assert r['encountered_unknown_selectors'][0]['default_used'] is False
    assert r['encountered_unknown_selectors'][0]['manufacturer_default'] == '0'
    assert decoded == before and not r['decoder_gate_changed']


def test_unknown_parent_never_selects_default_and_descendant_is_not_claimed_inactive():
    app, decoded = case('<choose ParamRefId="U"><when default="true"><choose ParamRefId="K"/></when></choose>')
    r = inspect_activation(app, decoded)
    assert r['occurrence_status_counts'] == {'unresolved': 1, 'blocked_by_unknown_parent': 1}
    assert not r['diagnostic_dependencies_resolved'] and not r['download_ready']


def test_known_selector_can_take_default_but_unknown_selector_cannot():
    app, decoded = case('<choose ParamRefId="K"><when test="1"/><when default="true"><choose ParamRefId="U"/></when></choose>')
    r = inspect_activation(app, decoded)
    assert r['occurrence_status_counts'] == {'evaluated': 1, 'unresolved': 1}
    assert r['occurrences'][1]['guards'] == [{'selector': 'K', 'value': '0'}]


def test_only_explicit_storage_free_typenone_constants_may_use_program_values():
    app, decoded = case('<choose ParamRefId="U"><when test="0"/></choose>')
    decoded['parameters'][1]['fixed_selector'] = True
    r = inspect_activation(app, decoded)
    assert r['occurrences'][0]['value_source'] == 'storage_free_TypeNone_constant'
    assert r['diagnostic_dependencies_resolved']
    assert not r['decoder_visibility_reliable'] and not r['download_ready']


@pytest.mark.parametrize('mutation', ['unknown_row', 'different_value'])
def test_values_without_consistent_decoded_rows_are_not_accepted(mutation):
    app, decoded = case('<choose ParamRefId="K"/>')
    if mutation == 'unknown_row': decoded['parameters'][0]['status'] = 'unknown'
    else: decoded['parameters'][0]['value'] = '1'
    assert inspect_activation(app, decoded)['occurrence_status_counts'] == {'unresolved': 1}


@pytest.mark.parametrize('dynamic,status', [
    ('<Module Id="M"><choose ParamRefId="K"/></Module>', 'blocked_by_unsupported_module'),
    ('<Assign TargetParamRefRef="K" Value="1"/><choose ParamRefId="K"/>', 'blocked_by_unsupported_assign'),
    ('<Channel><Assign TargetParamRefRef="K" Value="1"/></Channel><choose ParamRefId="K"/>', 'blocked_by_unsupported_assign'),
])
def test_unsupported_semantics_never_become_resolved_dependencies(dynamic, status):
    app, decoded = case(dynamic)
    r = inspect_activation(app, decoded)
    assert r['unsupported'] and not r['diagnostic_dependencies_resolved']
    assert r['occurrence_status_counts'] == {status: 1}


def test_unbounded_occurrence_count_rejected():
    app, decoded = case('<choose ParamRefId="K"/>' * 4097)
    with pytest.raises(ValueError, match='Grenze für Vorkommen'): inspect_activation(app, decoded)


def test_wrong_application_rejected():
    app, decoded = case('<choose ParamRefId="K"/>')
    decoded['application'] = 'other'
    with pytest.raises(ValueError, match='stimmt nicht überein'): inspect_activation(app, decoded)


def test_schneider_reference_counts_are_occurrences_not_independent_selector_values(tmp_path):
    output = tmp_path / 'activation.json'
    command = [sys.executable, str(ROOT / 'scripts/offline/inspect_activation_dependencies.py'),
        str(current_fixture_archive(fixture_path('archives/project-policy-correction/final-1.1.7.zip'))), '--output', str(output)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    r = json.loads(output.read_text())
    statuses = [x['status'] for x in r['occurrences']]
    assert r['occurrence_status_counts'] == dict(collections.Counter(statuses))
    assert set(statuses) <= {'evaluated', 'excluded_by_known_condition', 'unresolved', 'blocked_by_unknown_parent'}
    # Counts are occurrences: one selector appears at several places
    assert len(r['occurrences']) > len({x['selector'] for x in r['occurrences']})
    assert 0 < len(r['encountered_unknown_selectors']) <= r['global_unverified_selector_count']
    assert all(x['memory_backed'] is False and x['default_used'] is False for x in r['encountered_unknown_selectors'])
    assert not r['decoder_gate_changed'] and not r['decoder_visibility_reliable']
    before = output.read_bytes()
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert output.read_bytes() == before
