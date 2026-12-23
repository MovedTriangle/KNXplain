import asyncio
import socket
from types import SimpleNamespace

import pytest

from knxplain import i18n
from knxplain.i18n import english, using_language
from knxplain.transport import test_send
from knxplain.transport.test_send import (BusTestRefused, BusTestSendFailed, MonitorGroupWriter, check_test_target,
                                          gateway_reachable, parse_one_bit, refusal_text, resolve_dpt, send_test_value)

GATEWAY = '10.10.1.61'


class RecordingWriter:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    async def write_group(self, ga, value):
        self.calls.append((ga, value))
        if self.error:
            raise self.error


def send(writer, *, gateway=GATEWAY, ga='1/1/3', value='ein', confirmed=None, reachable=lambda ip: True,
         dpt='1.001'):
    return asyncio.run(send_test_value(writer, gateway, ga, value, ga if confirmed is None else confirmed,
                                       reachable, dpt=dpt))


class TestParseOneBit:
    @pytest.mark.parametrize('word', ['ein', ' AN ', 'On', '1', 'true'])
    def test_on_words(self, word):
        assert parse_one_bit(word) is True

    @pytest.mark.parametrize('word', ['aus', 'OFF', '0', 'False '])
    def test_off_words(self, word):
        assert parse_one_bit(word) is False

    @pytest.mark.parametrize('word', ['', 'halb', '2', None, 1, True])
    def test_anything_else_is_refused(self, word):
        with pytest.raises(ValueError):
            parse_one_bit(word)


class TestSendTestValue:
    def test_sends_exactly_one_canonical_value_after_all_checks(self):
        writer = RecordingWriter()
        assert send(writer, value=' Off ') == {'sent': True, 'ga': '1/1/3', 'value': 'Aus'}
        assert writer.calls == [('1/1/3', 'Aus')]

    @pytest.mark.parametrize('arguments, reason', [
        (dict(gateway=None), 'gateway_not_selected'),
        (dict(gateway='  '), 'gateway_not_selected'),
        (dict(gateway='192.168.1.20'), 'outside_allowed_network'),
        (dict(gateway='10.11.0.1'), 'outside_allowed_network'),
        (dict(gateway='gateway.local'), 'outside_allowed_network'),
        (dict(ga='32/0/0'), 'invalid_group_address'),
        (dict(ga='1/8/0'), 'invalid_group_address'),
        (dict(ga='1/1/256'), 'invalid_group_address'),
        (dict(ga='01/1/3'), 'invalid_group_address'),
        (dict(ga='1/1/3', confirmed='1/1/4'), 'address_not_confirmed'),
        (dict(dpt='1.008'), 'dpt_not_supported'),
        (dict(dpt=None), 'dpt_not_supported'),
        (dict(value='50 %'), 'invalid_value'),
        (dict(reachable=lambda ip: False), 'gateway_unreachable'),
    ])
    def test_refusals_happen_before_anything_is_sent(self, arguments, reason):
        writer = RecordingWriter()
        with pytest.raises(BusTestRefused) as caught:
            send(writer, **arguments)
        assert caught.value.reason == reason
        assert str(caught.value) == refusal_text(reason)
        assert writer.calls == []

    def test_wrong_input_is_refused_without_probing_the_gateway(self):
        probes = []
        with pytest.raises(BusTestRefused):
            send(RecordingWriter(), ga='x', reachable=probes.append)
        assert probes == []

    @pytest.mark.parametrize('ga', ['0/0/1', '31/7/255', '15/3/99', '10/0/0'])
    def test_group_address_bounds_are_accepted(self, ga):
        assert send(RecordingWriter(), ga=ga)['ga'] == ga

    def test_failed_write_is_reported_once_and_never_retried(self):
        writer = RecordingWriter(error=TimeoutError())
        with pytest.raises(BusTestSendFailed) as caught:
            send(writer)
        assert writer.calls == [('1/1/3', 'Ein')]
        assert isinstance(caught.value.__cause__, TimeoutError)


class TestTargetCheck:
    def test_probe_that_raises_counts_as_unreachable(self):
        def broken(ip):
            raise OSError('no route')
        with pytest.raises(BusTestRefused, match=refusal_text('gateway_unreachable')):
            check_test_target(GATEWAY, broken)

    def test_reachable_gateway_in_the_network_passes(self):
        assert check_test_target(GATEWAY, lambda ip: ip == GATEWAY) is None


class TestGatewayReachable:
    @pytest.mark.parametrize('address', ['gateway.local', '::1', ''])
    def test_names_and_ipv6_are_never_probed(self, address, monkeypatch):
        monkeypatch.setattr(test_send, '_udp_answers', pytest.fail)
        assert gateway_reachable(address) is False

    def test_udp_answer_is_enough(self, monkeypatch):
        asked = []
        monkeypatch.setattr(test_send, '_udp_answers', lambda *probe: asked.append(probe) or True)
        monkeypatch.setattr(test_send, '_tcp_opens', pytest.fail)
        assert gateway_reachable(GATEWAY, 3700, 0.5) is True
        assert asked == [(GATEWAY, 3700, 0.5)]

    @pytest.mark.parametrize('udp, tcp, expected', [(OSError, True, True), (False, True, True),
                                                    (OSError, OSError, False), (False, OSError, False)])
    def test_tcp_is_the_fallback_and_errors_mean_unreachable(self, monkeypatch, udp, tcp, expected):
        def probe(result):
            def run(host, port, timeout):
                if result is OSError:
                    raise socket.timeout()
                return result
            return run
        monkeypatch.setattr(test_send, '_udp_answers', probe(udp))
        monkeypatch.setattr(test_send, '_tcp_opens', probe(tcp))
        assert gateway_reachable(GATEWAY) is expected

    def test_udp_probe_needs_a_description_response_from_the_gateway_itself(self):
        # A loopback peer stands in for the gateway; it answers the description request.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
            peer.bind(('127.0.0.1', 0))
            port = peer.getsockname()[1]

            async def run():
                loop = asyncio.get_running_loop()
                probe = loop.run_in_executor(None, test_send._udp_answers, '127.0.0.1', port, 2)
                request, sender = await loop.run_in_executor(None, peer.recvfrom, 64)
                peer.sendto(bytes.fromhex('0610020400080000'), sender)
                return request, await probe
            request, answered = asyncio.run(run())
        assert request == test_send.DESCRIPTION_REQUEST
        assert answered is True

    def test_udp_probe_rejects_another_answer_and_times_out_on_silence(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
            peer.bind(('127.0.0.1', 0))
            port = peer.getsockname()[1]

            async def run():
                loop = asyncio.get_running_loop()
                probe = loop.run_in_executor(None, test_send._udp_answers, '127.0.0.1', port, 2)
                _, sender = await loop.run_in_executor(None, peer.recvfrom, 64)
                peer.sendto(bytes.fromhex('0610020600080000'), sender)  # a CONNECT_RESPONSE, not a description
                return await probe
            assert asyncio.run(run()) is False
            with pytest.raises(OSError):
                test_send._udp_answers('127.0.0.1', port, 0.05)


class TestHelpers:
    def test_monitor_writer_uses_only_write_switch(self):
        calls = []

        async def write_switch(ga, value):
            calls.append((ga, value))
        writer = MonitorGroupWriter(SimpleNamespace(write_switch=write_switch))
        asyncio.run(writer.write_group('1/1/3', 'Aus'))
        assert calls == [('1/1/3', False)]

    def test_resolve_dpt_refuses_unknown_and_data_secure_addresses(self):
        model = SimpleNamespace(
            group_addresses={'1/1/3': SimpleNamespace(dpt='1.001'), '1/1/4': SimpleNamespace(dpt='1.001')},
            _raw={'group_addresses': {'1/1/3': {}, '1/1/4': {'data_secure': True}}})
        assert resolve_dpt(model, '1/1/3') == '1.001'
        with pytest.raises(BusTestRefused, match=refusal_text('unknown_group_address')):
            resolve_dpt(model, '9/9/9')
        with pytest.raises(BusTestRefused, match=refusal_text('data_secure_unsupported')):
            resolve_dpt(model, '1/1/4')

    @pytest.mark.parametrize('reason', ['outside_allowed_network', 'gateway_unreachable', 'gateway_not_selected',
                                        'address_not_confirmed', 'invalid_group_address', 'unknown_group_address',
                                        'data_secure_unsupported', 'invalid_value', 'dpt_not_supported',
                                        'send_failed'])
    def test_every_refusal_reason_has_its_own_translated_text(self, reason):
        # The web interface shows these texts; a reason without text would show the bare key.
        with using_language('de'):
            text = refusal_text(reason)
        assert text != reason and text.source in i18n.catalog('de') and text != english(text)

    def test_failed_send_carries_the_send_failed_text(self):
        with pytest.raises(BusTestSendFailed) as caught:
            send(RecordingWriter(error=OSError()))
        assert str(caught.value) == refusal_text('send_failed')

    def test_one_log_line_records_gateway_address_and_value(self, caplog):
        with caplog.at_level('INFO', logger='knxplain.bus_test'):
            send(RecordingWriter(), value='1')
        assert len(caplog.records) == 1
        line = caplog.records[0].getMessage()
        assert all(part in line for part in (GATEWAY, 'ga=1/1/3', 'value=Ein', 'time='))

    def test_network_refusal_names_the_approved_network(self):
        assert '10.10.0.0/16' in refusal_text('outside_allowed_network')

    def test_unknown_refusal_reason_is_shown_as_it_is(self):
        assert refusal_text('something_new') == 'something_new'
        assert str(BusTestRefused('gateway_unreachable', 'own text')) == 'own text'
