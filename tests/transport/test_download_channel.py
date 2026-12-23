import asyncio

import pytest

from knxplain.programming.release_gate import ReleaseBlocked
from knxplain.transport import download_channel
from knxplain.transport.apdu import APDUError
from knxplain.transport.cemi import CON, IND, REQ, Frame, connected
from knxplain.transport.download_channel import KnxIpDownloadChannel, packet

SOURCE, TARGET = 0x11fa, 0x1107  # 1.1.250 (tunnel), 1.1.7 (device)
READ = connected(bytes.fromhex('03d5000b1001'), 0)


class LoopbackGateway(asyncio.DatagramProtocol):
    """A KNXnet/IP tunnelling server on 127.0.0.1 that the test drives step by step. Never a real gateway."""

    def connection_made(self, transport):
        self.transport, self.inbox = transport, asyncio.Queue()

    def datagram_received(self, data, peer):
        self.inbox.put_nowait((int.from_bytes(data[2:4], 'big'), data[6:], peer))

    async def next(self, service=None):
        got = await asyncio.wait_for(self.inbox.get(), 2)
        assert service is None or got[0] == service, hex(got[0])
        return got

    def reply(self, service, body, peer):
        self.transport.sendto(packet(service, body), peer)


def connect_response(channel_id=7, status=0, address=SOURCE, data_endpoint=bytes(6)):
    return bytes([channel_id, status]) + b'\x08\x01' + data_endpoint + b'\x04\x04' + address.to_bytes(2, 'big')


def indication(source=TARGET, destination=SOURCE, apdu=READ, code=IND, group=False):
    frame = bytearray(Frame(code, source, destination, apdu).encode())
    frame[3] |= 0x80 if group else 0
    return bytes(frame)


@pytest.fixture
def setup(monkeypatch):
    """Returns an async factory: a started loopback gateway and a channel bound to it by a substituted gate."""
    proofs = {'blocked': False}

    async def make(**options):
        loop = asyncio.get_running_loop()
        transport, gateway = await loop.create_datagram_endpoint(LoopbackGateway, local_addr=('127.0.0.1', 0))
        port = transport.get_extra_info('sockname')[1]

        def require_release(archive):
            assert archive == b'archive'
            if proofs['blocked']:
                raise ReleaseBlocked({'blockers': [{'code': 'REAL_TRANSPORT'}]})
            binding = {'local_address': '1.1.250', 'gateway_endpoint': {'host': '127.0.0.1', 'port': port}}
            return {'address': '1.1.7', 'transport_binding': {**binding, **options.get('binding', {})}}
        monkeypatch.setattr(download_channel, 'require_release', require_release)
        gateway.port = port
        return gateway, KnxIpDownloadChannel(b'archive', timeout=options.get('timeout', 1),
                                             heartbeat_interval=options.get('heartbeat_interval', 30))
    make.proofs = proofs
    return make


async def opened(make, response=None, **options):
    gateway, channel = await make(**options)
    task = asyncio.ensure_future(channel.open())
    _, body, peer = await gateway.next(0x0205)
    gateway.reply(0x0206, response(gateway) if response else connect_response(), peer)
    await task
    return gateway, channel, peer


async def send_acknowledged(gateway, channel, peer, raw):
    task = asyncio.ensure_future(channel.send(raw, epoch=1))
    _, body, _ = await gateway.next(0x0420)
    gateway.reply(0x0421, bytes([4, body[1], body[2], 0]), peer)
    await task
    return body


class TestConstruction:
    @pytest.mark.parametrize('options', [dict(timeout=0), dict(timeout=60), dict(timeout='3'),
                                         dict(heartbeat_interval=0), dict(heartbeat_interval=61)])
    def test_invalid_timing_is_refused(self, options):
        with pytest.raises(ValueError):
            KnxIpDownloadChannel(b'archive', **options)

    def test_construction_opens_nothing(self):
        channel = KnxIpDownloadChannel(b'archive', timeout=59.9, heartbeat_interval=60)
        assert (channel.transport, channel.closed, channel.failed) == (None, False, None)


class TestTunnel:
    def test_request_is_tunnelled_and_the_device_answer_is_delivered(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            raw = Frame(REQ, SOURCE, TARGET, READ).encode()
            body = await send_acknowledged(gateway, channel, peer, raw)
            assert body == bytes([4, 7, 0, 0]) + raw and channel.tx == 1
            answer = indication()
            gateway.reply(0x0420, bytes([4, 7, 0, 0]) + answer, peer)
            assert (await gateway.next(0x0421))[1] == bytes([4, 7, 0, 0])
            envelope = await channel.receive()
            channel.close()
            return envelope
        envelope = asyncio.run(run())
        assert (envelope.epoch, envelope.raw) == (1, indication())

    def test_foreign_traffic_is_acknowledged_but_never_delivered(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            foreign = [indication(source=0x1104), indication(destination=0x0901), indication(group=True),
                       indication(code=CON, source=SOURCE, destination=0x1104)]
            for sequence, frame in enumerate(foreign):
                gateway.reply(0x0420, bytes([4, 7, sequence, 0]) + frame, peer)
                await gateway.next(0x0421)
            gateway.reply(0x0420, bytes([4, 7, 4, 0]) + indication(), peer)
            await gateway.next(0x0421)
            envelope = await channel.receive()
            channel.close()
            return channel, envelope
        channel, envelope = asyncio.run(run())
        assert channel.ignored_frames == 4
        assert envelope.raw == indication()

    def test_a_repeated_frame_is_acknowledged_again_but_delivered_once(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            for _ in range(2):
                gateway.reply(0x0420, bytes([4, 7, 0, 0]) + indication(), peer)
                await gateway.next(0x0421)
            await asyncio.sleep(0.01)
            queued = channel.inbound.qsize()
            channel.close()
            return queued, channel.rx
        assert asyncio.run(run()) == (1, 1)

    def test_out_of_order_sequence_fails_the_channel(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(0x0420, bytes([4, 7, 5, 0]) + indication(), peer)
            with pytest.raises(APDUError, match='sequence'):
                await asyncio.wait_for(channel.receive(), 2)
            return channel
        assert asyncio.run(run()).closed is True

    def test_missing_ack_fails_without_a_second_attempt(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup, timeout=0.05)
            with pytest.raises(TimeoutError):
                await channel.send(Frame(REQ, SOURCE, TARGET, READ).encode(), epoch=1)
            await gateway.next(0x0420)
            _, body, _ = await gateway.next()  # the only other datagram is the disconnect
            return channel, body
        channel, disconnect = asyncio.run(run())
        assert channel.closed is True and disconnect[:2] == bytes([7, 0])
        assert isinstance(channel.failed, TimeoutError)

    def test_gateway_disconnect_ends_the_channel(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(0x0209, bytes([7, 0]) + bytes(8), peer)
            assert (await gateway.next(0x020a))[1] == bytes([7, 0])
            with pytest.raises(ConnectionError):
                await channel.receive()
        asyncio.run(run())


class TestRefusals:
    @pytest.mark.parametrize('response', [connect_response(status=0x22), connect_response(address=0x11fb),
                                          connect_response(data_endpoint=bytes([10, 0, 0, 9, 0x0e, 0x57])),
                                          connect_response()[:13]])
    def test_rejected_or_unproven_connection_closes_the_channel(self, setup, response):
        async def run():
            gateway, channel = await setup()
            task = asyncio.ensure_future(channel.open())
            _, _, peer = await gateway.next(0x0205)
            gateway.reply(0x0206, response, peer)
            with pytest.raises(APDUError):
                await task
            return channel
        assert asyncio.run(run()).closed is True

    def test_blocked_gate_opens_no_socket(self, setup):
        async def run():
            _, channel = await setup()
            setup.proofs['blocked'] = True
            with pytest.raises(ReleaseBlocked):
                await channel.open()
            return channel
        assert asyncio.run(run()).transport is None

    @pytest.mark.parametrize('frame', [Frame(REQ, 0x11fb, TARGET, READ), Frame(REQ, SOURCE, 0x1104, READ),
                                       Frame(IND, SOURCE, TARGET, READ)])
    def test_unbound_frames_are_refused_before_any_socket(self, setup, frame):
        async def run():
            _, channel = await setup()
            with pytest.raises(APDUError, match='Unbound'):
                await channel.send(frame.encode(), epoch=1)
            return channel
        assert asyncio.run(run()).transport is None

    def test_closed_channel_refuses_to_open_or_receive(self, setup):
        async def run():
            _, channel = await setup()
            channel.close()
            with pytest.raises(ConnectionError):
                await channel.open()
            with pytest.raises(ConnectionError):
                await channel.receive()
        asyncio.run(run())

    @pytest.mark.parametrize('endpoint', [None, {'host': '127.0.0.1'}, {'host': '127.0.0.1', 'port': 0},
                                          {'host': '127.0.0.1', 'port': 65536}, {'host': '127.0.0.1', 'port': '3671'},
                                          {'host': 'gateway.local', 'port': 3671}])
    def test_proof_needs_an_explicit_ipv4_endpoint(self, setup, endpoint):
        async def run():
            _, channel = await setup(binding={'gateway_endpoint': endpoint})
            with pytest.raises(ValueError):
                channel.proof()
        asyncio.run(run())

    def test_proof_accepts_the_highest_port(self, setup):
        async def run():
            _, channel = await setup(binding={'gateway_endpoint': {'host': '10.10.1.61', 'port': 65535}})
            return channel.proof()[1]
        assert asyncio.run(run()) == {'host': '10.10.1.61', 'port': 65535}

    def test_proof_without_binding_is_refused(self, setup, monkeypatch):
        monkeypatch.setattr(download_channel, 'require_release', lambda archive: {'address': '1.1.7'})
        with pytest.raises(APDUError):
            KnxIpDownloadChannel(b'archive').proof()

    def test_source_equal_to_target_is_refused(self, setup):
        async def run():
            _, channel = await setup(binding={'local_address': '1.1.7'})
            with pytest.raises(APDUError, match='source equals target'):
                channel.proof()
        asyncio.run(run())


class TestEvidenceAndKeepalive:
    def test_trace_records_what_went_out_and_what_came_in(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            raw = Frame(REQ, SOURCE, TARGET, READ).encode()
            await send_acknowledged(gateway, channel, peer, raw)
            gateway.reply(0x0420, bytes([4, 7, 0, 0]) + indication(source=0x1104), peer)
            gateway.reply(0x0420, bytes([4, 7, 1, 0]) + indication(), peer)
            await gateway.next(0x0421)
            await gateway.next(0x0421)
            await channel.receive()
            channel.close()
            return raw, channel.trace
        raw, trace = asyncio.run(run())
        assert trace == [
            {'direction': 'out', 'epoch': 1, 'cemi_hex': raw.hex()},
            {'direction': 'wire_in', 'cemi_hex': indication(source=0x1104).hex(), 'ignored': True},
            {'direction': 'wire_in', 'cemi_hex': indication().hex(), 'ignored': False},
            {'direction': 'in', 'epoch': 1, 'cemi_hex': indication().hex()},
        ]

    def test_consecutive_sends_use_increasing_sequences(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            raw = Frame(REQ, SOURCE, TARGET, READ).encode()
            first = await send_acknowledged(gateway, channel, peer, raw)
            second = await send_acknowledged(gateway, channel, peer, raw)
            channel.close()
            return first[2], second[2], channel.tx
        assert asyncio.run(run()) == (0, 1, 2)

    def test_heartbeat_checks_the_connection_state_and_fails_on_a_bad_answer(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup, heartbeat_interval=0.02)
            _, body, _ = await gateway.next(0x0207)
            assert body == bytes([7, 0]) + download_channel.HPAI
            gateway.reply(0x0208, bytes([7, 0]), peer)
            _, body, _ = await gateway.next(0x0207)
            assert channel.failed is None
            gateway.reply(0x0208, bytes([7, 0x21]), peer)
            with pytest.raises(APDUError, match='Connection-state'):
                await asyncio.wait_for(channel.receive(), 2)
        asyncio.run(run())

    def test_heartbeat_stops_the_channel_when_the_gate_closes(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup, heartbeat_interval=0.02)
            setup.proofs['blocked'] = True
            with pytest.raises(ReleaseBlocked):
                await asyncio.wait_for(channel.receive(), 2)
            return channel
        assert asyncio.run(run()).closed is True

    def test_close_sends_one_disconnect_request(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            channel.close()
            channel.close()
            service, body, _ = await gateway.next()
            assert gateway.inbox.empty()
            return service, body
        assert asyncio.run(run()) == (0x0209, bytes([7, 0]) + download_channel.HPAI)


class TestWireDetails:
    def test_data_endpoint_on_the_gateway_host_is_used(self, setup):
        async def run():
            def response(gateway):
                return connect_response(data_endpoint=bytes([127, 0, 0, 1]) + gateway.port.to_bytes(2, 'big'))
            gateway, channel, peer = await opened(setup, response=response)
            await send_acknowledged(gateway, channel, peer, Frame(REQ, SOURCE, TARGET, READ).encode())
            channel.close()
            return channel.data_peer, gateway.port
        data_peer, port = asyncio.run(run())
        assert data_peer == ('127.0.0.1', port)

    @pytest.mark.parametrize('endpoint', [bytes([0, 0, 0, 0, 0x0e, 0x57]), bytes([127, 0, 0, 1, 0, 0])])
    def test_wildcard_host_with_a_port_or_a_zero_port_is_refused(self, setup, endpoint):
        async def run():
            with pytest.raises(APDUError):
                await opened(setup, response=lambda gateway: connect_response(data_endpoint=endpoint))
        asyncio.run(run())

    def test_additional_information_is_removed_before_delivery(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            plain = indication()
            with_info = plain[:1] + b'\x02\x03\x00' + plain[2:]
            gateway.reply(0x0420, bytes([4, 7, 0, 0]) + with_info, peer)
            await gateway.next(0x0421)
            envelope = await channel.receive()
            channel.close()
            return envelope.raw
        assert asyncio.run(run()) == indication()

    def test_a_repeat_of_sequence_255_right_after_connect_is_acknowledged(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(0x0420, bytes([4, 7, 255, 0]) + indication(), peer)
            _, ack, _ = await gateway.next(0x0421)
            await asyncio.sleep(0.01)
            channel.close()
            return ack, channel.failed, channel.inbound.qsize()
        assert asyncio.run(run()) == (bytes([4, 7, 255, 0]), None, 0)

    def test_disconnect_while_waiting_for_an_ack_ends_the_send_at_once(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup, timeout=5)
            task = asyncio.ensure_future(channel.send(Frame(REQ, SOURCE, TARGET, READ).encode(), epoch=1))
            await gateway.next(0x0420)
            gateway.reply(0x0209, bytes([7, 0]), peer)
            with pytest.raises(ConnectionError):
                await asyncio.wait_for(task, 1)
        asyncio.run(run())

    def test_the_first_failure_is_kept(self):
        channel = KnxIpDownloadChannel(b'archive')
        first = ConnectionError('first')
        channel.fail(first)
        channel.fail(OSError('second'))
        with pytest.raises(ConnectionError) as caught:
            asyncio.run(channel.receive())
        assert caught.value is first

    @pytest.mark.parametrize('service, body', [
        (0x0420, bytes([4, 8, 0, 0]) + bytes(10)),          # other channel
        (0x0420, bytes([4, 7, 0, 1]) + bytes(10)),          # reserved byte set
        (0x0420, bytes([5, 7, 0, 0]) + bytes(10)),          # wrong structure length
        (0x0420, bytes([4, 7, 0, 0])),                      # no cEMI
        (0x0420, bytes([4, 7, 0, 0, 0x29])),                # truncated cEMI
        (0x0420, bytes([4, 7, 0, 0]) + b'\x11\x00' + bytes(8)),  # request code from the gateway
        (0x0421, bytes([4, 8, 0, 0])),                      # ACK for another channel
        (0x0421, bytes([4, 7, 0, 1])),                      # negative ACK
        (0x0421, bytes([4, 7, 0])),
        (0x0209, bytes([8, 0])),                            # disconnect for another channel
        (0x0209, bytes([7])),
        (0x0530, bytes(4)),                                 # unknown service
    ])
    def test_malformed_or_foreign_datagrams_fail_the_channel(self, setup, service, body):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(service, body, peer)
            with pytest.raises(APDUError):
                await asyncio.wait_for(channel.receive(), 2)
        asyncio.run(run())

    @pytest.mark.parametrize('datagram', [bytes.fromhex('0610042000'), bytes.fromhex('0611042000080000'),
                                          bytes.fromhex('0610042000090000')])
    def test_broken_knxnetip_headers_fail_the_channel(self, setup, datagram):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.transport.sendto(datagram, peer)
            with pytest.raises(APDUError, match='header'):
                await asyncio.wait_for(channel.receive(), 2)
        asyncio.run(run())

    @pytest.mark.parametrize('frame', [
        indication(apdu=b'\x43' + bytes(254)),                       # extended frame, KNXnet/IP length above 255
        indication(apdu=bytes([0xc2])),                              # one-byte T_ACK from the device
        indication(code=CON, source=SOURCE, destination=TARGET),     # confirmation of our own request
    ])
    def test_long_frames_control_frames_and_confirmations_are_delivered(self, setup, frame):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(0x0420, bytes([4, 7, 0, 0]) + frame, peer)
            await gateway.next(0x0421)
            envelope = await asyncio.wait_for(channel.receive(), 2)
            channel.close()
            return envelope.raw
        assert asyncio.run(run()) == frame

    @pytest.mark.parametrize('service, body', [(0x0421, bytes([4, 7, 9, 0])), (0x0206, connect_response()),
                                               (0x0208, bytes([7, 0]))])
    def test_late_or_unexpected_answers_without_a_pending_request_are_ignored(self, setup, service, body):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(service, body, peer)
            gateway.reply(0x0420, bytes([4, 7, 0, 0]) + indication(), peer)
            await gateway.next(0x0421)
            envelope = await asyncio.wait_for(channel.receive(), 2)
            channel.close()
            return channel.failed, envelope.raw
        assert asyncio.run(run()) == (None, indication())

    def test_point_to_point_frame_with_extended_format_bits_fails(self, setup):
        frame = bytearray(indication())
        frame[3] |= 0x01

        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(0x0420, bytes([4, 7, 0, 0]) + bytes(frame), peer)
            with pytest.raises(APDUError):
                await asyncio.wait_for(channel.receive(), 2)
        asyncio.run(run())

    def test_connection_with_another_connection_type_is_refused(self, setup):
        response = bytearray(connect_response())
        response[11] = 0x03  # CRD of a device management connection, not a tunnel

        async def run():
            with pytest.raises(APDUError):
                await opened(setup, response=lambda gateway: bytes(response))
        asyncio.run(run())

    def test_close_while_waiting_for_an_ack_cancels_the_send(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup, timeout=5)
            task = asyncio.ensure_future(channel.send(Frame(REQ, SOURCE, TARGET, READ).encode(), epoch=1))
            await gateway.next(0x0420)
            channel.close()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
        asyncio.run(run())

    @pytest.mark.parametrize('header', [bytes([4, 8, 0, 0]), bytes([4, 7, 0, 1]), bytes([5, 7, 0, 0])])
    def test_tunnel_requests_with_valid_cemi_but_wrong_attribution_fail(self, setup, header):
        async def run():
            gateway, channel, peer = await opened(setup)
            gateway.reply(0x0420, header + indication(), peer)
            with pytest.raises(APDUError, match='attribution'):
                await asyncio.wait_for(channel.receive(), 2)
        asyncio.run(run())

    def test_datagrams_from_other_hosts_are_ignored(self, setup):
        async def run():
            gateway, channel, peer = await opened(setup)
            channel.receive_datagram(packet(0x0209, bytes([7, 0])), ('127.0.0.2', gateway.port))
            return channel
        channel = asyncio.run(run())
        assert channel.failed is None
