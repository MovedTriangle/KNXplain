"""Coupler options of the commissioning CLI: project data only, no bus, no network, no device access."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from device_fixtures import key
from commissioning.test_coupler_address_job import valid_project
from cross_cutting.test_coupler_address_plan import TUNNELS, description

from knxplain.commissioning import cli
from knxplain.projects.format import META_KEY
from knxplain.projects.storage import ProjectStore

DEVICE = key('15.15.0')
ROOT = Path(__file__).resolve().parents[2]


def project(tmp_path, *, bound=True):
    raw = valid_project()
    raw.pop(META_KEY)
    if bound:
        raw['devices'][DEVICE].update(knxnetip_description=description(), tunnel_addresses=list(TUNNELS))
    return ProjectStore.create(tmp_path / 'project.json', raw, 'Koppler').path


def run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, 'argv', ['cli', *argv])
    code = cli.main()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def base(path, *extra):
    return ['--project', str(path), '--device-id', DEVICE, '--target', '1.1.0', *extra]


@pytest.fixture(autouse=True)
def no_bus(monkeypatch):
    """Any attempt to open a real connection or a bus lock fails the test."""
    def forbidden(*args, **kwargs):
        raise AssertionError('Die CLI darf hier keinen Bus öffnen.')
    monkeypatch.setattr(cli, 'exclusive_bus', forbidden)
    monkeypatch.setattr(cli, 'execute', forbidden)


def test_preview_of_a_coupler_sends_nothing_and_shows_the_network_impact(tmp_path, monkeypatch, capsys):
    path = project(tmp_path)
    before = path.read_bytes()
    code, out, err = run(monkeypatch, capsys, *base(path, '--tunnel-strategy', 'move'))
    preview = json.loads(out)
    assert code == 0 and err == ''
    assert preview['plan']['tunnel_targets'][0] == ['15.15.241', '1.1.241']
    assert any('HA-Tunnel' in line for line in preview['network_impact'])
    assert 'router_state_unreadable' in preview['acceptance_required']
    assert preview['programming_button_required_by_workflow'] is False
    assert preview['readings'] == 'project data, no bus reading'
    assert path.read_bytes() == before and not (tmp_path / 'address-jobs').exists()


def test_preview_of_a_foreign_coupler_uses_the_serial_number_path(tmp_path, monkeypatch, capsys):
    code, out, _ = run(monkeypatch, capsys, *base(project(tmp_path, bound=False)))
    preview = json.loads(out)
    assert code == 0 and preview['service'] == 'IndividualAddressSerialWrite' and preview['plan']['gateway_self'] is False


def test_simulation_without_the_required_acceptance_is_refused(tmp_path, monkeypatch, capsys):
    path = project(tmp_path)
    code, out, err = run(monkeypatch, capsys, *base(path, '--simulate', '--output', str(tmp_path / 'job')))
    assert code == 1 and out == '' and 'router_state_unreadable' in err and not (tmp_path / 'job').exists()


def test_simulation_with_acceptance_runs_the_virtual_gateway(tmp_path, monkeypatch, capsys):
    path = project(tmp_path)
    code, out, _ = run(monkeypatch, capsys, *base(path, '--tunnel-strategy', 'move', '--simulate', '--accept',
                                                  'router_state_unreadable', '--output', str(tmp_path / 'job')))
    report = json.loads(out)
    assert code == 0 and report['status'] == 'verified' and report['simulated'] is True and report['plan_kind'] == 'coupler'
    assert (tmp_path / 'job').is_dir()


def test_real_execution_of_a_coupler_is_refused_before_any_bus_access(tmp_path, monkeypatch, capsys):
    path = project(tmp_path)
    code, out, err = run(monkeypatch, capsys, *base(path, '--execute', '--approve-plan', 'x' * 64))
    assert code == 1 and out == '' and 'web service' in err


def test_unknown_acceptance_name_is_refused_by_the_parser(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as stop:
        run(monkeypatch, capsys, *base(project(tmp_path), '--simulate', '--accept', 'alles'))
    assert stop.value.code == 2


@pytest.mark.parametrize('job', [
    pytest.param('0' * 32, id='unknown-job'),
    pytest.param('abc', id='malformed-id'),
    pytest.param('../x', id='path-traversal'),
])
def test_rollback_of_a_job_outside_the_project_is_refused(tmp_path, monkeypatch, capsys, job):
    path = project(tmp_path)
    code, out, err = run(monkeypatch, capsys, '--project', str(path), '--device-id', DEVICE, '--rollback-of', job)
    assert code == 1 and out == '' and 'roll back' in err


def test_rollback_preview_comes_from_the_job_report_and_is_never_run(tmp_path, monkeypatch, capsys):
    from cross_cutting.test_coupler_gateway_self import regression_report
    path = project(tmp_path)
    folder = tmp_path / 'address-jobs' / ('a' * 32)
    folder.mkdir(parents=True)
    (folder / 'report.json').write_text(json.dumps(regression_report()))
    args = ['--project', str(path), '--device-id', DEVICE, '--rollback-of', 'a' * 32]
    code, out, _ = run(monkeypatch, capsys, *args)
    offer = json.loads(out)
    assert code == 0 and offer['plan']['target_address'] == '15.15.0' and 'tunnel_slots_unknown' in offer['acceptance_required']
    code, out, err = run(monkeypatch, capsys, *args, '--simulate', '--output', str(tmp_path / 'job'))
    assert code == 1 and out == '' and 'web service' in err


def test_application_device_still_needs_gateway_and_local_address(tmp_path, monkeypatch, capsys):
    path = project(tmp_path)
    with pytest.raises(SystemExit) as stop:
        run(monkeypatch, capsys, '--project', str(path), '--device-id', '2917dbd20f7b5633ba519ca8077600e1', '--target', '1.1.50')
    assert stop.value.code == 2


@pytest.mark.integration
def test_help_lists_the_coupler_options_without_touching_a_bus():
    result = subprocess.run([sys.executable, '-m', 'knxplain.commissioning.cli', '--help'], capture_output=True, text=True,
                            env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': ''}, cwd=ROOT, timeout=60)
    assert result.returncode == 0
    for option in ('--accept', '--tunnel-strategy', '--rollback-of'):
        assert option in result.stdout
