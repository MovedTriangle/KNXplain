"""Full persistent journey across cEMI/TPCI, including lost write ACKs."""
import asyncio
import json

import pytest

from knxplain.simulation.transport import SimulatedCemiLink, TransportFault
from knxplain.simulation.adapter.management import ConnectedManagementAdapter
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.virtual_device import VirtualDevice, run_journey
from knxplain.simulation.adapter.virtual_download import VirtualDownloadAdapter
from knxplain.simulation.virtual_transport import VirtualCemiLink
from knxplain.simulation.adapter.virtual_cemi import VirtualCemiAdapter


@pytest.mark.parametrize('verify_mode', [False, True])
def test_cemi_journey_keeps_persistent_parameter_and_table_state(tmp_path, verify_mode):
    result = asyncio.run(run_journey(tmp_path / 'model.json', {'delay': '7'},
        table_additions=[[1, '1/1/2']], cemi=True, memory_verify_mode=verify_mode))
    assert result['success'], result['workflow']['error']
    assert result['after_hex'] == 'a50007deadbeef0123456789'
    assert result['after_table_allocations'][1] == '000209010902'
    report = result['workflow']
    assert report['transport_trace'] and report['channel_closed']
    assert len(report['synthetic_actions']) == 1
    assert report['bytes_verified'] == 32
    assert all(row['enabled'] == verify_mode for row in report['verify_mode_checks'])


def cemi_journey_with_fault(tmp_path, service, kind, occurrence):
    return asyncio.run(run_journey(tmp_path / 'model.json', {'delay': '7'}, cemi=True,
        transport_faults=[TransportFault(service, kind, occurrence)], timeout=.02))


@pytest.mark.parametrize('service,kind,occurrence', [
    ('Connect', 'negative_confirmation', 1), ('Descriptor', 'drop_ack', 1),
    ('Description', 'wrong_apci', 1), ('ReadProperty', 'wrong_epoch', 1),
    ('MemoryWrite', 'drop_ack', 1), ('MemoryWrite', 'nak', 2),
    ('MemoryRead', 'drop_response', 1), ('MemoryRead', 'wrong_sequence', 1),
    ('MemoryWrite', 'negative_confirmation', 3), ('LoadEvent', 'drop_response', 4),
    ('Connect', 'negative_confirmation', 2), ('Disconnect', 'negative_confirmation', 2),
])
def test_cemi_errors_never_succeed_or_replay_mutations(tmp_path, service, kind, occurrence):
    result = cemi_journey_with_fault(tmp_path, service, kind, occurrence)
    assert not result['success']
    report = result['workflow']
    assert report['channel_closed'] and not result['written'] and not result['restore_ready']
    assert not VirtualDevice(tmp_path / 'model.json').lease.exists()
    failing = [i for i, row in enumerate(report['trace']) if 'error' in row]
    assert failing, 'the fault leaves an error row in the trace'
    assert all(row['service'] == 'Disconnect' for row in report['trace'][min(failing)+1:])


def test_a_lost_write_ack_is_not_replayed_and_leaves_the_state_uncertain(tmp_path):
    result = cemi_journey_with_fault(tmp_path, 'MemoryWrite', 'drop_ack', 1)
    assert result['simulated_state_uncertain']
    assert VirtualDevice(tmp_path / 'model.json').raw.hex() == 'a50007deadbeef0123456789'
    assert sum(row['service'] == 'MemoryWrite' for row in result['workflow']['trace']) == 1


def test_old_offline_adapter_and_peer_still_reject_the_new_types(tmp_path):
    device = VirtualDevice(tmp_path / 'model.json')
    channel = VirtualCemiLink(device)
    with pytest.raises(ValueError): ConnectedManagementAdapter(channel)
    with pytest.raises(ValueError): SimulatedCemiLink(device)
    with pytest.raises(ValueError): VirtualCemiLink(SimulatedSystemBDevice())
    with pytest.raises(ValueError): VirtualCemiAdapter(object())


def test_cancellation_preserves_actual_partial_write_and_cleans_up(tmp_path, monkeypatch):
    original = VirtualDownloadAdapter.exchange
    async def scenario():
        entered = asyncio.Event()
        async def wait_after_write(self, request):
            response = await original(self, request)
            if request['service'] == 'MemoryWrite':
                entered.set()
                await asyncio.Future()
            return response
        monkeypatch.setattr(VirtualDownloadAdapter, 'exchange', wait_after_write)
        path = tmp_path / 'model.json'
        task = asyncio.create_task(run_journey(path, {'delay': '7'}, cemi=True))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        device = VirtualDevice(path)
        assert device.state['revision'] == 1 and device.state['load_state'] == 2
        assert not device.lease.exists() and not (tmp_path / 'model.json.operation').exists()
        reports = list((tmp_path / 'model.json.runs').glob('*/report.json'))
        report = json.loads(reports[0].read_text())
        assert report['cancelled'] and not report['success'] and report['simulated_state_uncertain']
    asyncio.run(scenario())


@pytest.mark.parametrize('service,occurrence,verify', [
    pytest.param('ReadProperty', 16, False, id='pid7'),  # first PID 7 allocation read
    pytest.param('LoadEvent', 3, False, id='allocation'),  # allocation load event (data starts 030b)
    pytest.param('WriteProperty', 1, True, id='property_echo'),  # first property write, memory verify mode on
    pytest.param('LoadEvent', 4, False, id='load_completing')])  # load-completing event (data starts 02)
def test_specific_management_failures_stop_before_further_mutations(tmp_path, service, occurrence, verify):
    from knxplain.simulation.virtual_device import VirtualFault
    fault = VirtualFault(service, 'corrupt', occurrence)
    result = asyncio.run(run_journey(tmp_path / 'failing.json', {'delay': '7'},
                                    memory_verify_mode=verify, faults=[fault]))
    assert not result['success'] and result['workflow']['error']
    trace = result['workflow']['trace']
    index = next(i for i, row in enumerate(trace) if 'error' in row)
    assert all(row['service'] == 'Disconnect' for row in trace[index+1:])
    assert not VirtualDevice(tmp_path / 'failing.json').lease.exists()
