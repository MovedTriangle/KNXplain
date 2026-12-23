"""The offline cEMI channel: the scripted link, transport faults and the byte-level peer of the in-memory device."""
import asyncio

import pytest

from downloads.ids import safe_id
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.transport import Envelope, ScriptedCemiLink, SimulatedCemiLink, TransportFault
from knxplain.transport import cemi
from knxplain.transport.apdu import APDUError, encode_request
from simulation.systemb_data import run

CLIENT, DEVICE = 0x00F0, 0x1107
DESCRIPTOR = bytes.fromhex('0300')
READ_56 = encode_request({'service': 'ReadProperty', 'object_index': 0, 'property_id': 56, 'start_index': 1,
                          'count': 1})
ANSWER_56 = bytes.fromhex('03d600381001000f')
SERVICES = ['Connect', 'Disconnect', 'Descriptor', 'Description', 'ReadProperty', 'WriteProperty', 'LoadEvent',
            'MemoryRead', 'MemoryWrite', 'UserMemoryRead', 'UserMemoryWrite']
KINDS = ['drop_ack', 'drop_response', 'wrong_ack', 'nak', 'wrong_source', 'wrong_destination', 'wrong_sequence',
         'wrong_apci', 'wrong_epoch', 'negative_confirmation', 'duplicate', 'response_before_ack', 'disconnect',
         'truncated']


def req(tpdu, source=CLIENT, destination=DEVICE, code=cemi.REQ):
    return cemi.Frame(code, source, destination, tpdu).encode()


def con(tpdu, negative=False):
    return cemi.Frame(cemi.CON, CLIENT, DEVICE, tpdu, negative).encode()


def ind(tpdu, source=DEVICE, destination=CLIENT):
    return cemi.Frame(cemi.IND, source, destination, tpdu).encode()


def ack(sequence, kind=cemi.ACK):
    return ind(cemi.control(kind, sequence))


def answer(apdu, sequence=0, **addresses):
    return ind(cemi.connected(apdu, sequence), **addresses)


class Peer:
    """A link to a fresh device; `put` sends one frame and returns the queued frames as (epoch, bytes)."""

    def __init__(self, *faults, device=None):
        self.device = device or SimulatedSystemBDevice()
        self.link = SimulatedCemiLink(self.device, faults=[TransportFault(*f) for f in faults])

    def put(self, raw, epoch=1):
        async def exchange():
            await self.link.send(raw, epoch)
            received = []
            while not self.link.inbound.empty():
                envelope = await self.link.receive()
                received.append((envelope.epoch, envelope.raw))
            return received
        return run(exchange())

    def connect(self):
        return self.put(req(cemi.control(cemi.CONNECT)))

    def request(self, apdu, sequence=0, **addresses):
        return self.put(req(cemi.connected(apdu, sequence), **addresses))

    def frames(self, apdu, sequence=0):
        return [raw for _, raw in self.request(apdu, sequence)]


def connected(*faults, **options):
    peer = Peer(*faults, **options)
    peer.connect()
    return peer


class TestScriptedLink:
    def test_a_scripted_send_queues_the_replies_with_the_epoch_and_logs_both_directions(self):
        other = Envelope(9, b'\x02')
        link = ScriptedCemiLink([(b'\x01', [b'\x03', other])])

        async def exchange():
            await link.send(b'\x01', 4)
            return await link.receive(), await link.receive()

        first, second = run(exchange())

        assert (first, second) == (Envelope(4, b'\x03'), other)
        assert link.trace == [{'direction': 'out', 'epoch': 4, 'cemi_hex': '01'},
                              {'direction': 'in', 'epoch': 4, 'cemi_hex': '03'},
                              {'direction': 'in', 'epoch': 9, 'cemi_hex': '02'}]

    def test_the_steps_are_used_in_order(self):
        link = ScriptedCemiLink([(b'\x01', []), (b'\x02', [])])

        run(link.send(b'\x01', 1))
        run(link.send(b'\x02', 1))

        assert link.steps == []

    def test_other_bytes_than_scripted_are_refused(self):
        with pytest.raises(APDUError):
            run(ScriptedCemiLink([(b'\x01', [])]).send(b'\x02', 1))

    def test_a_send_without_script_is_refused(self):
        with pytest.raises(APDUError):
            run(ScriptedCemiLink().send(b'\x01', 1))

    def test_a_scripted_link_has_no_model_restart(self):
        with pytest.raises(APDUError):
            run(ScriptedCemiLink().restart_model())

    def test_a_new_link_is_open(self):
        link = ScriptedCemiLink()

        assert (link.closed, link.trace, link.steps) == (False, [], [])

    @pytest.mark.parametrize('call', [lambda link: link.send(b'\x01', 1), lambda link: link.receive()], ids=safe_id)
    def test_a_closed_link_refuses(self, call):
        link = ScriptedCemiLink([(b'\x01', [])])
        link.close()

        async def attempt():
            async with asyncio.timeout(.05):
                await call(link)

        with pytest.raises(ConnectionError):
            run(attempt())
        assert link.closed

    def test_closing_drops_the_queued_frames(self):
        link = ScriptedCemiLink()
        link.inbound.put_nowait(Envelope(1, b'a'))
        link.inbound.put_nowait(Envelope(1, b'b'))

        link.close()

        assert link.inbound.empty()


class TestTransportFault:
    @pytest.mark.parametrize('service', SERVICES)
    def test_every_service_can_fail(self, service):
        assert TransportFault(service, 'nak').service == service

    @pytest.mark.parametrize('kind', KINDS)
    def test_every_kind_is_known(self, kind):
        assert TransportFault('ReadProperty', kind).kind == kind

    @pytest.mark.parametrize('occurrence', [1, 100000])
    def test_the_occurrence_bounds_are_accepted(self, occurrence):
        assert TransportFault('Connect', 'nak', occurrence).occurrence == occurrence

    def test_the_first_occurrence_is_the_default(self):
        assert TransportFault('Connect', 'nak').occurrence == 1

    @pytest.mark.parametrize('occurrence', [0, 100001, True, 1.0], ids=safe_id)
    def test_an_occurrence_out_of_range_is_refused(self, occurrence):
        with pytest.raises(APDUError):
            TransportFault('Connect', 'nak', occurrence)

    @pytest.mark.parametrize('service, kind', [('Identity', 'nak'), ('Restart', 'nak'), ('Connect', 'reject')])
    def test_an_unknown_service_or_kind_is_refused(self, service, kind):
        with pytest.raises(APDUError):
            TransportFault(service, kind)


class TestPeerGate:
    def test_only_the_exact_simulator_device_is_supported(self):
        class Other(SimulatedSystemBDevice):
            pass

        with pytest.raises(APDUError):
            SimulatedCemiLink(Other())

    def test_a_new_peer_has_no_session(self):
        link = Peer().link

        assert (link.counts, link.tx_sequence, link.rx_sequence) == ({}, 0, 0)
        assert link.synthetic_actions == [] and link.connection_addresses is None and link.faults == ()

    def test_a_closed_peer_refuses_to_send(self):
        peer = connected()
        peer.link.close()

        with pytest.raises(ConnectionError):
            peer.connect()

    def test_closing_ends_the_session_of_the_device_too(self):
        peer = connected()

        peer.link.close()

        assert not peer.device.connected and peer.link.connection_addresses is None and peer.link.closed

    def test_a_frame_that_is_no_request_is_refused(self):
        with pytest.raises(APDUError):
            Peer().put(req(cemi.control(cemi.CONNECT), code=cemi.IND))


class TestPeerControl:
    def test_a_connect_is_confirmed_and_opens_the_device_session(self):
        peer = Peer()

        assert peer.connect() == [(1, con(cemi.control(cemi.CONNECT)))]
        assert peer.device.connected and peer.link.connection_addresses == (CLIENT, DEVICE)
        assert peer.link.counts == {'Connect': 1}
        assert peer.link.trace[0] == {'direction': 'out', 'epoch': 1,
                                      'cemi_hex': req(cemi.control(cemi.CONNECT)).hex()}

    def test_a_disconnect_is_confirmed_and_closes_the_device_session(self):
        peer = connected()

        assert peer.put(req(cemi.control(cemi.DISCONNECT))) == [(1, con(cemi.control(cemi.DISCONNECT)))]
        assert not peer.device.connected and peer.link.connection_addresses is None
        assert peer.link.counts['Disconnect'] == 1

    def test_a_new_connection_starts_the_sequences_at_zero(self):
        peer = connected()
        peer.request(READ_56)

        peer.put(req(cemi.control(cemi.DISCONNECT)))
        peer.connect()

        assert (peer.link.tx_sequence, peer.link.rx_sequence) == (0, 0)

    def test_the_ack_of_the_last_answer_is_only_confirmed(self):
        peer = connected()
        peer.request(READ_56)

        assert peer.put(req(cemi.control(cemi.ACK, 0))) == [(1, con(cemi.control(cemi.ACK, 0)))]
        assert peer.link.counts == {'Connect': 1, 'ReadProperty': 1}

    @pytest.mark.parametrize('sequence', [1, 15])
    def test_an_ack_of_another_sequence_is_refused(self, sequence):
        peer = connected()
        peer.request(READ_56)

        with pytest.raises(APDUError):
            peer.put(req(cemi.control(cemi.ACK, sequence)))

    def test_a_nak_of_the_client_is_refused(self):
        peer = connected()
        peer.request(READ_56)

        with pytest.raises(APDUError):
            peer.put(req(cemi.control(cemi.NAK, 0)))

    @pytest.mark.parametrize('tpdu', [cemi.control(cemi.ACK), cemi.connected(READ_56, 0)], ids=safe_id)
    def test_a_frame_without_connection_is_refused(self, tpdu):
        with pytest.raises(APDUError):
            Peer().put(req(tpdu))

    @pytest.mark.parametrize('source, destination', [(CLIENT + 1, DEVICE), (CLIENT, DEVICE + 1)])
    @pytest.mark.parametrize('tpdu', [cemi.control(cemi.ACK), cemi.connected(READ_56, 0)], ids=safe_id)
    def test_a_frame_of_another_connection_is_refused(self, tpdu, source, destination):
        peer = connected()

        with pytest.raises(APDUError):
            peer.put(req(tpdu, source, destination))


class TestPeerData:
    def test_a_read_is_confirmed_acknowledged_and_answered(self):
        peer = connected()

        frames = peer.frames(READ_56)

        assert frames == [con(cemi.connected(READ_56, 0)), ack(0), answer(ANSWER_56)]
        assert peer.link.tx_sequence == 1 and peer.link.rx_sequence == 1
        assert peer.link.counts['ReadProperty'] == 1

    def test_the_frames_carry_the_epoch_of_the_send(self):
        peer = connected()

        assert {epoch for epoch, _ in peer.put(req(cemi.connected(READ_56, 0)), epoch=7)} == {7}

    def test_the_descriptor_read_answers_the_mask(self):
        peer = connected()

        frames = peer.frames(DESCRIPTOR)

        assert frames[2] == answer(bytes.fromhex('034007b0'))
        assert peer.link.counts['Descriptor'] == 1 and peer.device.calls[-1] == {'service': 'Connect'}

    def test_a_write_of_the_load_control_is_a_load_event(self):
        peer = connected()
        unload = encode_request({'service': 'LoadEvent', 'object_index': 4, 'property_id': 5, 'start_index': 1,
                                 'count': 1, 'data': b'\x04' + bytes(9)})

        peer.frames(unload)

        assert peer.link.counts['LoadEvent'] == 1 and peer.device.states[4] == 0

    def test_a_write_without_answer_is_only_acknowledged(self):
        peer = connected()
        peer.device.allocations[4] = (0x100, bytearray(4))
        peer.device.states[4] = 2
        write = encode_request({'service': 'MemoryWrite', 'address': 0x100, 'count': 1, 'data': b'\x01'})

        assert peer.frames(write) == [con(cemi.connected(write, 0)), ack(0)]
        assert peer.link.rx_sequence == 0 and peer.link.tx_sequence == 1

    def test_the_request_limit_of_the_device_applies(self):
        peer = connected()

        with pytest.raises(APDUError):
            peer.frames(encode_request({'service': 'WriteProperty', 'object_index': 4, 'property_id': 27,
                                        'start_index': 1, 'count': 1, 'data': bytes(11)}))

    def test_a_skipped_sequence_is_refused(self):
        with pytest.raises(APDUError):
            connected().request(READ_56, 1)

    def test_a_repeated_frame_is_acknowledged_again_without_a_second_execution(self):
        peer = connected()
        peer.request(READ_56)
        calls = len(peer.device.calls)

        frames = peer.frames(READ_56)

        assert frames == [con(cemi.connected(READ_56, 0)), ack(0)]
        assert [epoch for epoch, _ in peer.put(req(cemi.connected(READ_56, 0)), epoch=3)] == [3, 3]
        assert len(peer.device.calls) == calls and peer.link.tx_sequence == 1
        assert peer.link.counts['ReadProperty'] == 1

    def test_the_sequences_run_modulo_16(self):
        peer = connected()

        for n in range(17):
            frames = peer.frames(READ_56, n % 16)
            assert frames[1:] == [ack(n % 16), answer(ANSWER_56, n % 16)]

        assert (peer.link.tx_sequence, peer.link.rx_sequence) == (1, 1)
        assert peer.put(req(cemi.control(cemi.ACK, 0)))

    def test_the_repeat_of_sequence_15_is_recognised_after_the_wrap(self):
        peer = connected()
        for n in range(16):
            peer.request(READ_56, n)

        assert peer.frames(READ_56, 15)[1:] == [ack(15)]

    def test_the_ack_of_sequence_15_is_accepted_after_the_wrap(self):
        peer = connected()
        for n in range(16):
            peer.request(READ_56, n)

        assert peer.put(req(cemi.control(cemi.ACK, 15)))

    def test_the_model_restart_is_noted_and_runs_on_the_device(self):
        peer = connected()

        run(peer.link.restart_model())

        assert len(peer.link.synthetic_actions) == 1
        assert not peer.device.connected and peer.device.calls[-1] == {'service': 'RestartModel'}


def faulty(kind, apdu=READ_56, service='ReadProperty', **options):
    peer = connected((service, kind), **options)
    return peer, peer.request(apdu)


class TestPeerFaults:
    CON = con(cemi.connected(READ_56, 0))

    @pytest.mark.parametrize('kind, expected', [
        ('drop_ack', [CON, answer(ANSWER_56)]),
        ('drop_response', [CON, ack(0)]),
        ('negative_confirmation', [con(cemi.connected(READ_56, 0), True), ack(0), answer(ANSWER_56)]),
        ('duplicate', [CON, ack(0), answer(ANSWER_56), answer(ANSWER_56)]),
        ('response_before_ack', [CON, answer(ANSWER_56), ack(0)]),
        ('truncated', [CON[:-1]]),
        ('wrong_ack', [CON, ack(1), answer(ANSWER_56)]),
        ('nak', [CON, ack(0, cemi.NAK), answer(ANSWER_56)]),
        ('wrong_source', [CON, ack(0), answer(ANSWER_56, source=DEVICE ^ 1)]),
        ('wrong_destination', [CON, ack(0), answer(ANSWER_56, destination=CLIENT ^ 1)]),
        ('wrong_sequence', [CON, ack(0), answer(ANSWER_56, sequence=1)]),
        ('wrong_apci', [CON, ack(0), answer(b'\x00\x00')]),
    ], ids=KINDS[:2] + ['negative_confirmation', 'duplicate', 'response_before_ack', 'truncated', 'wrong_ack', 'nak',
                        'wrong_source', 'wrong_destination', 'wrong_sequence', 'wrong_apci'])
    def test_a_fault_changes_the_frames(self, kind, expected):
        _, received = faulty(kind)

        assert [raw for _, raw in received] == expected

    def test_a_wrong_epoch_moves_every_frame_one_epoch_back(self):
        peer = connected(('ReadProperty', 'wrong_epoch'))

        received = peer.put(req(cemi.connected(READ_56, 0)), epoch=5)

        assert [epoch for epoch, _ in received] == [4, 4, 4]

    def test_a_disconnect_closes_the_device_and_the_connection(self):
        peer, received = faulty('disconnect')

        assert [raw for _, raw in received] == [self.CON, ind(cemi.control(cemi.DISCONNECT))]
        assert not peer.device.connected and peer.link.connection_addresses is None

    def test_the_sequence_ack_and_nak_of_a_late_request_keep_their_number(self):
        for kind, expected in (('wrong_ack', ack(0)), ('nak', ack(15, cemi.NAK)),):
            peer = connected(('ReadProperty', kind, 16))
            for n in range(15):
                peer.request(READ_56, n)

            frames = peer.frames(READ_56, 15)

            assert frames[1] == expected

    def test_a_wrong_sequence_of_answer_15_wraps_to_0(self):
        peer = connected(('ReadProperty', 'wrong_sequence', 16))
        for n in range(15):
            peer.request(READ_56, n)

        assert peer.frames(READ_56, 15)[2] == answer(ANSWER_56, 0)

    def test_only_the_named_occurrence_fails(self):
        peer = connected(('ReadProperty', 'drop_response', 2))

        assert len(peer.frames(READ_56, 0)) == 3
        assert len(peer.frames(READ_56, 1)) == 2
        assert len(peer.frames(READ_56, 2)) == 3

    def test_a_fault_of_another_service_does_not_apply(self):
        peer = connected(('MemoryRead', 'drop_ack'))

        assert len(peer.frames(READ_56)) == 3

    @pytest.mark.parametrize('kind', ['drop_ack', 'wrong_ack', 'nak'])
    def test_a_fault_of_the_ack_needs_a_numbered_request(self, kind):
        with pytest.raises(APDUError):
            Peer(('Connect', kind)).connect()

    @pytest.mark.parametrize('kind', ['drop_response', 'wrong_source', 'wrong_destination', 'wrong_sequence',
                                      'wrong_apci', 'duplicate', 'response_before_ack'])
    def test_a_fault_of_the_answer_needs_an_answer(self, kind):
        with pytest.raises(APDUError):
            Peer(('Connect', kind)).connect()

    @pytest.mark.parametrize('kind', ['negative_confirmation', 'truncated', 'wrong_epoch'])
    def test_a_fault_of_the_confirmation_fits_a_control_request(self, kind):
        assert Peer(('Connect', kind)).connect()
