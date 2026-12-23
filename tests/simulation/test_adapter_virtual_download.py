"""The direct download adapter of the virtual configuration device."""
import asyncio

import pytest

from configuration.conftest import refused
from knxplain.downloads.engine import SimulationError
from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter
from knxplain.simulation.virtual_device import VirtualDevice, VirtualFault
from simulation.virtual_data import device

IDENTITY = bytes.fromhex('07b0fffa000101')
READ = {'service': 'ReadProperty', 'object_index': 4, 'property_id': 7, 'start_index': 1, 'count': 1}


def exchange(adapter, *requests):
    async def run():
        return [await adapter.exchange(request) for request in requests]
    return asyncio.run(run())


def connected(tmp_path, *faults):
    adapter = VirtualDownloadAdapter(device(tmp_path), faults=faults)
    exchange(adapter, {'service': 'Connect'})
    return adapter


def event(data):
    return {'service': 'WriteProperty', 'object_index': 4, 'property_id': 5, 'start_index': 1, 'count': 1,
            'data': data}


def loading(adapter):
    exchange(adapter, event(bytes([4]) + bytes(9)), event(bytes([1]) + bytes(9)),
             event(b'\x03\x0b\x00\x00\x00\x0c' + bytes(4)))


WRITE = {'service': 'MemoryWrite', 'address': 0x2000, 'count': 1, 'data': b'\x11'}


class TestConstruction:
    def test_starts_open_without_context_or_counts(self, tmp_path):
        model = device(tmp_path)
        adapter = VirtualDownloadAdapter(model)
        assert adapter.device is model and (adapter.closed, adapter.expected_context) == (False, None)
        assert adapter.faults == () and adapter.counts == {}

    def test_only_the_virtual_device_and_its_faults_are_accepted(self, tmp_path):
        class Other(VirtualDevice):
            pass
        with pytest.raises(SimulationError):
            VirtualDownloadAdapter(Other(tmp_path / 'other.json'))
        with pytest.raises(SimulationError):
            VirtualDownloadAdapter(device(tmp_path), faults=(object(),))


class TestExchange:
    def test_connect_and_disconnect(self, tmp_path):
        adapter = VirtualDownloadAdapter(device(tmp_path))
        [answer] = exchange(adapter, {'service': 'Connect'})
        assert answer == {'service': 'Connect', 'data': b''} and adapter.device.owner is adapter
        [answer] = exchange(adapter, {'service': 'Disconnect'})
        assert answer == {'service': 'Disconnect', 'data': b''} and adapter.device.owner is None
        assert adapter.counts == {'Connect': 1, 'Disconnect': 1}

    def test_the_expected_revision_admits_the_connection(self, tmp_path):
        adapter = VirtualDownloadAdapter(device(tmp_path))
        adapter.expected_context = (adapter.device.state['epoch'], 0)
        assert exchange(adapter, {'service': 'Connect'})[0]['data'] == b''

    @pytest.mark.parametrize('epoch,revision', [(None, 1), ('f' * 32, 0)], ids=['revision', 'epoch'])
    def test_a_changed_revision_refuses_the_connection(self, tmp_path, epoch, revision):
        adapter = VirtualDownloadAdapter(device(tmp_path))
        adapter.expected_context = (epoch or adapter.device.state['epoch'], revision)
        with refused():
            exchange(adapter, {'service': 'Connect'})
        assert adapter.device.owner is None and not adapter.device.lease.exists()

    def test_local_services_go_straight_to_the_model(self, tmp_path):
        adapter = connected(tmp_path)
        [answer] = exchange(adapter, {'service': 'Identity'})
        assert answer == {'service': 'Identity', 'data': IDENTITY}

    def test_apdu_services_go_through_the_wire_format(self, tmp_path):
        adapter = connected(tmp_path)
        [answer] = exchange(adapter, READ)
        assert answer['data'] == b'\x00\x00\x20\x00' and {k: answer[k] for k in READ} == READ
        assert answer['_apdu']['request_hex'] == '03d504071001'
        assert answer['_apdu']['response_hex'] == '03d60407100100002000'

    def test_a_write_of_the_load_control_is_a_load_event(self, tmp_path):
        adapter = connected(tmp_path)
        [answer] = exchange(adapter, event(bytes([4]) + bytes(9)))
        assert answer['data'] == b'\x00' and adapter.device.calls[-1]['service'] == 'LoadEvent'
        assert adapter.device.state['load_state'] == 0

    @pytest.mark.parametrize('control,data', [(0, b''), (4, b'\x11')], ids=['silent', 'verify'])
    def test_a_memory_write_follows_the_verify_mode(self, tmp_path, control, data):
        adapter = connected(tmp_path)
        loading(adapter)
        assert adapter.expected_context is None
        adapter.device.control = control
        [answer] = exchange(adapter, WRITE)
        assert answer['data'] == data and (answer['_apdu']['response_hex'] is None) is (control == 0)
        assert adapter.expected_context == (adapter.device.state['epoch'], 1)

    def test_a_closed_adapter_answers_nothing(self, tmp_path):
        adapter = connected(tmp_path)
        adapter.close()
        assert adapter.closed and adapter.device.owner is None
        with pytest.raises(SimulationError):
            exchange(adapter, {'service': 'Connect'})


class TestFaults:
    def test_reject_stops_before_the_model(self, tmp_path):
        adapter = connected(tmp_path, VirtualFault('Identity', 'reject', 2))
        exchange(adapter, {'service': 'Identity'})
        with refused():
            exchange(adapter, {'service': 'Identity'})
        assert [c['service'] for c in adapter.device.calls] == ['Identity']
        assert exchange(adapter, {'service': 'Identity'})[0]['data'] == IDENTITY
        assert adapter.counts == {'Connect': 1, 'Identity': 3}

    def test_a_fault_of_another_service_does_nothing(self, tmp_path):
        adapter = connected(tmp_path, VirtualFault('Restart', 'reject'))
        assert exchange(adapter, {'service': 'Identity'})[0]['data'] == IDENTITY

    def test_timeout_comes_after_the_change(self, tmp_path):
        adapter = connected(tmp_path, VirtualFault('MemoryWrite', 'timeout_after_apply'))
        loading(adapter)

        async def write():
            await asyncio.wait_for(adapter.exchange(WRITE), .02)
        with pytest.raises(TimeoutError):
            asyncio.run(write())
        assert adapter.device.state['revision'] == 1

    def test_wrong_target(self, tmp_path):
        adapter = connected(tmp_path, VirtualFault('ReadProperty', 'wrong_target'))
        [answer] = exchange(adapter, READ)
        assert answer['object_index'] == 255 and answer['data'] == b'\x00\x00\x20\x00'

    def test_corrupt_flips_the_last_response_byte(self, tmp_path):
        adapter = connected(tmp_path, VirtualFault('ReadProperty', 'corrupt'))
        [answer] = exchange(adapter, READ)
        assert answer['_apdu']['response_hex'] == '03d604071001000020ff'
        assert answer['data'] == b'\x00\x00\x20\x00'

    def test_corrupt_without_a_wire_response_changes_the_data(self, tmp_path):
        adapter = connected(tmp_path, VirtualFault('Identity', 'corrupt'))
        assert exchange(adapter, {'service': 'Identity'})[0]['data'] == IDENTITY + b'!'
