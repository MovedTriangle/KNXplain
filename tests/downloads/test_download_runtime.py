from fixture_data import current_archive_path
import asyncio
import copy
import itertools
from pathlib import Path
from types import SimpleNamespace

import pytest

from knxplain.transport.apdu import APDUError
from knxplain.downloads.runtime import PropertyDescription, WaitPolicy
from knxplain.simulation import download as device_module
from knxplain.simulation.download import SimulatedSystemBDevice, simulation_input
from knxplain.simulation.adapter.simulator import _Rehearsal, simulate_archive

ARCHIVE = current_archive_path('1.1.7')


def run(**kwargs):
    return asyncio.run(simulate_archive(ARCHIVE.read_bytes(), **kwargs))


def rehearsal(device, **kwargs):
    image, contract = simulation_input(ARCHIVE.read_bytes())
    return _Rehearsal(image, device, .1, contract=contract, **kwargs)


def test_profile_lsm_and_property_mapping_uses_source_stamp_type():
    _, contract = simulation_input(ARCHIVE.read_bytes())
    assert contract['types'] == {1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
    assert contract['properties'][4, 7] == {'pdt': 9, 'width': 4}
    assert contract['properties'][4, 13] == {'pdt': 21, 'width': 5}
    assert all(contract['properties'][ref, 27] == {'pdt': 24, 'width': 8} for ref in (1, 2, 3, 4))
    assert contract['mcb_crc_owner'] == 'device_on_loaded'


def test_runtime_types_resolve_permuted_objects_and_all_data_roundtrips():
    permutation = {1: 5, 2: 4, 3: 3, 4: 2, 5: 1}
    r = run(object_indices=permutation)
    assert r['success'], r['error']
    assert r['bytes_verified'] == 295 and r['completed_operations'] == list(range(39))
    assert len(r['runtime_objects']) == 2
    assert all(entry['mapping'] == permutation for entry in r['runtime_objects'])
    assert any(t['service'] == 'LoadEvent' and t['object_index'] == 2 and t['operation_index'] == 8 for t in r['trace'])
    assert any(p['object_index'] == 2 and p['property_id'] == 13 and p['pdt'] == 21 for p in r['property_descriptions'])
    assert not r['written'] and not r['restore_ready']


@pytest.mark.parametrize('mutation', ['missing', 'ambiguous', 'wrong_type', 'missing_description', 'wrong_pdt',
                                    'variable_pdt', 'read_only', 'protected_write', 'protected_read', 'capacity'])
def test_bad_runtime_metadata_fails_before_any_load_event(mutation):
    d = SimulatedSystemBDevice()
    if mutation == 'missing': d.object_types[4] = 200
    elif mutation == 'ambiguous': d.object_types[0] = 3
    elif mutation == 'wrong_type': d.object_types[3] = 3
    elif mutation == 'missing_description': d.descriptions.pop((4, 7))
    elif mutation == 'wrong_pdt': d.descriptions[4, 7] = (20, False, 1, 255)
    elif mutation == 'variable_pdt': d.descriptions[4, 7] = (16, False, 1, 255)
    elif mutation == 'read_only': d.descriptions[4, 13] = (21, False, 1, 255)
    elif mutation == 'protected_write': d.descriptions[4, 13] = (21, True, 1, 240)
    elif mutation == 'protected_read': d.descriptions[4, 7] = (9, False, 1, 15)
    else: d.descriptions[4, 27] = (26, True, 7, 255)
    r = asyncio.run(rehearsal(d).run())
    assert not r['success'] and r['error']
    assert not any(t['service'] == 'LoadEvent' for t in r['trace'])
    assert not r['simulated_mutation_attempted']
    assert not d.connected


@pytest.fixture
def ticking_clock(monkeypatch):
    """The transition clock of the simulated device advances one tick per reading: a transition lasts a fixed number of polls."""
    ticks = itertools.count()
    monkeypatch.setattr(device_module, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))


@pytest.mark.usefixtures('ticking_clock')
@pytest.mark.parametrize('delay', [2, 5])
def test_intermediate_states_are_polled_without_repeating_events(delay):
    r = run(transition_delay=delay)
    assert r['success'], r['error']
    assert len(r['state_waits']) == 19
    assert all(s['completed'] for s in r['state_waits'])
    assert any(s['observed'][0] == '04' and s['observed'][-1] == '00' for s in r['state_waits'])
    assert any(s['observed'][0] == '05' and s['observed'][-1] == '01' for s in r['state_waits'])
    assert sum(t['service'] == 'LoadEvent' for t in r['trace']) == 19


@pytest.mark.parametrize('policy,error', [(WaitPolicy(.01, .001, 100), 'TimeoutError'),
                                        (WaitPolicy(1, .001, 2), 'SimulationError')])
def test_stuck_transition_has_one_bounded_wait_and_no_write_replay(policy, error):
    r = run(stuck_transitions=True, wait_policy=policy)
    assert not r['success'] and r['error']['type'] == error
    assert sum(t['service'] == 'LoadEvent' for t in r['trace']) == 1
    assert not r['state_waits'][0]['completed']
    assert r['simulated_state_uncertain'] and not r['rollback_guaranteed']
    assert not any(t['service'] == 'RestartModel' for t in r['trace'])


def test_wait_deadline_includes_slow_read_and_cancel_disconnects(monkeypatch):
    original = SimulatedSystemBDevice.exchange
    async def exchange(self, message):
        if self.pending and message['service'] == 'ReadProperty' and message.get('property_id') == 5:
            await asyncio.Future()
        return await original(self, message)
    monkeypatch.setattr(SimulatedSystemBDevice, 'exchange', exchange)
    d = SimulatedSystemBDevice(stuck_transitions=True)
    r = asyncio.run(rehearsal(d, wait_policy=WaitPolicy(.01, .001, 100)).run())
    assert r['error']['type'] == 'TimeoutError' and not d.connected
    assert sum(t['service'] == 'LoadEvent' for t in r['trace']) == 1


def test_cancellation_during_state_wait_disconnects_and_propagates():
    async def scenario():
        d = SimulatedSystemBDevice(stuck_transitions=True)
        engine = rehearsal(d, wait_policy=WaitPolicy(1, .001, 1000))
        task = asyncio.create_task(engine.run())
        async with asyncio.timeout(1):
            while not engine.report['state_waits']: await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert not d.connected and engine.report['simulated_state_uncertain']
    asyncio.run(scenario())


@pytest.mark.parametrize('kwargs', [{'timeout': 0}, {'interval': 0}, {'timeout': float('nan')},
                                   {'timeout': float('inf')}, {'max_polls': 0}, {'max_polls': True}])
def test_invalid_wait_policy_rejected(kwargs):
    with pytest.raises(APDUError): WaitPolicy(**kwargs)


@pytest.mark.parametrize('pdt,width', [(0, 1), (1, 1), (3, 2), (4, 2), (5, 2), (9, 4), (10, 4), (11, 8), (15, 8), (21, 5),
                                       (26, 10), (52, 2)])
def test_property_width_comes_from_supported_pdt(pdt, width):
    d = PropertyDescription(4, 27, 1, pdt, True, 8, 15, 15)
    assert d.width == width


def test_a_variable_length_pdt_has_no_property_width():
    with pytest.raises(ValueError):
        PropertyDescription(4, 99, 1, 16, False, 1, 15, 15).width


def test_server_independently_enforces_write_width_and_access():
    d = SimulatedSystemBDevice()
    write = {'service': 'WriteProperty', 'object_index': 4, 'property_id': 13, 'start_index': 1, 'count': 1}

    async def scenario():
        await d.exchange({'service': 'Connect'})
        d.states[4] = 2
        with pytest.raises(ValueError, match='width'):
            await d.exchange({**write, 'data': b'x'})
        d.descriptions[4, 13] = (21, False, 1, 255)
        with pytest.raises(ValueError, match='writable'):
            await d.exchange({**write, 'data': bytes(5)})
    asyncio.run(scenario())


def test_metadata_rechecked_after_model_reconnect(monkeypatch):
    original = SimulatedSystemBDevice._dispatch
    def dispatch(self, message):
        if message['service'] == 'RestartModel':
            self.descriptions[4, 13] = (21, False, 1, 255)
        return original(self, message)
    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', dispatch)
    r = run()
    assert not r['success'] and r['error']['operation_index'] == 38
    assert r['simulated_state_uncertain']


def application_load_control(nodes):
    return next(n for n in nodes if n.get('Name') == 'ApplicationLoadControl')


def unmap_the_load_controls(nodes):
    next(n for n in nodes if n.get('Name') == 'PropertyMappedLsms').set('Value', '0')


def hide_the_application_load_control(nodes):
    application_load_control(nodes).set('Access', 'local2')


def duplicate_the_application_load_control(nodes):
    control = application_load_control(nodes)
    next(n for n in nodes if control in list(n)).append(copy.deepcopy(control))


def widen_the_application_load_control(nodes):
    next(n for n in application_load_control(nodes) if n.tag.endswith('ResourceType')).set('Length', '9')


def generic_pdt_of_object_4_property(property_id):
    def mutate(nodes):
        obj = next(n for n in nodes if n.tag.endswith('InterfaceObject') and n.get('Index') == '4')
        next(n for n in obj if n.get('PropertyID') == property_id).set('PropertyDataType', 'PDT_GENERIC_10')
    return mutate


@pytest.mark.parametrize('mutate', [
    unmap_the_load_controls, hide_the_application_load_control, duplicate_the_application_load_control,
    widen_the_application_load_control, generic_pdt_of_object_4_property('27'), generic_pdt_of_object_4_property('7')],
    ids=['mapping', 'missing_control', 'duplicate_control', 'control_width', 'stamp_pdt', 'pointer_pdt'])
def test_profile_contract_rejects_unverified_resource_mapping(mutate):
    import io
    import zipfile
    from knxplain.products.application import Application
    from knxplain.downloads.runtime import profile_contract
    image, _ = simulation_input(ARCHIVE.read_bytes())
    with zipfile.ZipFile(ARCHIVE) as outer:
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            app = Application.from_archive(product, image['application'])
    mutate(list(app.mask_definition.iter()))
    with pytest.raises(APDUError): profile_contract(app, image)


def test_error_state_stops_without_polling_other_states(monkeypatch):
    original = SimulatedSystemBDevice._dispatch
    def dispatch(self, message):
        data = original(self, message)
        return b'\x03' if message['service'] == 'LoadEvent' else data
    monkeypatch.setattr(SimulatedSystemBDevice, '_dispatch', dispatch)
    r = run()
    assert not r['success'] and r['error']['operation_index'] == 1
    assert r['state_waits'][0]['observed'] == ['03']
    assert sum(t['service'] == 'LoadEvent' for t in r['trace']) == 1
