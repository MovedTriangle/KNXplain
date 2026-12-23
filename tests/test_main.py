"""The start of the application and the check of the host name. No test opens a port."""
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from knxplain import __main__ as start
from knxplain import i18n

VARIABLES = ('KNXPLAIN_PROJECT', 'KNXPLAIN_PROJECTS', 'KNXPLAIN_HOST', 'KNXPLAIN_PORT', 'KNXPLAIN_FRAME_LOG',
             'KNXPLAIN_ALLOWED_HOSTS')


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Run `main` without a server and return what the server would have got."""
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('KNXPLAIN_CONFIG', str(tmp_path / 'knxplain.toml'))
    monkeypatch.setitem(i18n._state, 'language', i18n.DEFAULT_LANGUAGE)
    calls, logs = [], []
    monkeypatch.setattr(start.logging, 'basicConfig', lambda **options: logs.append(options))
    monkeypatch.setattr(start.uvicorn, 'run', lambda app, **options: calls.append((app, options)))

    def run(config='', **environment):
        (tmp_path / 'knxplain.toml').write_text(config, encoding='utf-8')
        for name, value in environment.items():
            monkeypatch.setenv(f'KNXPLAIN_{name}', value)
        start.main()
        (app, options), = calls
        return app, options
    run.calls, run.logs = calls, logs
    return run


class TestMain:
    def test_without_settings_the_server_is_local_and_opens_no_project(self, started):
        app, options = started()

        assert options == {'host': '127.0.0.1', 'port': 5697} and started.logs == [{'level': logging.INFO}]
        assert (app.app.projects_dir, app.app.open_at_start) == (Path('projects'), None)
        assert i18n.language() == 'en'

    def test_the_environment_and_the_file_are_used(self, started, tmp_path):
        app, options = started('[ui]\nlanguage = "de"\n', HOST='0.0.0.0', PORT='8000', PROJECTS=str(tmp_path),
                               PROJECT=str(tmp_path / 'house/project.json'))

        assert options == {'host': '0.0.0.0', 'port': 8000}
        assert app.app.projects_dir == tmp_path
        assert app.app.open_at_start == tmp_path / 'house/project.json'
        assert '0.0.0.0' in app.allowed_hosts and i18n.language() == 'de'

    def test_wrong_settings_stop_the_start_with_a_text(self, started):
        with pytest.raises(SystemExit) as stopped:
            started('[ui]\nlanguage = "fr"\n')

        assert 'language' in stopped.value.code and started.calls == []

    @pytest.mark.parametrize('path', [None, 'frames.log'])
    def test_the_frame_log_is_on_only_when_it_is_asked_for(self, started, monkeypatch, path):
        enabled = []
        console = logging.NullHandler()
        monkeypatch.setattr(start, 'enable_frame_log', enabled.append)
        monkeypatch.setattr(logging.getLogger(), 'handlers', [console])

        started(**({'FRAME_LOG': path} if path else {}))

        assert enabled == ([path] if path else [])
        assert console.level == (logging.INFO if path else logging.NOTSET)


class TestHostCheck:
    @staticmethod
    def status(host_header, host='127.0.0.1', environ=None):
        app = FastAPI()
        app.get('/')(lambda: 'answer')
        client = TestClient(start.server_app(app, host, environ or {}))
        return client.get('/', headers={'host': host_header}).status_code

    @pytest.mark.parametrize('name', ['127.0.0.1:5697', 'localhost:5697', 'localhost', '[::1]:5697'])
    def test_the_own_names_are_answered(self, name):
        assert self.status(name) == 200

    @pytest.mark.parametrize('name', ['evil.example', 'evil.example:5697', 'localhost.evil.example',
                                      '127.0.0.1.evil.example', '192.168.1.5'])
    def test_a_foreign_name_is_refused(self, name):
        assert self.status(name) == 400

    def test_a_server_for_the_network_still_refuses_unknown_names(self):
        assert self.status('evil.example', host='0.0.0.0') == 400
        assert self.status('0.0.0.0:5697', host='0.0.0.0') == 200

    def test_a_name_from_the_settings_is_answered(self):
        environ = {'KNXPLAIN_ALLOWED_HOSTS': 'knx.local'}

        assert self.status('knx.local', environ=environ) == 200
        assert self.status('other.local', environ=environ) == 400

    def test_the_process_environment_counts_without_a_given_one(self, monkeypatch):
        monkeypatch.setenv('KNXPLAIN_ALLOWED_HOSTS', 'knx.local')

        assert 'knx.local' in start.server_app(FastAPI(), '127.0.0.1').allowed_hosts
