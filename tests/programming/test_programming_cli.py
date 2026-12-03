import io
import json
import pytest
from knxplain.programming import cli as programming_cli


@pytest.fixture(autouse=True)
def default_server(monkeypatch, tmp_path):
    """The CLI tests expect the default address, whatever the machine has in knxplain.toml or its environment."""
    monkeypatch.setenv("KNXPLAIN_CONFIG", str(tmp_path / "missing.toml"))
    monkeypatch.delenv("KNXPLAIN_PORT", raising=False)
    monkeypatch.delenv("KNXPLAIN_HOST", raising=False)


def test_the_cli_takes_the_server_from_knxplain_toml(monkeypatch, tmp_path):
    config = tmp_path / "knxplain.toml"
    config.write_text("[server]\nport = 8480\n", encoding="utf-8")
    monkeypatch.setenv("KNXPLAIN_CONFIG", str(config))
    seen = []

    def capture(request, timeout=None):
        seen.append(request.full_url)
        raise programming_cli.URLError("stop")
    monkeypatch.setattr(programming_cli, "urlopen", capture)
    with pytest.raises(SystemExit):
        programming_cli.main(["status"])
    assert seen == ["http://127.0.0.1:8480/api/programming?language=en"]


def test_cli_execute_requires_explicit_confirmation_before_http(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('HTTP request before explicit confirmation')
    monkeypatch.setattr(programming_cli, 'urlopen', forbidden)
    with pytest.raises(SystemExit):
        programming_cli.main(['execute','e853ca55d7c359e0963e1b093bc4ecef','--review-token','token','--approval-digest','digest'])


def test_cli_execute_posts_once_and_does_not_retry_a_lost_reply(monkeypatch):
    calls = []
    def lost(request, **kwargs):
        calls.append(request)
        raise TimeoutError('reply lost')
    monkeypatch.setattr(programming_cli, 'urlopen', lost)
    with pytest.raises(SystemExit) as error:
        programming_cli.main(['execute','e853ca55d7c359e0963e1b093bc4ecef','--review-token','token','--approval-digest','digest',
                              '--confirm-programming-and-restart'])
    assert error.value.code == 2 and len(calls) == 1 and calls[0].get_method() == 'POST'



def test_cli_preview_defaults_to_simulation_and_uses_current_fingerprint(monkeypatch, capsys):
    calls = []
    def request(r, **kwargs):
        calls.append(r)
        return io.BytesIO(json.dumps({'fingerprint':'fresh'} if len(calls)==1 else {'review_token':'token'}).encode())
    monkeypatch.setattr(programming_cli, 'urlopen', request)
    programming_cli.main(['preview','e853ca55d7c359e0963e1b093bc4ecef','--parameters','{"LED":"192"}'])
    assert calls[0].get_method()=='GET'
    assert json.loads(calls[1].data)=={'fingerprint':'fresh','parameters':{'LED':'192'},'mode':'simulation'}
    assert json.loads(capsys.readouterr().out)['review_token']=='token'


def test_cli_status_without_job_id_lists_durable_jobs_read_only(monkeypatch):
    def request(r, **kwargs):
        assert r.full_url=='http://127.0.0.1:5697/api/programming?language=en' and r.get_method()=='GET'
        return io.BytesIO(b'{"jobs":[]}')
    monkeypatch.setattr(programming_cli, 'urlopen', request)
    programming_cli.main(['status'])


def test_cli_binds_the_selected_partial_mode(monkeypatch):
    calls = []
    def request(r, **kwargs):
        calls.append(r)
        return io.BytesIO(json.dumps({'fingerprint': 'fresh'} if len(calls) == 1 else {}).encode())
    monkeypatch.setattr(programming_cli, 'urlopen', request)
    programming_cli.main(['preview', '929a318b0985597bb2521292262c1dee', '--parameters', '{}', '--download-mode', 'grp'])
    assert json.loads(calls[1].data)['download_mode'] == 'grp'


def test_cli_binds_the_first_hardware_trial_only_when_asked(monkeypatch):
    calls = []
    def request(r, **kwargs):
        calls.append(r)
        return io.BytesIO(json.dumps({'fingerprint': 'fresh'} if len(calls) % 2 else {}).encode())
    monkeypatch.setattr(programming_cli, 'urlopen', request)
    programming_cli.main(['preview', '929a318b0985597bb2521292262c1dee', '--parameters', '{}', '--mode', 'real',
                          '--first-hardware-trial'])
    assert json.loads(calls[1].data)['first_hardware_trial'] is True
    programming_cli.main(['preview', '929a318b0985597bb2521292262c1dee', '--parameters', '{}'])
    assert 'first_hardware_trial' not in json.loads(calls[3].data)


def test_cli_binds_automatic_scope_and_explicit_download_options(monkeypatch):
    calls=[]
    def request(r,**kwargs):
        calls.append(r)
        return io.BytesIO(json.dumps({'fingerprint':'fresh'} if len(calls)==1 else {}).encode())
    monkeypatch.setattr(programming_cli,'urlopen',request)
    programming_cli.main(['preview','929a318b0985597bb2521292262c1dee','--parameters','{}','--download-mode','auto',
                          '--download-options','{"policy":"1"}'])
    assert json.loads(calls[1].data)['download_mode']=='auto'
    assert json.loads(calls[1].data)['download_options']=={'policy':'1'}


def test_cli_batch_preview_checks_each_device_with_its_own_fingerprint(monkeypatch, capsys):
    calls = []
    def request(r, **kwargs):
        calls.append(r)
        if r.get_method() == 'GET':
            return io.BytesIO(json.dumps({'fingerprint': 'fresh-' + r.full_url.split('/')[-2][:4]}).encode())
        return io.BytesIO(json.dumps({'batch_token': 'token'}).encode())
    monkeypatch.setattr(programming_cli, 'urlopen', request)
    programming_cli.main(['batch-preview', '--device', 'e853ca55d7c359e0963e1b093bc4ecef', '{"LED":"192"}',
                          '--device', '929a318b0985597bb2521292262c1dee', '{}', '--download-mode', 'grp'])
    assert [c.get_method() for c in calls] == ['GET', 'GET', 'POST']
    assert all(c.full_url.endswith('?language=en') for c in calls)
    assert calls[2].full_url.endswith('/api/programming/batch/preview?language=en')
    assert json.loads(calls[2].data) == {'mode': 'simulation', 'devices': [
        {'device_id': 'e853ca55d7c359e0963e1b093bc4ecef', 'fingerprint': 'fresh-e853', 'parameters': {'LED': '192'}, 'download_mode': 'grp'},
        {'device_id': '929a318b0985597bb2521292262c1dee', 'fingerprint': 'fresh-929a', 'parameters': {}, 'download_mode': 'grp'}]}
    assert json.loads(capsys.readouterr().out)['batch_token'] == 'token'


@pytest.mark.parametrize('devices', [
    ['--device', 'e853ca55d7c359e0963e1b093bc4ecef', '{}', '--device', 'e853ca55d7c359e0963e1b093bc4ecef', '{}'],
    ['--device', '1.1.1', '{}']], ids=['repeated device', 'address'])
def test_cli_batch_preview_refuses_a_repeated_device_and_an_address_before_any_request(monkeypatch, devices):
    def forbidden(*args, **kwargs):
        raise AssertionError('HTTP request for an invalid batch')
    monkeypatch.setattr(programming_cli, 'urlopen', forbidden)
    with pytest.raises(SystemExit):
        programming_cli.main(['batch-preview', *devices])


def test_cli_batch_execute_needs_the_explicit_confirmation_before_http(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('HTTP request before explicit confirmation')
    monkeypatch.setattr(programming_cli, 'urlopen', forbidden)
    with pytest.raises(SystemExit):
        programming_cli.main(['batch-execute', '--batch-token', 'token', '--batch-digest', 'digest'])


def test_cli_batch_execute_posts_once_and_does_not_retry_a_lost_reply(monkeypatch):
    calls = []
    def lost(request, **kwargs):
        calls.append(request)
        raise TimeoutError('reply lost')
    monkeypatch.setattr(programming_cli, 'urlopen', lost)
    with pytest.raises(SystemExit) as error:
        programming_cli.main(['batch-execute', '--batch-token', 'token', '--batch-digest', 'digest', '--confirm-programming-and-restart'])
    assert error.value.code == 2 and len(calls) == 1 and json.loads(calls[0].data) == {'batch_token': 'token', 'batch_digest': 'digest', 'confirmed': True}


def test_cli_batch_status_reads_one_batch_or_the_latest(monkeypatch, capsys):
    urls = []
    def request(r, **kwargs):
        urls.append(r.full_url)
        return io.BytesIO(json.dumps({'batch': {'batch_id': 'b' * 32}, 'status': 'completed'}).encode())
    monkeypatch.setattr(programming_cli, 'urlopen', request)
    programming_cli.main(['batch-status', 'b' * 32])
    programming_cli.main(['batch-status'])
    assert urls == ['http://127.0.0.1:5697/api/programming/batch/' + 'b' * 32 + '?language=en',
                    'http://127.0.0.1:5697/api/programming?language=en']
    assert ('b' * 32) in capsys.readouterr().out
