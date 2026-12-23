"""The connected management adapter over the offline cEMI channel and the rehearsal of an archive over it."""
import asyncio

import pytest

from downloads.ids import safe_id
from knxplain.downloads.runtime import PropertyDescription
from knxplain.simulation.adapter import management
from knxplain.simulation.adapter.management import ConnectedManagementAdapter, simulate_transport_archive
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.transport import Envelope, ScriptedCemiLink, SimulatedCemiLink, TransportFault
from knxplain.transport import cemi
from knxplain.transport.apdu import APDUCapacity, APDUError, encode_request
from simulation.systemb_data import run, schneider_contract, schneider_image

CLIENT, DEVICE = 0x00F0, 0x1107
READ_56 = {'service': 'ReadProperty', 'object_index': 0, 'property_id': 56, 'start_index': 1, 'count': 1}
RAW_56 = encode_request(READ_56)
ANSWER_56 = bytes.fromhex('03d600381001000f')


def out(tpdu):
    return cemi.Frame(cemi.REQ, CLIENT, DEVICE, tpdu).encode()


def con(tpdu, negative=False, source=CLIENT, destination=DEVICE):
    return cemi.Frame(cemi.CON, source, destination, tpdu, negative).encode()


def ind(tpdu, source=DEVICE, destination=CLIENT, code=cemi.IND):
    return cemi.Frame(code, source, destination, tpdu).encode()


def ack(sequence, kind=cemi.ACK):
    return ind(cemi.control(kind, sequence))


def numbered(apdu, sequence=0):
    return cemi.connected(apdu, sequence)


def scripted(*steps, **options):
    """An adapter over a scripted channel; a step is (sent TPDU, list of reply frames)."""
    link = ScriptedCemiLink([(out(tpdu), replies) for tpdu, replies in steps])
    return ConnectedManagementAdapter(link, **options), link


def exchange(adapter, request):
    return run(adapter.exchange(request))


def read_steps(replies, sequence=0, apdu=RAW_56):
    """The request of sequence `sequence` answered with `replies`, then the client ACK of answer `sequence`."""
    return [(numbered(apdu, sequence), replies),
            (cemi.control(cemi.ACK, sequence), [con(cemi.control(cemi.ACK, sequence))])]


def good_replies(sequence=0, apdu=RAW_56, answer=ANSWER_56):
    return [con(numbered(apdu, sequence)), ack(sequence), ind(numbered(answer, sequence))]


def opened(*steps, **options):
    """A scripted adapter after a successful connect."""
    connect = cemi.control(cemi.CONNECT)
    adapter, link = scripted((connect, [con(connect)]), *steps, **options)
    exchange(adapter, {'service': 'Connect'})
    adapter.descriptions[0, 56] = PropertyDescription(0, 56, 1, 4, False, 1, 15, 15)
    return adapter, link


class TestConstruction:
    def test_the_defaults_of_the_session(self):
        adapter, link = scripted()

        assert (adapter.source, adapter.target, adapter.timeout, adapter.max_frames) == (CLIENT, DEVICE, .25, 128)
        assert adapter.capacity == APDUCapacity() and adapter.memory_verify_mode is False
        assert (adapter.epoch, adapter.tx_sequence, adapter.rx_sequence) == (0, 0, 0)
        assert adapter.last_response is None and adapter.connected is False and adapter.failed is False
        assert adapter.descriptions == {} and adapter.channel is link

    def test_given_values_are_kept(self):
        capacity = APDUCapacity(20, 21)

        adapter, _ = scripted(source='1.1.1', target='2.2.2', capacity=capacity, memory_verify_mode=True,
                              timeout=2, max_frames=10000)

        assert (adapter.source, adapter.target, adapter.timeout, adapter.max_frames) == (0x1101, 0x2202, 2, 10000)
        assert adapter.capacity is capacity and adapter.memory_verify_mode is True

    @pytest.mark.parametrize('options', [
        {'timeout': 0}, {'timeout': -1}, {'timeout': float('inf')}, {'timeout': True}, {'timeout': '1'},
        {'max_frames': 0}, {'max_frames': 10001}, {'memory_verify_mode': 1}, {'capacity': (16, 16)},
        {'source': '1.1.7'}], ids=safe_id)
    def test_an_invalid_setting_is_refused(self, options):
        with pytest.raises(APDUError):
            scripted(**dict(options))

    def test_only_an_offline_channel_is_supported(self):
        class Other(ScriptedCemiLink):
            pass

        with pytest.raises(APDUError):
            ConnectedManagementAdapter(Other())

    def test_the_simulated_link_is_an_offline_channel(self):
        link = SimulatedCemiLink(SimulatedSystemBDevice())

        assert ConnectedManagementAdapter(link).channel is link

    def test_closing_closes_the_channel(self):
        adapter, link = scripted()
        adapter.connected = True

        adapter.close()

        assert adapter.connected is False and link.closed


class TestConnect:
    def test_connect_answers_with_empty_data_and_starts_the_first_epoch(self):
        adapter, link = scripted((cemi.control(cemi.CONNECT), [con(cemi.control(cemi.CONNECT))]))

        assert exchange(adapter, {'service': 'Connect'}) == {'service': 'Connect', 'data': b''}
        assert adapter.connected and adapter.epoch == 1 and link.trace[0]['epoch'] == 1

    def test_a_reconnect_starts_the_sequences_and_descriptions_again(self):
        connect, close = cemi.control(cemi.CONNECT), cemi.control(cemi.DISCONNECT)
        adapter, _ = opened((close, [con(close)]), (connect, [con(connect)]))
        adapter.tx_sequence = adapter.rx_sequence = 5
        adapter.last_response = (4, b'ab')
        adapter.descriptions[0, 1] = 'old'

        assert exchange(adapter, {'service': 'Disconnect'}) == {'service': 'Disconnect', 'data': b''}
        assert adapter.connected is False
        exchange(adapter, {'service': 'Connect'})

        assert (adapter.tx_sequence, adapter.rx_sequence, adapter.last_response, adapter.descriptions) == (0, 0,
                                                                                                         None, {})
        assert adapter.epoch == 2

    def test_a_second_connect_is_refused(self):
        adapter, _ = opened()

        with pytest.raises(APDUError):
            exchange(adapter, {'service': 'Connect'})
        assert adapter.failed

    def test_a_request_without_session_is_refused(self):
        adapter, _ = scripted()

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    def test_a_failed_disconnect_still_ends_the_session(self):
        adapter, _ = opened((cemi.control(cemi.DISCONNECT), []), timeout=.02)

        with pytest.raises(TimeoutError):
            exchange(adapter, {'service': 'Disconnect'})

        assert adapter.connected is False and adapter.failed

    def test_a_failed_session_refuses_everything_but_disconnect(self):
        close = cemi.control(cemi.DISCONNECT)
        adapter, _ = opened((close, [con(close)]))
        adapter.failed = True

        with pytest.raises(APDUError):
            exchange(adapter, {'service': 'Identity'})
        assert exchange(adapter, {'service': 'Disconnect'})['data'] == b''


class TestExchangeFrames:
    def read(self, replies, steps=None, **options):
        adapter, link = opened(*(steps or read_steps(replies)), **options)
        return adapter, link, exchange(adapter, READ_56)

    def test_a_property_is_read_with_acknowledge_in_both_directions(self):
        adapter, link, reply = self.read(good_replies())

        assert reply == {**READ_56, 'data': b'\x00\x0f',
                         '_apdu': {'request_hex': RAW_56.hex(), 'response_hex': ANSWER_56.hex()}}
        assert adapter.tx_sequence == 1 and adapter.rx_sequence == 1
        assert adapter.last_response == (0, ANSWER_56) and link.steps == []

    def test_the_answer_may_arrive_before_the_acknowledge(self):
        replies = good_replies()

        _, _, reply = self.read([replies[0], replies[2], replies[1]])

        assert reply['data'] == b'\x00\x0f'

    @pytest.mark.parametrize('replies', [
        [con(numbered(RAW_56), source=CLIENT + 1)], [con(numbered(RAW_56), destination=DEVICE + 1)],
        [con(numbered(RAW_56), negative=True)], [con(numbered(RAW_56, 1))],
        [con(numbered(RAW_56)), con(numbered(RAW_56))],
        [ind(numbered(ANSWER_56), source=DEVICE + 1)], [ind(numbered(ANSWER_56), destination=CLIENT + 1)],
        [ind(numbered(ANSWER_56), code=cemi.REQ)],
        [ack(1)], [ack(0, cemi.NAK)], [ack(0), ack(0)],
        [ind(numbered(ANSWER_56, 1))],
    ], ids=safe_id)
    def test_a_wrong_frame_fails_the_request(self, replies):
        adapter, _ = opened((numbered(RAW_56), replies), timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)
        assert adapter.failed

    @pytest.mark.parametrize('bad', [{'code': cemi.REQ}, {'source': DEVICE + 1}], ids=['code', 'address'])
    def test_an_otherwise_fitting_acknowledge_needs_the_indication_code_and_addresses(self, bad):
        replies = [con(numbered(RAW_56)), ind(cemi.control(cemi.ACK, 0), **bad), ind(numbered(ANSWER_56))]
        adapter, _ = opened(*read_steps(replies), timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    @pytest.mark.parametrize('descriptor', ['034007', '034107b0'], ids=['length', 'apci'])
    def test_a_wrong_descriptor_response_stops_the_identity(self, descriptor):
        raw = bytes.fromhex('0300')
        adapter, link = opened(*read_steps(good_replies(apdu=raw, answer=bytes.fromhex(descriptor)), apdu=raw),
                               timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, {'service': 'Identity'})

        assert sum(entry['direction'] == 'out' for entry in link.trace) == 3

    def test_a_frame_of_another_epoch_is_refused(self):
        adapter, _ = opened((numbered(RAW_56), [Envelope(0, con(numbered(RAW_56)))]), timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    def test_a_disconnect_of_the_peer_ends_the_session(self):
        adapter, _ = opened((numbered(RAW_56), [ind(cemi.control(cemi.DISCONNECT))]))

        with pytest.raises(ConnectionError):
            exchange(adapter, READ_56)
        assert adapter.connected is False and adapter.failed

    def test_an_unexpected_response_to_a_connect_is_refused(self):
        connect = cemi.control(cemi.CONNECT)
        adapter, _ = scripted((connect, [con(connect), ind(numbered(ANSWER_56))]), timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, {'service': 'Connect'})

    def test_an_acknowledge_of_an_unnumbered_request_is_refused(self):
        connect = cemi.control(cemi.CONNECT)
        adapter, _ = scripted((connect, [con(connect), ack(0)]), timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, {'service': 'Connect'})

    def test_a_second_response_to_one_request_is_refused(self):
        steps = [(numbered(RAW_56), good_replies() + [ind(numbered(ANSWER_56, 1))]),
                 (cemi.control(cemi.ACK, 0), [con(cemi.control(cemi.ACK, 0))]),
                 (cemi.control(cemi.ACK, 1), [con(cemi.control(cemi.ACK, 1))])]
        adapter, _ = opened(*steps, timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    def test_a_repeated_response_is_acknowledged_again(self):
        steps = [(numbered(RAW_56), good_replies() + [ind(numbered(ANSWER_56))]),
                 (cemi.control(cemi.ACK, 0), [con(cemi.control(cemi.ACK, 0))]),
                 (cemi.control(cemi.ACK, 0), [con(cemi.control(cemi.ACK, 0))])]

        adapter, link, reply = self.read(None, steps=steps)

        assert reply['data'] == b'\x00\x0f' and link.steps == [] and adapter.rx_sequence == 1

    def test_a_response_with_another_content_of_the_old_sequence_is_refused(self):
        steps = [(numbered(RAW_56), good_replies() + [ind(numbered(bytes.fromhex('03d600381001000e')))]),
                 (cemi.control(cemi.ACK, 0), [con(cemi.control(cemi.ACK, 0))])]
        adapter, _ = opened(*steps, timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    def test_a_response_longer_than_the_limit_is_refused(self):
        steps = [(numbered(RAW_56), good_replies())]
        adapter, _ = opened(*steps, capacity=APDUCapacity(16, 7), timeout=.02)

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    @pytest.mark.parametrize('frames, accepted', [(3, False), (4, True)])
    def test_the_frames_of_one_request_are_limited(self, frames, accepted):
        adapter, _ = opened(*read_steps(good_replies()), max_frames=frames)

        if accepted:
            assert exchange(adapter, READ_56)['data'] == b'\x00\x0f'
        else:
            with pytest.raises(APDUError):
                exchange(adapter, READ_56)

    def test_the_sequence_of_the_request_wraps_after_15(self):
        adapter, _ = opened(*read_steps(good_replies(15), sequence=15))
        adapter.tx_sequence = adapter.rx_sequence = 15

        exchange(adapter, READ_56)

        assert (adapter.tx_sequence, adapter.rx_sequence) == (0, 0)

    def test_the_request_limit_applies_to_the_sent_bytes(self):
        adapter, _ = opened(capacity=APDUCapacity(5, 16))

        with pytest.raises(APDUError):
            exchange(adapter, READ_56)

    def test_a_memory_write_without_verify_mode_awaits_no_answer(self):
        write = {'service': 'MemoryWrite', 'address': 0x100, 'count': 1, 'data': b'\x07'}
        raw = encode_request(write)
        adapter, _ = opened((numbered(raw), [con(numbered(raw)), ack(0)]))

        reply = exchange(adapter, write)

        assert reply['data'] == b'' and reply['_apdu']['response_hex'] is None

    def test_a_memory_write_in_verify_mode_awaits_the_readback(self):
        write = {'service': 'MemoryWrite', 'address': 0x100, 'count': 1, 'data': b'\x07'}
        raw = encode_request(write)
        answer = bytes.fromhex('0241010007')
        adapter, _ = opened(*read_steps(good_replies(apdu=raw, answer=answer), apdu=raw), memory_verify_mode=True)

        assert exchange(adapter, write)['data'] == b'\x07'

    def test_an_object_type_is_read_with_two_bytes(self):
        request = {'service': 'ObjectType', 'object_index': 1}
        raw = encode_request(request)
        answer = bytes.fromhex('03d6010110010009')
        adapter, _ = opened(*read_steps(good_replies(apdu=raw, answer=answer), apdu=raw))

        assert exchange(adapter, request)['data'] == b'\x00\x09'


def simulated(**options):
    device = SimulatedSystemBDevice(**options)
    link = SimulatedCemiLink(device)
    adapter = ConnectedManagementAdapter(link, capacity=device.capacity,
                                         memory_verify_mode=device.requested_memory_verify_mode, timeout=1)
    return adapter, link, device


def session(*requests, **options):
    """Connect, run the requests and return the last answer with the adapter, link and device."""
    adapter, link, device = simulated(**options)

    async def talk():
        await adapter.exchange({'service': 'Connect'})
        reply = None
        for request in requests:
            reply = await adapter.exchange(request)
        return reply

    return run(talk()), adapter, link, device


def description(obj, pid):
    return {'service': 'Description', 'object_index': obj, 'property_id': pid}


class TestAgainstTheSimulator:
    def test_the_identity_is_the_descriptor_and_the_application_program(self):
        reply, adapter, link, _ = session({'service': 'Identity'})

        assert reply == {'service': 'Identity', 'data': bytes.fromhex('07b00064184110')}
        assert link.counts == {'Connect': 1, 'Descriptor': 1, 'Description': 2, 'ReadProperty': 4}

    def test_the_identity_finds_the_application_object_by_type(self):
        reply, _, _, _ = session({'service': 'Identity'}, object_indices={1: 2, 2: 1, 3: 4, 4: 5, 5: 3})

        assert reply['data'] == bytes.fromhex('07b00064184110')

    def test_a_description_is_remembered_for_the_width_of_the_next_read(self):
        reply, adapter, _, _ = session(description(4, 7), {
            'service': 'ReadProperty', 'object_index': 4, 'property_id': 7, 'start_index': 1, 'count': 1})

        assert reply['data'] == bytes(4)
        assert adapter.descriptions[4, 7].width == 4

    def test_a_read_without_description_has_no_width(self):
        with pytest.raises(APDUError):
            session({'service': 'ReadProperty', 'object_index': 4, 'property_id': 7, 'start_index': 1, 'count': 1})

    def test_a_restart_disconnects_the_session(self):
        reply, adapter, link, device = session({'service': 'Restart'})

        assert reply == {'service': 'Restart', 'data': b''}
        assert adapter.connected is False and not device.connected
        assert len(link.synthetic_actions) == 1

    @staticmethod
    def property_case(configure):
        """An identity read of a device with a changed description."""
        adapter, link, device = simulated()
        configure(device)

        async def talk():
            await adapter.exchange({'service': 'Connect'})
            return await adapter.exchange({'service': 'Identity'})

        return run(talk())

    @pytest.mark.parametrize('key, value', [
        ((0, 71), (2, False, 6, 255)), ((0, 71), (4, False, 257, 255)), ((0, 71), (4, False, 5, 255)),
        ((4, 13), (4, True, 1, 255)), ((4, 13), (21, True, 2, 255))], ids=safe_id)
    def test_an_identity_with_an_unexpected_property_is_refused(self, key, value):
        with pytest.raises(APDUError):
            self.property_case(lambda device: device.descriptions.update({key: value}))

    def test_an_identity_with_256_objects_at_most_is_accepted(self):
        result = self.property_case(lambda device: device.descriptions.update({(0, 71): (4, False, 256, 255)}))

        assert result['data'] == bytes.fromhex('07b00064184110')

    @pytest.mark.parametrize('types', [{4: 9}, {5: 3}], ids=safe_id)
    def test_an_ambiguous_application_object_is_refused(self, types):
        with pytest.raises(APDUError):
            self.property_case(lambda device: device.object_types.update(types))

    def test_a_long_read_is_split_at_elements_and_joined(self):
        _, adapter, link, _ = session()

        async def talk():
            await adapter.exchange(description(0, 71))
            return await adapter._property(0, 71, count=6)

        assert run(talk()) == bytes.fromhex('000000010002000900030004')
        assert link.counts['ReadProperty'] == 2


class TestSimulatedArchive:
    @pytest.fixture(autouse=True)
    def archive(self, monkeypatch):
        self.opened = []
        monkeypatch.setattr(management, 'archive_input',
                            lambda raw: self.opened.append(raw) or (schneider_image(), schneider_contract()))

    def report(self, **options):
        return run(simulate_transport_archive(b'archive', **options))

    def test_the_rehearsal_succeeds_over_the_channel(self):
        report = self.report()

        assert report['success'] is True and report['error'] is None and self.opened == [b'archive']
        assert report['format'] == 'knxplain-connected-download-simulation' and report['simulation_only'] is True
        assert report['model_configuration'] == {'object_indices': {1: 1, 2: 2, 3: 3, 4: 4, 5: 5}}
        assert report['channel_closed'] is True and report['synthetic_actions']
        assert report['transport_trace'][0]['direction'] == 'out' and len(report['limitations']) == 4
        assert report['request_deadline_seconds'] == .25 and report['memory_verify_mode'] is False

    def test_the_settings_reach_the_device_and_the_workflow(self):
        report = self.report(memory_verify_mode=True, capacity=APDUCapacity(20, 30), timeout=1,
                             object_indices={1: 2, 2: 1, 3: 3, 4: 5, 5: 4})

        assert report['success'] is True and report['memory_verify_mode'] is True
        assert report['apdu_capacity']['request_limit'] == 20 and report['request_deadline_seconds'] == 1
        assert report['model_configuration']['object_indices'][4] == 5

    @pytest.fixture
    def channels(self, monkeypatch):
        """The links and adapters that the rehearsal builds."""
        built = {'link': [], 'adapter': []}

        class Link(SimulatedCemiLink):
            def __init__(self, device, **options):
                super().__init__(device, **options)
                built['link'].append(self)

        class Adapter(ConnectedManagementAdapter):
            def __init__(self, channel, **options):
                super().__init__(channel, **options)
                built['adapter'].append(self)

        monkeypatch.setattr(management, 'SimulatedCemiLink', Link)
        monkeypatch.setattr(management, 'ConnectedManagementAdapter', Adapter)
        return built

    def test_the_timeout_reaches_the_adapter(self, channels):
        self.report(timeout=2)

        assert channels['adapter'][0].timeout == 2

    def test_a_fault_of_a_service_that_is_never_used_fails_the_rehearsal(self, channels):
        report = self.report(faults=[TransportFault('UserMemoryWrite', 'nak')])

        assert 'UserMemoryWrite' not in channels['link'][0].counts
        assert report['success'] is False and report['error']['type'] == 'APDUError'

    def test_a_fault_at_the_last_occurrence_of_its_service_is_exercised(self, channels):
        self.report()
        reads = channels['link'][0].counts['ReadProperty']

        report = self.report(faults=[TransportFault('ReadProperty', 'response_before_ack', reads)])

        assert report['success'] is True and report['error'] is None

    def test_an_exercised_fault_keeps_its_outcome(self):
        report = self.report(faults=[TransportFault('Connect', 'negative_confirmation')], timeout=.05)

        assert report['success'] is False and report['channel_closed'] is True

    def test_a_fault_that_is_never_reached_fails_the_rehearsal(self):
        report = self.report(faults=[TransportFault('Connect', 'nak', 99)])

        assert report['success'] is False and report['error'] is not None
        assert report['state_uncertain'] is True

    def test_a_fault_that_is_reached_by_its_occurrence_keeps_the_success(self):
        report = self.report(faults=[TransportFault('Connect', 'wrong_epoch', 99)])
        connects = sum(1 for entry in report['transport_trace']
                       if entry['direction'] == 'out' and entry['cemi_hex'].endswith('0080'))

        report = self.report(faults=[TransportFault('ReadProperty', 'response_before_ack', 1)])

        assert connects >= 1 and report['success'] is True and report['error'] is None
