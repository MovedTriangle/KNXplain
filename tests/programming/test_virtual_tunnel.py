"""The socket-free MDT programming peer and the backend over it."""
import asyncio
from types import SimpleNamespace

import pytest
from xknx.telegram import IndividualAddress, apci

from knxplain.configuration import decoding
from knxplain.programming.job import check_snapshot, context_for
from programming import virtual_tunnel as virtual
from programming.job_data import SERIAL, task_archive
from programming.virtual_tunnel import VirtualProgrammingBackend, VirtualProgrammingTunnel
from simulation.system7_data import ADDRESS

# Manufacturer 0x0083, number 0x00B0, version 0x0B of the synthetic product.
TASK = bytes.fromhex('008300b00b')


@pytest.fixture(autouse=True)
def fresh_caches():
    decoding._CACHE.clear()


def context():
    return context_for(task_archive(), {}, SERIAL)


def tunnel(model=None):
    return VirtualProgrammingTunnel(model or context())


def run(coroutine):
    return asyncio.run(coroutine)


def ask(link, payload):
    async def go():
        async with link.connection(IndividualAddress(ADDRESS)):
            return await link.request(payload)
    return run(go())


def value(obj, pid):
    return apci.PropertyValueRead(object_index=obj, property_id=pid, start_index=1, count=1)


def control(obj, data):
    return apci.PropertyValueWrite(object_index=obj, property_id=5, start_index=1, count=1, data=data.ljust(10, b'\0'))


class TestTunnel:
    def test_only_an_approved_scope_gets_a_model(self):
        seen = []

        class Refusing:
            serial_number = SERIAL

            def candidate(self):
                return 'image'

            def validate_scope(self, image):
                seen.append(image)
                raise ValueError('scope')

        with pytest.raises(ValueError, match='scope'):
            VirtualProgrammingTunnel(Refusing())

        assert seen == ['image']

    def test_it_looks_like_a_connected_local_bus(self):
        link = tunnel()

        assert str(link.current_address) == '1.1.255' and link.management is link
        assert link.connection_manager.connected_since == 'local-programming-model'
        assert link.serial == bytes.fromhex(SERIAL) and link.sent == []

    def test_a_connection_opens_and_closes_the_model(self):
        link = tunnel()

        async def go():
            async with link.connection(IndividualAddress(ADDRESS)) as connection:
                return connection, link.device.connected

        assert run(go()) == (link, True) and link.device.connected is False

    def test_a_failure_closes_the_model(self):
        link = tunnel()

        async def go():
            async with link.connection(IndividualAddress(ADDRESS)):
                raise KeyError('x')

        with pytest.raises(KeyError):
            run(go())
        assert link.device.connected is False

    def test_another_address_is_refused(self):
        link = tunnel()

        async def go():
            async with link.connection(IndividualAddress('1.1.6')):
                pass

        with pytest.raises(ValueError):
            run(go())
        assert link.device.connected is False and link.sent == []


class TestRequest:
    @pytest.mark.parametrize('key,level', [(0xFFFFFFFF, 0), (0x12345678, 15)], ids=('free', 'other'))
    def test_only_the_free_key_grants_the_highest_level(self, key, level):
        link = tunnel()

        reply = ask(link, apci.AuthorizeRequest(key=key))

        assert reply.payload.level == level and str(reply.source_address) == ADDRESS
        assert [type(p) for p in link.sent] == [apci.AuthorizeRequest]

    def test_the_descriptor_is_system_7(self):
        reply = ask(tunnel(), apci.DeviceDescriptorRead(descriptor=0))

        assert (reply.payload.descriptor, reply.payload.value) == (0, 0x705)

    @pytest.mark.parametrize('pid,data', [(11, bytes.fromhex(SERIAL)), (56, b'\x00\x37')], ids=('serial', 'apdu'))
    def test_serial_number_and_capacity_of_object_0(self, pid, data):
        reply = ask(tunnel(), value(0, pid))

        payload = reply.payload
        assert (payload.object_index, payload.property_id, payload.start_index, payload.count, payload.data) == (
            0, pid, 1, 1, data)

    def test_a_memory_read_answers_from_the_model(self):
        reply = ask(tunnel(), apci.MemoryRead(address=0x100, count=2))

        assert reply.payload.data == bytes.fromhex(context().candidate()['segments'][0]['data_hex'])[:2]

    def test_a_reply_that_exceeds_the_short_frame_is_refused(self):
        assert len(ask(tunnel(), apci.MemoryRead(address=0x100, count=12)).payload.data) == 12
        with pytest.raises(ValueError):
            ask(tunnel(), apci.MemoryRead(address=0x100, count=13))

    def test_a_request_that_exceeds_the_short_frame_never_reaches_the_model(self, monkeypatch):
        link, requests = tunnel(), []
        monkeypatch.setattr(link.device, 'execute', requests.append)

        with pytest.raises(ValueError):
            run(link.request(apci.MemoryWrite(address=0x100, data=bytes(13), count=13)))

        assert requests == []

    def test_a_load_state_description_is_marked_writable(self):
        reply = ask(tunnel(), apci.PropertyDescriptionRead(object_index=3, property_id=5))

        assert reply.payload.writable is True

    def test_the_description_of_another_property_is_not_changed(self):
        link = tunnel()

        reply = ask(link, apci.PropertyDescriptionRead(object_index=3, property_id=27))

        assert reply.payload.writable is False

    @pytest.mark.parametrize('payload', [
        lambda: apci.PropertyValueWrite(object_index=3, property_id=27, data=bytes(10)),
        lambda: apci.PropertyValueWrite(object_index=3, property_id=5, data=bytes(9)),
    ], ids=('property', 'length'))
    def test_only_the_load_control_can_be_written(self, payload):
        link = tunnel()
        states = dict(link.device.states)

        with pytest.raises(ValueError) as caught:
            ask(link, payload())

        assert str(caught.value) == 'The local load control is not supported.'

        assert link.device.states == states


def load(link, data, obj=3):
    return ask(link, control(obj, data)).payload.data


class TestLoadControl:
    def test_the_load_event_reaches_the_model_and_returns_the_state(self):
        link = tunnel()

        assert load(link, b'\x04') == b'\x00' and link.device.states[3] == 0
        assert load(link, b'\x01') == b'\x02' and link.device.states[3] == 2

    def test_another_object_is_controlled_on_its_own(self):
        link = tunnel()

        load(link, b'\x04', obj=1)

        assert link.device.states[1] == 0 and link.device.states[3] == 1

    def loading(self, link):
        load(link, b'\x04')
        load(link, b'\x01')

    def test_completion_without_task_descriptor_fails_like_the_real_device(self):
        link = tunnel()
        self.loading(link)

        assert load(link, b'\x02') == b'\x03' and link.device.states[3] == 3

    def passed_to_the_model(self, link, monkeypatch):
        requests = []
        original = link.device.execute

        def execute(request):
            if request['service'] == 'MemoryWrite':
                requests.append(request)
            return original(request)

        monkeypatch.setattr(link.device, 'execute', execute)
        return requests

    def test_completion_with_the_own_descriptor_reaches_the_model(self, monkeypatch):
        link = tunnel()
        self.loading(link)
        load(link, b'\x03\x02\x00\x00\x00' + TASK)
        requests = self.passed_to_the_model(link, monkeypatch)

        load(link, b'\x02')

        assert [(r['address'], r['count'], len(r['data'])) for r in requests] == [(260, 11, 11)]

    def test_completion_with_a_foreign_descriptor_is_refused_like_on_the_device(self, monkeypatch):
        link = tunnel()
        self.loading(link)
        load(link, b'\x03\x02\x00\x00\x00' + bytes(5))
        requests = self.passed_to_the_model(link, monkeypatch)

        assert load(link, b'\x02') == b'\x03' and requests == []

    def test_the_task_descriptor_is_accepted_while_loading(self):
        link = tunnel()
        self.loading(link)

        assert load(link, b'\x03\x02\x00\x00\x00' + TASK) == b'\x02' and link.task_identity == TASK

    @pytest.mark.parametrize('obj,kept', [(3, None), (2, TASK)], ids=('application', 'other-object'))
    def test_only_unloading_the_application_forgets_the_descriptor(self, obj, kept):
        link = tunnel()
        link.task_identity = TASK

        load(link, b'\x04', obj=obj)

        assert link.task_identity == kept

    def test_another_event_keeps_the_descriptor(self):
        link = tunnel()
        self.loading(link)
        link.task_identity = TASK

        load(link, b'\x03\x00\x01\x00\x00\x16\x00\x03\x80\x00')

        assert link.task_identity == TASK

    @pytest.mark.parametrize('obj,data', [(2, b'\x03\x02\x00\x00\x00' + TASK), (3, b'\x03\x03\x00\x00\x00' + TASK)],
                             ids=('other-object', 'other-segment'))
    def test_other_events_are_no_task_descriptor(self, obj, data):
        link = tunnel()

        if obj == 2:
            load(link, b'\x04', obj=2)
            load(link, b'\x01', obj=2)
        else:
            self.loading(link)
        load(link, data, obj=obj)

        assert link.task_identity is None

    def test_another_object_completes_without_descriptor(self):
        link = tunnel()
        load(link, b'\x04', obj=1)
        load(link, b'\x01', obj=1)

        assert load(link, b'\x02', obj=1) == b'\x01'


class TestSend:
    def test_a_restart_reaches_the_model(self):
        link = tunnel()

        async def go():
            async with link.connection(IndividualAddress(ADDRESS)):
                await link.send_data(apci.Restart())
                return link.device.connected

        assert run(go()) is False and len(link.sent) == 1

    def test_a_memory_write_reaches_the_model(self, monkeypatch):
        link, requests = tunnel(), []
        monkeypatch.setattr(link.device, 'execute', requests.append)
        write = apci.MemoryWrite(address=0x100, data=b'\x55', count=1)

        run(link.send_data(write, wait_for_ack=False))

        assert link.sent == [write]
        assert [(r['service'], r['address'], r['data']) for r in requests] == [('MemoryWrite', 0x100, b'\x55')]

    def test_a_write_that_exceeds_the_short_frame_is_refused(self, monkeypatch):
        link, requests = tunnel(), []
        monkeypatch.setattr(link.device, 'execute', requests.append)

        run(link.send_data(apci.MemoryWrite(address=0x100, data=bytes(12), count=12)))
        with pytest.raises(ValueError):
            run(link.send_data(apci.MemoryWrite(address=0x100, data=bytes(13), count=13)))

        assert len(requests) == 1

    def test_other_writes_are_refused(self):
        link = tunnel()

        with pytest.raises(ValueError):
            run(link.send_data(apci.PropertyValueRead(object_index=0, property_id=11)))


class TestBackend:
    def test_it_is_a_simulated_backend_on_the_local_gateway(self):
        backend = VirtualProgrammingBackend(context())

        assert backend.simulated is True and backend.gateway == '127.0.0.1'
        assert type(backend.xknx) is VirtualProgrammingTunnel

    def test_the_identity_of_the_model(self):
        model = context()

        assert run(VirtualProgrammingBackend(model).identity(model)) == {
            'simulated': True, 'address': ADDRESS, 'serial_number': SERIAL}

    def test_another_serial_number_is_refused(self):
        backend = VirtualProgrammingBackend(context())

        with pytest.raises(ValueError):
            run(backend.identity(SimpleNamespace(serial_number='000000000000')))

    def test_reading_execution_and_readback(self):
        model = context()
        backend, journal = VirtualProgrammingBackend(model), []
        check_snapshot(model, run(backend.acquire(model)), desired=False)

        outcome = run(backend.execute(model, journal.append))

        assert outcome['success'] is True and journal
        assert (outcome['simulation_only'], outcome['hardware_verified'], outcome['written']) == (True, False, False)
        assert len(outcome['model_assumptions']) == 1 and outcome['model_assumptions'][0]
        check_snapshot(model, run(backend.acquire(model)), desired=True)

    def test_the_outcome_of_the_model_never_claims_a_device(self, monkeypatch):
        async def execute(self, context, journal):
            return {'hardware_verified': True, 'written': True}

        monkeypatch.setattr(virtual.ProgrammingBackend, 'execute', execute)
        model = context()

        outcome = run(VirtualProgrammingBackend(model).execute(model, None))

        assert outcome['hardware_verified'] is False and outcome['written'] is False

    def test_the_diagnosis_uses_the_real_read_only_path(self, monkeypatch):
        assert VirtualProgrammingBackend.diagnose is virtual.ProgrammingBackend.diagnose
