import asyncio

import pytest
from xknx.dpt import DPTArray, DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueResponse, GroupValueWrite, PropertyValueRead

from knxplain.transport.monitor import BusMonitor


@pytest.fixture
def monitor():
    # Construction creates the xknx object only; nothing connects until __aenter__.
    return BusMonitor('10.10.1.61', group_address_dpts={'1/1/2': {'main': 9, 'sub': 1}})


@pytest.fixture
def sent(monitor, monkeypatch):
    telegrams = []

    class Handler:
        async def send_telegram(self, telegram):
            telegrams.append(telegram)
    monkeypatch.setattr(monitor._xknx, 'cemi_handler', Handler())
    return telegrams


def received(monitor, telegram):
    monitor._xknx.group_address_dpt.set_decoded_data(telegram)
    monitor._on_telegram(telegram)
    return monitor._queue.get_nowait() if not monitor._queue.empty() else None


class TestEvents:
    def test_group_telegram_becomes_an_event_with_decoded_value_and_unit(self, monitor):
        telegram = Telegram(destination_address=GroupAddress('1/1/2'), source_address=IndividualAddress('1.1.4'),
                            payload=GroupValueWrite(DPTArray((0x0c, 0x1a))))
        event = received(monitor, telegram)
        assert (event.source, event.destination, event.service) == ('1.1.4', '1/1/2', 'GroupValueWrite')
        assert event.raw == '0c1a'
        assert (event.value, event.unit) == ('21.0', '°C')

    def test_unknown_type_keeps_raw_bytes_without_value(self, monitor):
        telegram = Telegram(destination_address=GroupAddress('1/1/1'), source_address=IndividualAddress('1.1.4'),
                            payload=GroupValueResponse(DPTBinary(1)))
        event = received(monitor, telegram)
        assert (event.raw, event.value, event.unit) == ('0x01', None, None)

    def test_read_request_has_no_raw_value(self, monitor):
        event = received(monitor, Telegram(destination_address=GroupAddress('1/1/1'), payload=GroupValueRead()))
        assert (event.service, event.raw) == ('GroupValueRead', '')

    def test_point_to_point_telegrams_are_not_monitor_events(self, monitor):
        telegram = Telegram(destination_address=IndividualAddress('1.1.7'), payload=PropertyValueRead(0, 11, 1, 1))
        assert received(monitor, telegram) is None

    def test_discard_forgets_queued_events(self, monitor):
        for _ in range(3):
            received(monitor, Telegram(destination_address=GroupAddress('1/1/1'), payload=GroupValueRead()))
        monitor._on_telegram(Telegram(destination_address=GroupAddress('1/1/1'), payload=GroupValueRead()))
        monitor.discard_pending_events()
        assert monitor._queue.empty()


class TestWrites:
    @pytest.mark.parametrize('value, bit', [(True, 1), (False, 0)])
    def test_switch_write_sends_one_bit_group_value_write(self, monitor, sent, value, bit):
        asyncio.run(monitor.write_switch('1/1/1', value))
        assert len(sent) == 1
        assert sent[0].destination_address == GroupAddress('1/1/1')
        assert sent[0].payload == GroupValueWrite(DPTBinary(bit))

    @pytest.mark.parametrize('value', [1, 'true', None])
    def test_switch_write_refuses_anything_but_a_boolean(self, monitor, sent, value):
        with pytest.raises(ValueError):
            asyncio.run(monitor.write_switch('1/1/1', value))
        assert sent == []

    def test_group_read_sends_a_read_request(self, monitor, sent):
        asyncio.run(monitor.read_group('1/1/2'))
        assert sent[0].payload == GroupValueRead()


class TestConnectionGuards:
    def test_endpoint_reports_the_configured_gateway(self, monitor):
        assert monitor.gateway_endpoint == {'host': '10.10.1.61', 'port': 3671, 'transport': 'TUNNELING'}
        assert BusMonitor('10.10.1.61', 3700, tcp=True).gateway_endpoint['transport'] == 'TUNNELING_TCP'

    @pytest.mark.parametrize('port, tcp', [(3671, True), (3700, False)])
    def test_programming_needs_the_checked_udp_tunnel(self, port, tcp):
        with pytest.raises(ValueError):
            BusMonitor('10.10.1.61', port, tcp=tcp).programming_backend({})

    @pytest.mark.parametrize('tcp, kind', [(False, 'UDPDeviceManagementConnection'),
                                           (True, 'TCPDeviceManagementConnection')])
    def test_local_management_follows_the_tunnel_kind(self, tcp, kind):
        assert type(BusMonitor('10.10.1.61', tcp=tcp).local_management()).__name__ == kind

    def test_not_connected_before_start(self, monitor):
        assert monitor.connected is False

    @pytest.mark.parametrize('tcp, route_back', [(False, True), (True, False)])
    def test_tunnel_reconnects_and_routes_back_only_over_udp(self, tcp, route_back):
        config = BusMonitor('10.10.1.61', tcp=tcp)._xknx.knxip_interface.connection_config
        assert (config.route_back, config.auto_reconnect) == (route_back, True)

    def test_received_telegrams_reach_the_event_queue(self, monitor):
        callbacks = monitor._xknx.telegram_queue.telegram_received_cbs
        assert len(callbacks) == 1
        telegram = Telegram(destination_address=GroupAddress('1/1/1'), payload=GroupValueRead())
        callbacks[0].callback(telegram)
        assert monitor._queue.get_nowait().destination == '1/1/1'

    def test_programming_backend_gets_the_connection_and_the_gateway_host(self, monitor):
        backend = monitor.programming_backend({})
        assert monitor._xknx in vars(backend).values() and '10.10.1.61' in vars(backend).values()

    @pytest.mark.parametrize('tcp', [False, True])
    def test_local_management_addresses_the_configured_gateway(self, tcp):
        connection = BusMonitor('10.10.1.61', 3700, tcp=tcp).local_management()
        assert (connection.gateway_ip, connection.gateway_port) == ('10.10.1.61', 3700)
        if not tcp:
            assert (connection.local_ip, connection.route_back) == ('0.0.0.0', True)

    def test_group_read_names_the_address(self, monitor, sent):
        asyncio.run(monitor.read_group('1/1/2'))
        assert sent[0].destination_address == GroupAddress('1/1/2')

    def test_event_time_is_an_aware_timestamp(self, monitor):
        event = received(monitor, Telegram(destination_address=GroupAddress('1/1/1'), payload=GroupValueRead()))
        assert event.timestamp.tzinfo is not None
