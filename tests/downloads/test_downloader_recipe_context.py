"""Independent ADM1 context vectors; replay is only an execution check."""
import asyncio
import copy
from xml.etree import ElementTree as E

import pytest

from fixture_data import fixture_path
from knxplain.downloads.plan import compile_load_plan, delay_milliseconds, progress_context
from configuration.test_download_plan import application
from simulation.test_download_core import ReplayAdapter, transcript, workflow


def inserted(engine, controls, *, position=1):
    operations = engine.image['bound_load_plan']['operations']
    operations[position:position] = [dict(operation=name, attributes=attrs) for name, attrs in controls]
    for index, op in enumerate(operations):
        op['index'] = index
    return engine


def test_delay_and_progress_vectors_accept_their_maximum_values():
    assert delay_milliseconds({'MilliSeconds': '65535'}) == 65535
    assert progress_context({'TextId': '4294967295', 'MessageRef': 'M'}) == {
        'text_id': 4294967295, 'message_ref': 'M'}


@pytest.mark.parametrize('attrs', [{}, {'MilliSeconds': '-1'}, {'MilliSeconds': '65536'},
                                  {'MilliSeconds': '1.5'}, {'MilliSeconds': 'NaN'},
                                  {'MilliSeconds': '１'}, {'MilliSeconds': '1', 'Seconds': '1'}])
def test_bad_delay_is_rejected_by_compiler_and_before_any_adapter_call(attrs):
    node = E.Element('LdCtrlDelay', attrs)
    app = application('<LoadProcedure>' + E.tostring(node, encoding='unicode') + '</LoadProcedure>')
    with pytest.raises(ValueError):
        compile_load_plan(app, {})
    adapter = ReplayAdapter()
    engine = inserted(workflow(adapter), [('LdCtrlDelay', attrs)], position=-1)
    result = asyncio.run(engine.run())
    assert not result['success'] and not adapter.requests


def test_cumulative_delay_bound_is_checked_before_connect():
    adapter = ReplayAdapter()
    engine = inserted(workflow(adapter), [('LdCtrlDelay', {'MilliSeconds': '65535'})] * 5)
    assert not asyncio.run(engine.run())['success'] and not adapter.requests


def test_context_steps_execute_without_new_adapter_services(monkeypatch):
    durations = []
    async def sleep(seconds):
        durations.append(seconds)
    monkeypatch.setattr('knxplain.downloads.engine.asyncio.sleep', sleep)
    adapter = ReplayAdapter(transcript())
    engine = inserted(workflow(adapter), [('LdCtrlProgressText', {'MessageRef': 'M', 'TextId': '17'}),
                                         ('LdCtrlDelay', {'MilliSeconds': '1250'}),
                                         ('LdCtrlDelay', {'MilliSeconds': '0'})])
    result = asyncio.run(engine.run())
    assert result['success'], result['error']
    assert result['progress_contexts'] == [{'operation_index': 1, 'message_ref': 'M', 'text_id': 17}]
    assert durations == [1.25, 0]
    assert all(r['completed'] for r in result['recipe_delays'])
    assert not adapter.pending and adapter.closed


def test_cancellation_during_recipe_delay_cleans_up_and_never_restarts(monkeypatch):
    steps = copy.deepcopy(transcript())
    async def scenario():
        entered = asyncio.Event()
        async def sleep(seconds):
            entered.set()
            await asyncio.Future()
        monkeypatch.setattr('knxplain.downloads.engine.asyncio.sleep', sleep)
        adapter = ReplayAdapter(steps)
        engine = inserted(workflow(adapter), [('LdCtrlDelay', {'MilliSeconds': '65535'})], position=-1)
        task = asyncio.create_task(engine.run())
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert adapter.closed and engine.report['state_uncertain']
        assert engine.report['recipe_delays'][0]['completed'] is False
        assert not any(r['service'] == 'Restart' for r in adapter.requests)
        assert adapter.requests[-1]['service'] == 'Disconnect'
    asyncio.run(scenario())
