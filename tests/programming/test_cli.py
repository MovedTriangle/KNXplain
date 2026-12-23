"""The command line client of the programming API with a fake for the HTTP call. No server is started."""
import io
import json
from urllib.error import HTTPError, URLError

import pytest

from downloads.ids import safe_id
from knxplain import settings
from knxplain.devices.keys import require_device_id
from knxplain.programming import cli

SERVER = 'http://host.invalid:1'
DEVICE, OTHER = 'a' * 32, 'b' * 32
FINGERPRINT = 'f' * 8
EXECUTE = ['execute', DEVICE, '--review-token', 'rt', '--approval-digest', 'ad', '--confirm-programming-and-restart']
BATCH_EXECUTE = ['batch-execute', '--batch-token', 'bt', '--batch-digest', 'bd', '--confirm-programming-and-restart']


class Server:
    """Stands in for `urlopen`: records each request and answers it with `reply(request)`."""

    def __init__(self):
        self.requests, self.timeouts = [], []
        self.failure = None
        self.reply = self.default

    @staticmethod
    def default(request):
        if request.full_url.endswith('/configuration?language=en'):
            return {'fingerprint': FINGERPRINT}
        return {'ok': 'ä'}

    def __call__(self, request, timeout):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if self.failure is not None:
            raise self.failure
        return io.BytesIO(json.dumps(self.reply(request)).encode())

    def calls(self):
        """(method, path, body) of each request; the path without server and language."""
        return [(r.get_method(), r.full_url.removeprefix(SERVER).removesuffix('?language=en'),
                 None if r.data is None else json.loads(r.data)) for r in self.requests]


@pytest.fixture
def server(monkeypatch):
    fake = Server()
    monkeypatch.setattr(cli, 'urlopen', fake)
    return fake


def main(*args):
    cli.main(['--server', SERVER, *args])


def stopped(capsys, args):
    """The client ends with an error; returns what it wrote to stderr."""
    with pytest.raises(SystemExit) as caught:
        main(*args)
    assert caught.value.code == 2
    out, err = capsys.readouterr()
    assert out == ''
    return err


class TestPreview:
    def test_the_current_fingerprint_is_read_and_sent_with_the_parameters(self, server):
        main('preview', DEVICE, '--parameters', '{"p": "1"}')

        assert server.calls() == [
            ('GET', f'/api/devices/{DEVICE}/configuration', None),
            ('POST', f'/api/devices/{DEVICE}/programming/preview',
             {'fingerprint': FINGERPRINT, 'parameters': {'p': '1'}, 'mode': 'simulation'})]

    @pytest.mark.parametrize('mode', ['simulation', 'real'])
    def test_each_execution_mode_can_be_named(self, server, mode):
        main('preview', DEVICE, '--parameters', '{}', '--mode', mode)

        assert server.calls()[1][2]['mode'] == mode

    def test_every_option_reaches_the_body(self, server):
        main('preview', DEVICE, '--parameters', '{}', '--mode', 'real', '--download-mode', 'par,grp',
             '--download-options', '{"s": true}', '--first-hardware-trial')

        assert server.calls()[1][2] == {'fingerprint': FINGERPRINT, 'parameters': {}, 'mode': 'real',
                                        'download_mode': 'par,grp', 'download_options': {'s': True},
                                        'first_hardware_trial': True}

    @pytest.mark.parametrize('options', [
        ('--mode', 'other'), ('--download-mode', 'none'), ('--parameters', '{}'),
    ], ids=['mode', 'download-mode', 'no-device'])
    def test_an_invalid_command_line_sends_nothing(self, server, capsys, options):
        device = [] if options[0] == '--parameters' else [DEVICE, '--parameters', '{}']
        arguments = ['preview', *device, *options]

        stopped(capsys, arguments)

        assert server.requests == []

    def test_the_parameters_are_required(self, server, capsys):
        stopped(capsys, ['preview', DEVICE])

        assert server.requests == []

    @pytest.mark.parametrize('mode', ['full', 'par', 'grp', 'par,grp', 'auto'], ids=safe_id)
    def test_each_download_mode_is_accepted(self, server, mode):
        main('preview', DEVICE, '--parameters', '{}', '--download-mode', mode)

        assert server.calls()[1][2].get('download_mode', 'full') == mode


class TestExecute:
    def test_the_reviewed_job_is_confirmed(self, server):
        main(*EXECUTE)

        assert server.calls() == [('POST', f'/api/devices/{DEVICE}/programming/execute',
                                   {'review_token': 'rt', 'approval_digest': 'ad', 'confirmed': True})]

    @pytest.mark.parametrize('missing', ['--review-token', '--approval-digest', '--confirm-programming-and-restart'])
    def test_each_part_of_the_approval_is_required(self, server, capsys, missing):
        arguments = list(EXECUTE)
        at = arguments.index(missing)
        del arguments[at:at + (1 if missing.startswith('--confirm') else 2)]

        stopped(capsys, arguments)

        assert server.requests == []

    @pytest.mark.parametrize('command', [
        ('preview', '1.1.5', '--parameters', '{}'), (*EXECUTE[:1], '1.1.5', *EXECUTE[2:]),
    ], ids=['preview', 'execute'])
    def test_an_individual_address_is_no_device_id(self, server, capsys, command):
        with pytest.raises(ValueError) as reason:
            require_device_id('1.1.5')

        err = stopped(capsys, command)

        assert str(reason.value) in err and server.requests == []


class TestBatch:
    def test_each_device_is_listed_with_its_fingerprint_and_the_common_options(self, server):
        main('batch-preview', '--device', DEVICE, '{"p": 1}', '--device', OTHER, '{}', '--mode', 'real',
             '--download-mode', 'par')

        assert server.calls() == [
            ('GET', f'/api/devices/{DEVICE}/configuration', None),
            ('GET', f'/api/devices/{OTHER}/configuration', None),
            ('POST', '/api/programming/batch/preview', {'mode': 'real', 'devices': [
                {'device_id': DEVICE, 'fingerprint': FINGERPRINT, 'parameters': {'p': 1}, 'download_mode': 'par'},
                {'device_id': OTHER, 'fingerprint': FINGERPRINT, 'parameters': {}, 'download_mode': 'par'}]})]

    @pytest.mark.parametrize('mode,download', [
        ('simulation', 'full'), ('real', 'par'), ('real', 'grp'), ('real', 'par,grp'), ('real', 'auto'),
    ], ids=safe_id)
    def test_each_mode_of_a_batch_can_be_named(self, server, mode, download):
        main('batch-preview', '--device', DEVICE, '{}', '--mode', mode, '--download-mode', download)

        body = server.calls()[1][2]
        assert body['mode'] == mode and body['devices'][0]['download_mode'] == download

    def test_a_batch_is_a_simulation_of_the_full_download_by_default(self, server):
        main('batch-preview', '--device', DEVICE, '{}')

        body = server.calls()[1][2]
        assert body['mode'] == 'simulation' and body['devices'][0]['download_mode'] == 'full'

    @pytest.mark.parametrize('arguments', [
        ('--device', DEVICE, '{}', '--device', DEVICE, '{}'),
        ('--device', DEVICE, '{}', '--device', '1.1.5', '{}'),
        ('--device', DEVICE, '{}', '--mode', 'other'),
        ('--device', DEVICE, '{}', '--download-mode', 'none'),
        (),
    ], ids=['twice', 'address', 'mode', 'download-mode', 'no-device'])
    def test_an_invalid_batch_list_sends_nothing(self, server, capsys, arguments):
        stopped(capsys, ['batch-preview', *arguments])

        assert server.requests == []

    def test_the_checked_list_is_confirmed_once(self, server):
        main(*BATCH_EXECUTE)

        assert server.calls() == [('POST', '/api/programming/batch/execute',
                                   {'batch_token': 'bt', 'batch_digest': 'bd', 'confirmed': True})]

    @pytest.mark.parametrize('missing', ['--batch-token', '--batch-digest', '--confirm-programming-and-restart'])
    def test_each_part_of_the_batch_approval_is_required(self, server, capsys, missing):
        arguments = list(BATCH_EXECUTE)
        at = arguments.index(missing)
        del arguments[at:at + (1 if missing.startswith('--confirm') else 2)]

        stopped(capsys, arguments)

        assert server.requests == []

    def test_the_status_of_one_batch(self, server):
        main('batch-status', 'abc')

        assert server.calls() == [('GET', '/api/programming/batch/abc', None)]

    @pytest.mark.parametrize('answer,shown', [
        ('{"batch": {"id": "x"}, "jobs": []}', '{"id": "x"}'), ('{"batch": null}', '{}'), ('{}', '{}'),
    ], ids=['latest', 'none', 'missing'])
    def test_without_an_id_the_latest_batch_is_shown(self, server, capsys, answer, shown):
        server.reply = lambda request: json.loads(answer)

        main('batch-status')

        assert server.calls() == [('GET', '/api/programming', None)]
        assert json.loads(capsys.readouterr().out) == json.loads(shown)


class TestJobCommands:
    @pytest.mark.parametrize('arguments,call', [
        (('status',), ('GET', '/api/programming', None)),
        (('status', 'j1'), ('GET', '/api/programming/j1', None)),
        (('recover', 'j1'), ('POST', '/api/programming/j1/recover', 'empty')),
    ], ids=['all', 'one', 'recover'])
    def test_each_command_is_one_call(self, server, arguments, call):
        main(*arguments)

        method, path, body = call

        assert server.calls() == [(method, path, {} if body == 'empty' else body)]

    @pytest.mark.parametrize('arguments', [('recover',), ()], ids=['recover-without-job', 'no-command'])
    def test_a_missing_argument_sends_nothing(self, server, capsys, arguments):
        stopped(capsys, arguments)

        assert server.requests == []

    def test_the_answer_is_printed_as_indented_json_with_the_original_characters(self, server, capsys):
        main('status')

        assert capsys.readouterr().out == '{\n  "ok": "ä"\n}\n'


class TestServerCall:
    def test_the_request_is_json_in_english_with_a_time_limit(self, server):
        main('recover', 'j1')

        request = server.requests[0]
        assert request.full_url == f'{SERVER}/api/programming/j1/recover?language=en'
        assert request.get_header('Content-type') == 'application/json' and server.timeouts == [30]

    def test_a_trailing_slash_of_the_server_is_dropped(self, server):
        cli.main(['--server', SERVER + '/', 'status'])

        assert server.requests[0].full_url == f'{SERVER}/api/programming?language=en'

    def test_without_the_option_the_configured_server_is_used(self, server, monkeypatch):
        monkeypatch.setattr(settings, 'server_url', lambda: 'http://configured.invalid')

        cli.main(['status'])

        assert server.requests[0].full_url == 'http://configured.invalid/api/programming?language=en'

    def test_unusable_settings_end_the_client_before_a_call(self, server, monkeypatch, capsys):
        def fail():
            raise settings.SettingsError('broken file')

        monkeypatch.setattr(settings, 'server_url', fail)

        with pytest.raises(SystemExit) as caught:
            cli.main(['status'])

        assert caught.value.code == 2 and 'broken file' in capsys.readouterr().err and server.requests == []

    @pytest.mark.parametrize('body,detail', [
        (b'{"detail": "job locked"}', 'job locked'),
        (b'{}', 'HTTP Error 409'),
        (b'not json', 'HTTP Error 409'),
        (b'[1]', 'HTTP Error 409'),
    ], ids=['detail', 'no-detail', 'no-json', 'no-object'])
    def test_an_error_answer_shows_the_detail_and_is_not_repeated(self, server, capsys, body, detail):
        server.failure = HTTPError('url', 409, 'Conflict', {}, io.BytesIO(body))

        err = stopped(capsys, EXECUTE)

        assert detail in err and err.endswith('\n') and len(server.requests) == 1

    @pytest.mark.parametrize('kind', [URLError, TimeoutError, ConnectionResetError],
                             ids=['unreachable', 'timeout', 'reset'])
    def test_an_interrupted_execution_is_not_repeated_and_asks_for_the_status(self, server, capsys, kind):
        server.failure = kind('gone')

        err = stopped(capsys, EXECUTE)

        assert 'status' in err and err.endswith('\n') and len(server.requests) == 1

    def test_an_interrupted_fingerprint_read_prepares_nothing(self, server, capsys):
        server.failure = URLError('gone')

        stopped(capsys, ['preview', DEVICE, '--parameters', '{}'])

        assert len(server.requests) == 1
