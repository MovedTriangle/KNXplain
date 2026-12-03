from fixture_data import current_archive
import asyncio
import copy
import json
from pathlib import Path

import pytest

from knxplain.downloads.engine import DownloadWorkflow
from knxplain.simulation.download import SimulatedSystemBDevice, Fault
from knxplain.simulation.adapter.simulator import SimulatorAdapter
from knxplain.downloads.partial import PartialExecution
from knxplain.simulation.partial import simulate_partial_archive

pytestmark = pytest.mark.e2e

RAW =current_archive('1.1.7')


@pytest.mark.parametrize('mode,amount', [('par',207),('grp',88),('par,grp',295)])
@pytest.mark.parametrize('transport', [False,True])
def test_partial_shared_workflow_and_retention(mode,amount,transport):
    report = asyncio.run(simulate_partial_archive(RAW,mode=mode,transport=transport,
        patches=() if mode=='grp' else ((10,42),)))
    assert report['success'],report['error']
    assert report['bytes_verified'] == amount
    assert report['baseline_freshness_proven'] and report['partial_preliminaries']['decision']=='partial'
    assert not report['written'] and not report['hardware_verified'] and not report['download_ready']
    if mode != 'par,grp': assert report['retention_checks']
    if mode != 'grp': assert len(report['partial_comparisons']) == 2
    assert not any(r['service']=='LoadEvent' and r['data'].startswith('04') and r['object_index'] in {4,5}
                   for r in report['trace'])
    if transport: assert report['channel_closed']


def test_partial_identity_mismatch_stops_before_mutations():
    report = asyncio.run(simulate_partial_archive(RAW,device_setup=lambda d:d.properties.__setitem__((4,13,1),bytes.fromhex('0064184111'))))
    assert not report['success'] and not report['mutation_attempted']
    assert not any(r['service'] in {'LoadEvent','WriteProperty','Restart'} for r in report['trace'])


@pytest.mark.parametrize('state',[0,2,3])
def test_absent_ap2_state_is_checked_and_preserved_in_partial_runtime(state):
    report=asyncio.run(simulate_partial_archive(RAW,device_setup=lambda d:d.states.__setitem__(5,state)))
    assert report['success'],report['error']
    assert report['partial_preliminaries']['ap2_state']==state
    assert not any(r['service']=='LoadEvent' and r['object_index']==5 for r in report['trace'])


def test_changed_unselected_identity_stops_before_load():
    report=asyncio.run(simulate_partial_archive(RAW,device_setup=lambda d:d.properties.__setitem__((5,13,1),bytes.fromhex('0001000101'))))
    assert not report['success'] and not report['mutation_attempted']
    assert 'outside selected application' in report['error']['message']


def test_stale_selected_payload_is_not_silently_overwritten():
    def change(d):
        base,memory=d.allocations[4]
        memory[0]^=1
        d.memory[base]=memory[0]
    report=asyncio.run(simulate_partial_archive(RAW,device_setup=change))
    assert not report['success'] and 'baseline differs' in report['error']['message']
    assert not report['mutation_attempted']


def test_partial_relocation_stops_before_payload_write():
    def move(d): d.bases[4] = 0x18000
    report=asyncio.run(simulate_partial_archive(RAW,device_setup=move))
    assert not report['success'] and 'relocated' in report['error']['message']
    assert not any(r['service'] in {'MemoryWrite','UserMemoryWrite','WriteProperty','Restart'} for r in report['trace'])
    assert report['state_uncertain']


def test_unchosen_memory_corruption_is_detected_after_download(monkeypatch):
    original=SimulatedSystemBDevice._dispatch
    def dispatch(self,r):
        data=original(self,r)
        if r['service']=='LoadEvent' and r['object_index']==4 and r['data'][0]==2:
            _,memory=self.allocations[1]
            memory[0]^=1
        return data
    # Only inject after seeding, otherwise the seed run correctly fails first.
    def enable(d): monkeypatch.setattr(SimulatedSystemBDevice,'_dispatch',dispatch)
    report=asyncio.run(simulate_partial_archive(RAW,device_setup=enable))
    assert not report['success'] and report['state_uncertain']
    assert not any(r['service']=='Restart' for r in report['trace'])


def test_partial_timeout_after_write_never_replays_or_restarts():
    report=asyncio.run(simulate_partial_archive(RAW,timeout=.03,
        faults=(Fault('MemoryWrite',1,'timeout_after_apply'),)))
    assert not report['success'] and report['state_uncertain']
    writes=[r for r in report['trace'] if r['service'] in {'MemoryWrite','UserMemoryWrite'}]
    assert len(writes)==1 and not any(r['service']=='Restart' for r in report['trace'])


def test_a_truncated_partial_plan_fails_without_sending_anything():
    context=PartialExecution(RAW,'par')
    image=context.candidate()
    adapter=SimulatorAdapter(SimulatedSystemBDevice())
    image['bound_load_plan']['operations'].pop()
    report=asyncio.run(DownloadWorkflow(image,adapter,.25,contract=context.contract(),partial_context=context).run())
    assert not report['success'] and not report['trace']


def test_partial_validation_refuses_an_arbitrary_adapter():
    context=PartialExecution(RAW,'par')
    with pytest.raises(ValueError): context.validate(context.candidate(),object(),context.contract())


@pytest.mark.parametrize('mode,patches', [
    pytest.param('grp',((0,1),),id='patches_with_grp_only'),
    pytest.param('par',((0,True),),id='bool_patch_value')])
def test_partial_execution_refuses_invalid_patches(mode,patches):
    with pytest.raises(ValueError): PartialExecution(RAW,mode,patches).candidate()


def busch_jaeger_partial_report(mode, captured):
    """Run a partial mode of 1.1.11 on the System B model, seeded from a reading with the given outside properties.

    The offline byte patch stands for the parameter change: 1.1.11 parameters cannot be built from the
    fixture reading (project calculation inputs and selectors are not captured).
    """
    from knxplain.simulation.system_b import SystemBDevice, SystemBExecution
    from knxplain.simulation.system_b_reading import SystemBReading
    from reference_evidence import archive_with_properties
    raw = archive_with_properties(current_archive('1.1.11'), captured)
    partial = PartialExecution(raw, mode, ((10, 42),))
    app, original, _ = partial.source()
    device = SystemBDevice(SystemBExecution(raw))
    SystemBReading(device, app, original)
    engine = DownloadWorkflow(partial.candidate(), SimulatorAdapter(device), .25, contract=partial.contract(),
                              partial_context=partial, capacity=device.capacity)
    return asyncio.run(engine.run())


@pytest.mark.parametrize('mode', ['par', 'par,grp'])
def test_busch_jaeger_par_job_roundtrips_in_simulation(mode):
    """A parameter change of 1.1.11 reads back with the outside properties (0, 86/52/51/85) it also writes."""
    from reference_evidence import BUSCH_JAEGER_OUTSIDE_WRITES
    report = busch_jaeger_partial_report(mode, BUSCH_JAEGER_OUTSIDE_WRITES)
    assert report['success'], report['error']
    outside = set(BUSCH_JAEGER_OUTSIDE_WRITES)
    written = {(r['object_index'], r['property_id']) for r in report['trace'] if r['service'] == 'WriteProperty'}
    read_back = {(r['object_index'], r['property_id']) for r in report['property_reads']}
    assert outside <= written and outside <= read_back


@pytest.mark.parametrize('missing,changed', [(True, False), (False, True)])
def test_a_forced_parameter_mode_refuses_outside_properties_the_reading_does_not_hold_unchanged(
        monkeypatch, missing, changed):
    """The mode offer is bypassed on purpose: the runtime must refuse by itself before any mutation."""
    from knxplain.downloads import partial
    from reference_evidence import BUSCH_JAEGER_OUTSIDE_WRITES
    monkeypatch.setattr(partial, 'writes_stay_in_selected_objects', lambda *args: True)
    captured = dict(BUSCH_JAEGER_OUTSIDE_WRITES)
    if missing:
        captured = {}
    if changed:
        captured[(0, 86)] = ('0065', 4)
    report = busch_jaeger_partial_report('par', captured)
    assert not report['success'] and not report['mutation_attempted']
    assert 'outside selected application' in report['error']['message']
