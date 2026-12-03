"""Reproduce product/capture cases, with explicit limits on their authority."""
import asyncio
import hashlib
import json
from pathlib import Path

import pytest

from fixture_data import current_archive, fixture_path
from knxplain.configuration.image import build_image
from knxplain.downloads.plan import compile_load_plan
from knxplain.simulation.system7 import System7Execution
from knxplain.simulation.adapter.system7 import simulate_system7_archive
from knxplain.simulation.system_b import SystemBExecution
from knxplain.simulation.adapter.system_b import simulate_system_b
from simulation.test_download_core import ReplayAdapter, workflow
from configuration.test_download_plan import application
from downloads.test_download_resources import setup_resources, build_resources

pytestmark = pytest.mark.e2e

MATRIX =json.loads((Path(__file__).parents[1] / 'fixtures/downloader/cases.json').read_text())


@pytest.mark.parametrize('case', MATRIX['cases'], ids=lambda c: c['manufacturer'])
def test_fixture_case_has_reviewable_identity_resources_order_and_result(case):
    source = 'archives/download-compiler-v5/' + case['fixture'] + '.zip'
    raw = fixture_path(source).read_bytes()
    manifest = json.loads(fixture_path('manifest.json').read_text())
    assert hashlib.sha256(raw).hexdigest() == next(r['sha256'] for r in manifest['files'] if r['source'] == source)
    cls = System7Execution if case['mask'] == '0x0705' else SystemBExecution
    raw = current_archive(case['fixture'])
    context = cls(raw)
    app, original = context.source()
    assert app.id == case['application'] and original['source_snapshot']['mask'] == case['mask']
    parameters = case['parameters']
    if case['change_blocker']:
        with pytest.raises(ValueError, match=case['change_blocker']):
            build_image(app, original['source_snapshot'], parameters, address=case['fixture'],
                        product_sha256=original['product_sha256'])
        parameters = {}
    candidate = cls(raw, tuple(sorted(parameters.items()))).candidate()
    plan = candidate['bound_load_plan']
    assert plan['instruction_graph_complete'] and plan['resource_binding_complete'] and not plan['blockers']
    assert [(t['address'], t['size']) for t in plan['absolute_transfers']] == [tuple(r) for r in case['absolute_ranges']]
    assert sorted((s['object_index'], s['size']) for s in candidate['download_resources']['relative_segments']) == [
        tuple(r) for r in case['relative_extents']]
    for name, key in [('LdCtrlLoad', 'load_order'), ('LdCtrlLoadCompleted', 'completion_order')]:
        assert [int(o['attributes']['LsmIdx']) for o in plan['operations'] if o['operation'] == name] == case[key]
    simulate = simulate_system7_archive if cls is System7Execution else simulate_system_b
    report = asyncio.run(simulate(raw, parameters=parameters, cemi=True))
    assert report['success'], report['error']
    assert report['bytes_verified'] == case['payload_bytes']
    assert report['simulation_only'] and report['hardware_verified'] is False and report['written'] is False
    assert not candidate['download_ready'] and not plan['executable']


def test_recognized_but_unimplemented_controls_are_not_silently_executed():
    app = application('<LoadProcedure><LdCtrlClearLCFilterTable/></LoadProcedure>')
    assert compile_load_plan(app, {})['instruction_graph_complete']
    adapter = ReplayAdapter()
    engine = workflow(adapter)
    operations = engine.image['bound_load_plan']['operations']
    operations.insert(-1, {'operation': 'LdCtrlClearLCFilterTable', 'attributes': {}})
    for index, op in enumerate(operations):
        op['index'] = index
    result = asyncio.run(engine.run())
    assert not result['success'] and not adapter.requests




def test_conflicting_table_resources_are_reported_as_a_blocker():
    app, image = setup_resources()
    image['segments'] = [{'id': 'conflict', 'kind': 'relative', 'object_index': 3, 'offset': 0,
                          'size': 6, 'data_hex': '000200000000'}]
    assert 'table_memory_property_conflict' in {b['code'] for b in build_resources(app, image)['blockers']}


def test_an_unsupported_mask_is_refused_without_any_request():
    adapter = ReplayAdapter()
    engine = workflow(adapter)
    engine.image['source_snapshot']['mask'] = '0x0910'
    result = asyncio.run(engine.run())
    assert not result['success'] and not adapter.requests
