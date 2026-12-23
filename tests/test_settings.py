import pytest

from knxplain import settings
from knxplain.settings import SettingsError, allowed_hosts, config_path, server_settings, server_url, ui_settings


@pytest.fixture
def toml(tmp_path):
    def write(text):
        path = tmp_path / 'knxplain.toml'
        path.write_text(text, encoding='utf-8')
        return path
    return write


class TestServerSettings:
    def test_defaults_without_file_or_environment(self, tmp_path):
        assert server_settings(tmp_path / 'missing.toml', {}) == {'host': '127.0.0.1', 'port': 5697}

    def test_file_values_are_trimmed_and_used(self, toml):
        path = toml('[server]\nhost = " 192.168.1.20 "\nport = 8080\n')
        assert server_settings(path, {}) == {'host': '192.168.1.20', 'port': 8080}

    def test_environment_wins_over_file(self, toml):
        path = toml('[server]\nhost = "192.168.1.20"\nport = 8080\n')
        environ = {'KNXPLAIN_HOST': ' 0.0.0.0 ', 'KNXPLAIN_PORT': ' 9000 '}
        assert server_settings(path, environ) == {'host': '0.0.0.0', 'port': 9000}

    def test_empty_environment_values_are_ignored(self, toml):
        path = toml('[server]\nport = 8080\n')
        assert server_settings(path, {'KNXPLAIN_HOST': '', 'KNXPLAIN_PORT': ''}) == {'host': '127.0.0.1', 'port': 8080}

    def test_config_file_comes_from_environment_when_no_path_is_given(self, toml):
        path = toml('[server]\nport = 8123\n')
        environ = {'KNXPLAIN_CONFIG': str(path)}
        assert config_path(environ) == path
        assert server_url(environ=environ) == 'http://127.0.0.1:8123'
        assert config_path({}).name == 'knxplain.toml'

    @pytest.mark.parametrize('port', [1, 65535, '1', '65535'])
    def test_port_bounds_are_accepted(self, tmp_path, port):
        assert server_settings(tmp_path / 'none.toml', {'KNXPLAIN_PORT': str(port)})['port'] == int(port)

    @pytest.mark.parametrize('value', ['0', '65536', '-1', 'http', '80.5', 'true'])
    def test_invalid_environment_port_names_the_variable(self, tmp_path, value):
        with pytest.raises(SettingsError, match='^KNXPLAIN_PORT must be a whole number from 1 to 65535'):
            server_settings(tmp_path / 'none.toml', {'KNXPLAIN_PORT': value})

    @pytest.mark.parametrize('value', ['true', '0', '70000', '"80a"', '1.5'])
    def test_invalid_file_port_names_file_and_key(self, toml, value):
        # TOML true is a bool, a subclass of int in Python: it must not pass as port 1.
        with pytest.raises(SettingsError, match='^knxplain.toml: port must be'):
            server_settings(toml(f'[server]\nport = {value}\n'), {})

    def test_file_port_as_digit_text_is_accepted(self, toml):
        assert server_settings(toml('[server]\nport = " 8080 "\n'), {})['port'] == 8080

    @pytest.mark.parametrize('value', ['""', '"   "', '42'])
    def test_invalid_file_host_is_refused(self, toml, value):
        with pytest.raises(SettingsError, match='^knxplain.toml: host must be a text'):
            server_settings(toml(f'[server]\nhost = {value}\n'), {})

    def test_broken_toml_names_the_file(self, toml):
        with pytest.raises(SettingsError, match='^knxplain.toml is not a valid TOML file'):
            server_settings(toml('[server\nport = 1'), {})

    def test_file_without_server_table_uses_defaults(self, toml):
        assert server_settings(toml('[ui]\nlanguage = "de"\n'), {}) == {'host': '127.0.0.1', 'port': 5697}


class TestAllowedHosts:
    def test_loopback_names_own_host_and_extra_names_without_duplicates(self):
        environ = {'KNXPLAIN_ALLOWED_HOSTS': ' knx.local , ,localhost,pi.fritz.box'}
        assert allowed_hosts('0.0.0.0', environ) == ['127.0.0.1', 'localhost', '[::1]', '0.0.0.0',
                                                      'knx.local', 'pi.fritz.box']

    @pytest.mark.parametrize('host, own', [('::1', '[::1]'), ('fe80::2', '[fe80::2]'), ('[fe80::2]', '[fe80::2]')])
    def test_ipv6_host_is_written_in_brackets_once(self, host, own):
        assert allowed_hosts(host, {})[-1] == own
        assert allowed_hosts(host, {}).count(own) == 1


class TestUiSettings:
    @pytest.mark.parametrize('text, language', [('[ui]\nlanguage = "de"\n', 'de'), ('[ui]\n', 'en'), ('', 'en')])
    def test_language_from_file_with_english_default(self, toml, text, language):
        assert ui_settings(toml(text), {}) == {'language': language}

    def test_unknown_language_is_refused(self, toml):
        with pytest.raises(SettingsError, match='^knxplain.toml: language must be one of these values: en, de'):
            ui_settings(toml('[ui]\nlanguage = "fr"\n'), {})


class TestEnvironmentSource:
    def test_functions_read_the_process_environment_when_none_is_given(self, toml, monkeypatch):
        path = toml('[server]\nport = 8123\n[ui]\nlanguage = "de"\n')
        monkeypatch.setenv('KNXPLAIN_CONFIG', str(path))
        monkeypatch.setenv('KNXPLAIN_ALLOWED_HOSTS', 'knx.local')
        assert config_path() == path
        assert ui_settings() == {'language': 'de'}
        assert allowed_hosts('127.0.0.1')[-1] == 'knx.local'

    def test_an_explicit_environment_replaces_the_process_environment(self, toml, tmp_path, monkeypatch):
        monkeypatch.setenv('KNXPLAIN_CONFIG', str(tmp_path / 'none.toml'))
        path = toml('[ui]\nlanguage = "de"\n')
        assert ui_settings(environ={'KNXPLAIN_CONFIG': str(path)}) == {'language': 'de'}

    def test_server_url_uses_the_given_file(self, toml):
        assert server_url(toml('[server]\nhost = "knx.local"\nport = 80\n'), {}) == 'http://knx.local:80'


class TestMain:
    def test_main_prints_host_and_port(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setenv('KNXPLAIN_CONFIG', str(tmp_path / 'none.toml'))
        monkeypatch.setenv('KNXPLAIN_PORT', '6000')
        monkeypatch.delenv('KNXPLAIN_HOST', raising=False)
        assert settings.main() == 0
        assert capsys.readouterr().out == '127.0.0.1 6000\n'

    def test_main_reports_error_on_stderr_with_exit_code_2(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setenv('KNXPLAIN_CONFIG', str(tmp_path / 'none.toml'))
        monkeypatch.setenv('KNXPLAIN_PORT', 'abc')
        assert settings.main() == 2
        captured = capsys.readouterr()
        assert captured.out == ''
        assert 'KNXPLAIN_PORT' in captured.err
