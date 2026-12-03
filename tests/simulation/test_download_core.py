"""Adapter-boundary tests; synthetic transcripts are no hardware evidence.

The transcript source is the existing independent device model. Replay exposes
only exchange/close, with no model memory, state, counters or configuration.
"""
from fixture_data import current_archive_path
import asyncio
import copy
from collections import deque
from functools import lru_cache
from pathlib import Path

import pytest

from knxplain.downloads.engine import DownloadWorkflow, SimulationError
from knxplain.downloads.plan import compile_load_plan
from knxplain.simulation.download import SimulatedSystemBDevice, simulation_input
from knxplain.simulation.adapter.simulator import SimulatorAdapter, _Rehearsal

ARCHIVE = current_archive_path('1.1.7')


def workflow(adapter, *, enabled=False, image=None, timeout=.05):
    source, contract = simulation_input(ARCHIVE.read_bytes())
    return DownloadWorkflow(source if image is None else image, adapter, timeout,
                            contract=contract, memory_verify_mode=enabled)


@lru_cache(maxsize=2)
def transcript(enabled=False):
    class Recorder:
        def __init__(self):
            self.adapter = SimulatorAdapter(SimulatedSystemBDevice(memory_verify_mode=enabled))
            self.steps = []

        async def exchange(self, request):
            response = await self.adapter.exchange(request)
            self.steps.append(copy.deepcopy((request, response)))
            return response

        def close(self):
            self.adapter.close()

    recorder = Recorder()
    result = asyncio.run(workflow(recorder, enabled=enabled).run())
    assert result['success'], result['error']
    return recorder.steps


class ReplayAdapter:
    __slots__ = ('pending', 'requests', 'closed', 'handler')

    def __init__(self, steps=(), handler=None):
        self.pending = deque(copy.deepcopy(steps))
        self.requests = []
        self.closed = False
        self.handler = handler

    async def exchange(self, request):
        self.requests.append(copy.deepcopy(request))
        # Cleanup is allowed at any failure point, independently of the rest
        # of the successful transcript. No device state is needed to release.
        if request['service'] == 'Disconnect':
            response = {**request, 'data': b''}
            if self.pending and self.pending[0][0] == request:
                self.pending.popleft()
        else:
            expected, response = self.pending.popleft()
            assert request == expected
        if self.handler:
            return await self.handler(request, response)
        return response

    def close(self):
        self.closed = True


@pytest.mark.parametrize('enabled', [False, True])
def test_complete_workflow_over_adapter_without_model_internals(enabled):
    adapter = ReplayAdapter(transcript(enabled))
    result = asyncio.run(workflow(adapter, enabled=enabled).run())
    assert result['success'], result['error']
    assert not adapter.pending and adapter.closed
    assert result['completed_operations'] == list(range(39))
    assert result['bytes_verified'] == 295
    assert all(p['source'] == 'device_read' for p in result['read_image_properties'])
    assert not result['spec_conformant'] and not result['written']
    assert not result['download_ready'] and not result['restore_ready']
    assert 'model_configuration' not in result and 'simulated_requests' not in result
    assert all(c['enabled'] == enabled for c in result['verify_mode_checks'])


def test_simulator_facade_reports_a_simulation_with_one_restart():
    image, contract = simulation_input(ARCHIVE.read_bytes())
    engine = _Rehearsal(image, SimulatedSystemBDevice(), .1, contract=contract)
    result = asyncio.run(engine.run())
    assert result['success']
    assert result['simulation_only'] and result['simulated_requests'] == len(result['trace'])
    assert sum(t['service'] == 'RestartModel' for t in result['trace']) == 1


def test_bad_mcb_recipe_precedes_all_adapter_activity():
    adapter = ReplayAdapter()
    image, _ = simulation_input(ARCHIVE.read_bytes())
    op = next(op for op in image['bound_load_plan']['operations']
              if op['operation'] == 'LdCtrlWriteProp' and op['attributes'].get('PropId') == '27')
    op['inline_data_hex'] = '00' * 9
    result = asyncio.run(workflow(adapter, image=image).run())
    assert not result['success'] and 'MCB-Rezeptpuffers' in result['error']['message']
    assert not adapter.requests and not adapter.closed


@pytest.mark.parametrize('mutation', ['late_event', 'late_property', 'late_binding',
                                    'missing_restart', 'indices', 'budget'])
def test_full_offline_preflight_rejects_late_bad_input_without_connection(mutation):
    from knxplain.transport.apdu import APDUCapacity
    image, _ = simulation_input(ARCHIVE.read_bytes())
    ops = image['bound_load_plan']['operations']
    if mutation == 'late_event': ops[33]['load_event']['data_hex'] = '00' * 10
    elif mutation == 'late_property': ops[28]['prepared_data_hex'] = '00'
    elif mutation == 'late_binding': ops[26]['image_bindings'][0]['data_hex'] = '00'
    elif mutation == 'missing_restart': ops.pop()
    elif mutation == 'indices': ops[-1]['index'] = 999
    adapter = ReplayAdapter()
    engine = workflow(adapter, image=image)
    if mutation == 'budget': engine.capacity = APDUCapacity(15, 16)
    result = asyncio.run(engine.run())
    assert not result['success'] and result['error']
    assert not adapter.requests and not adapter.closed


@pytest.mark.parametrize('kind', ['timeout_after_apply', 'disconnect', 'negative',
                                 'wrong_request_apdu', 'wrong_response_apdu', 'wrong_target'])
def test_adapter_write_failures_stop_and_release_without_replay(kind):
    hit = False

    async def fail(request, response):
        nonlocal hit
        if request['service'] == 'UserMemoryWrite' and not hit:
            hit = True
            if kind == 'timeout_after_apply': await asyncio.Future()
            if kind == 'disconnect': raise ConnectionError('Connection lost after applying write')
            if kind == 'negative': raise ValueError('Negative response')
            if kind == 'wrong_request_apdu': response['_apdu']['request_hex'] = '0000'
            if kind == 'wrong_response_apdu': response['_apdu']['response_hex'] = '0000'
            if kind == 'wrong_target': response['address'] += 1
        return response

    adapter = ReplayAdapter(transcript(), fail)
    result = asyncio.run(workflow(adapter, timeout=.01).run())
    assert hit and not result['success'] and result['error']
    assert result['mutation_attempted'] and result['state_uncertain']
    assert adapter.closed and adapter.requests[-1]['service'] == 'Disconnect'
    assert sum(r['service'] == 'UserMemoryWrite' for r in adapter.requests) == 1
    assert not any(r['service'] == 'Restart' for r in adapter.requests)


def test_description_payload_target_checked_before_load():
    async def corrupt(request, response):
        if request['service'] == 'Description':
            packet = bytes.fromhex(response['_apdu']['response_hex'])
            response['_apdu']['response_hex'] = (packet[:2] + b'\xff' + packet[3:]).hex()
        return response

    adapter = ReplayAdapter(transcript(), corrupt)
    result = asyncio.run(workflow(adapter).run())
    assert not result['success'] and 'Description object mismatch' in result['error']['message']
    assert not result['mutation_attempted'] and adapter.closed


def test_lost_connect_response_still_cleans_up():
    async def lose(request, response):
        if request['service'] == 'Connect': await asyncio.Future()
        return response

    adapter = ReplayAdapter(transcript(), lose)
    result = asyncio.run(workflow(adapter, timeout=.01).run())
    assert result['error']['type'] == 'TimeoutError' and adapter.closed
    assert [r['service'] for r in adapter.requests] == ['Connect', 'Disconnect']


@pytest.mark.parametrize('phase', ['write', 'cleanup'])
def test_cancellation_propagates_and_releases_local_adapter(phase):
    async def scenario():
        entered = asyncio.Event()

        async def block(request, response):
            target = 'UserMemoryWrite' if phase == 'write' else 'Disconnect'
            if request['service'] == target:
                entered.set()
                await asyncio.Future()
            return response

        adapter = ReplayAdapter(transcript(), block)
        engine = workflow(adapter, timeout=1)
        task = asyncio.create_task(engine.run())
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert adapter.closed and not engine.report['success']
        assert engine.report['state_uncertain']
        assert adapter.requests[-1]['service'] == 'Disconnect'

    # Cache must be populated before entering this test's event loop.
    transcript()
    asyncio.run(scenario())


@pytest.mark.parametrize('phase', ['disconnect', 'close'])
def test_cleanup_errors_prevent_success(phase):
    async def fail(request, response):
        if request['service'] == 'Disconnect': raise TimeoutError('Disconnect uncertain')
        return response

    class BrokenClose(ReplayAdapter):
        def close(self):
            super().close()
            raise OSError('Local close failed')

    adapter = ReplayAdapter(transcript(), fail) if phase == 'disconnect' else BrokenClose(transcript())
    result = asyncio.run(workflow(adapter).run())
    assert not result['success'] and result['cleanup_error']
    assert result['state_uncertain'] and adapter.closed


def test_execution_is_single_use_and_cannot_blindly_replay_writes():
    adapter = ReplayAdapter(transcript())
    engine = workflow(adapter)
    assert asyncio.run(engine.run())['success']
    before = len(adapter.requests)
    with pytest.raises(SimulationError, match='single-use'): asyncio.run(engine.run())
    assert len(adapter.requests) == before


@pytest.mark.parametrize('controls,code', [
    ('<LdCtrlUnknown/>', 'unsupported_load_control'),
    ('<choose ParamRefId="missing"><when test="1"><LdCtrlRestart/></when></choose>', 'unknown_load_selector'),
])
def test_unknown_operation_and_missing_selector_have_concrete_compiler_blockers(controls, code):
    from configuration.test_download_plan import application
    plan = compile_load_plan(application('<LoadProcedure>' + controls + '</LoadProcedure>'), {})
    assert not plan['instruction_graph_complete'] and code in {b['code'] for b in plan['blockers']}


# Test for downloads.selection module (moved from e2e test_partial_execution)
_ID = {'manufacturer': 100, 'number': 6209, 'version': 16}

@pytest.mark.parametrize('expected,state,empty,decision', [
    (None, 0, False, 'partial'),
    (None, 1, False, 'partial'),
    (None, 2, True, 'partial'),
    (None, 3, False, 'blocked'),
    (_ID, 0, False, 'blocked'),
    (_ID, 1, False, 'partial'),
    (_ID, 5, False, 'blocked'),
])
def test_ap2_status_branches_from_saved_ets_cil(expected, state, empty, decision):
    from knxplain.downloads.selection import evaluate_preliminaries
    observed = {
        'mask_compatible': True,
        'ap1_state': 1,
        'ap1': _ID,
        'ap2_state': state,
        'ap2': {'manufacturer': 0, 'number': 0, 'version': 0} if empty else _ID,
    }
    result = evaluate_preliminaries(mode='par', expected_ap1=_ID, context={'expected_ap2': expected}, observed=observed)
    assert result['decision'] == decision
