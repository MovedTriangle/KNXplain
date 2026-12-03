"""A matching diagnostic projection never proves device compatibility."""
from fixture_data import current_archive_path
from fixture_data import fixture_path
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from knxplain.products.comparison import compare_application_xml

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.research  # ETS research tool, run with -m research


def xml(app='OLD', namespace='urn:old', **changes):
    fields = dict(data='abcd', offset='0', inline='0011', calculation='x + 1', options='', tail='end')
    fields.update(changes)
    return f'''<KNX xmlns="{namespace}"><ApplicationProgram Id="{app}" Hash="{app}-hash">
    <Static><Code Data="{fields['data']}"/>
    <Parameters><Parameter Id="{app}_P-1" Offset="{fields['offset']}"/></Parameters>
    <ParameterCalculations><Calculation>{fields['calculation']}<Token/> {fields['tail']}</Calculation></ParameterCalculations>
    <LoadProcedures><Write InlineData="{fields['inline']}"/></LoadProcedures>
    <Options {fields['options']}/></Static><Dynamic RefId="{app}_P-1"/>
    </ApplicationProgram></KNX>'''.encode()


def test_matching_projection_keeps_source_identity_distinct_and_proves_no_compatibility():
    left, right = xml(), xml('NEW', 'urn:new')
    report = compare_application_xml(left, right)
    assert all(row['projected_equal'] for row in report['sections'])
    assert [s['application_id'] for s in report['sources']] == ['OLD', 'NEW']
    assert report['sources'][0]['xml_sha256'] != report['sources'][1]['xml_sha256']
    assert report['sources'][0]['root_tag'] != report['sources'][1]['root_tag']
    assert set(report['application_attribute_differences']) == {'Id', 'Hash'}
    assert not report['whole_application_equivalence_proven']
    assert not report['download_compatibility_proven']
    assert not report['execution_authorized'] and not report['device_access_performed']


@pytest.mark.parametrize('change,section', [
    ({'data': 'abce'}, 'Static/Code'),
    ({'offset': '1'}, 'Static/Parameters'),
    ({'inline': '0012'}, 'Static/LoadProcedures'),
    ({'calculation': 'x - 1'}, 'Static/ParameterCalculations'),
    ({'options': 'DownloadInvisibleParameters="Background"'}, 'Static/Options'),
    ({'tail': 'different'}, 'Static/ParameterCalculations'),
])
def test_actual_field_and_expression_differences_are_not_hidden(change, section):
    report = compare_application_xml(xml(), xml('NEW', 'urn:new', **change))
    rows = {row['section']: row for row in report['sections']}
    assert not rows[section]['projected_equal']
    assert rows[section]['projected_sha256'][0] != rows[section]['projected_sha256'][1]


def test_node_order_and_missing_sections_are_not_normalized_away():
    left = b'<ApplicationProgram Id="A"><Static><Code><A/><B/></Code><Options/></Static></ApplicationProgram>'
    right = b'<ApplicationProgram Id="B"><Static><Code><B/><A/></Code></Static></ApplicationProgram>'
    rows = {r['section']: r for r in compare_application_xml(left, right)['sections']}
    assert not rows['Static/Code']['projected_equal']
    assert not rows['Static/Options']['projected_equal']
    assert rows['Static/Options']['projected_sha256'][1] is None


@pytest.mark.parametrize('raw', [
    b'<KNX/>', b'<ApplicationProgram/>', b'<broken',
    b'<KNX><ApplicationProgram Id="A"/><ApplicationProgram Id="B"/></KNX>',
    b'<ApplicationProgram Id="A"><Static/><Static/></ApplicationProgram>',
    b'<ApplicationProgram Id="A"><Static><Code/><Code/></Static></ApplicationProgram>',
])
def test_missing_malformed_or_ambiguous_application_rejected(raw):
    with pytest.raises(ValueError):
        compare_application_xml(raw, xml())


def test_archived_schneider_sources_have_eleven_matching_static_sections_but_real_options_difference(tmp_path):
    archive = current_archive_path('1.1.7')
    project = fixture_path('samples/home.knxproj')
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (archive, project)]
    output = tmp_path / 'comparison.json'
    command = [sys.executable, str(ROOT / 'scripts/offline/compare_reference_applications.py'), str(archive), str(project), '--output', str(output)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text())
    rows = {r['section']: r for r in report['sections']}
    assert sum(row['projected_equal'] for row in rows.values()) == 11
    assert {k for k, v in rows.items() if not v['projected_equal']} == {'Static', 'Static/Options', 'Dynamic'}
    assert rows['Static/Options']['section_attributes'] == [{'DownloadInvisibleParameters': 'Background'}, {}]
    assert [c['ParameterSeparator'] for c in rows['Dynamic']['element_counts']] == [72, 82]
    assert [s['application_id'] for s in report['sources']] == ['M-0064_A-1841-10-2560', 'M-0064_A-1841-10-47E1']
    assert not report['download_compatibility_proven']
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in (archive, project)] == hashes
    before = output.read_bytes()
    assert subprocess.run(command, capture_output=True).returncode != 0
    assert output.read_bytes() == before
