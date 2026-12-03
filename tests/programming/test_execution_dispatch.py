"""Offline execution is chosen by the management model through one registry; real execution stays 0705 only.

Synthetic products (family_archives); no hardware evidence and no bus access.
"""
import pytest

from family_archives import SYSTEM_B_PROCEDURE, archive, ets_written, m112, offline_job, property_system_b
from family_products import PROGRAM

SIMULATION_MASKS = ['0x0010', '0x0011', '0x0012', '0x0013', '0x0020', '0x0021', '0x0025', '0x0300', '0x0700', '0x0701', '0x0705',
                    '0x07B0', '0x1011', '0x1012', '0x1013', '0x17B0', '0x2705', '0x27B0', '0x5705', '0x57B0']


@pytest.mark.parametrize('model,real,expected', [
    ('BimM112', False, 'OfflineSystem7Execution'), ('SystemB', False, 'OfflineSystemBExecution'),
    ('BimM112', True, 'RealSystem7Execution'), ('SystemB', True, 'RealSystemBExecution'),
    ('Bcu1', False, 'OfflineSystem1Execution'), ('PropertyBased', False, 'OfflineSystem300Execution'),
    ('Router', False, 'OfflineCouplerExecution')])
def test_registry_selects_the_execution_of_the_management_model(model, real, expected):
    from knxplain.programming.execution_registry import execution_for
    assert execution_for(model, real=real).__name__ == expected


@pytest.mark.parametrize('model', ['Bcu1', 'PropertyBased', 'Router'])
def test_a_model_with_offline_execution_only_has_no_real_execution(model):
    from knxplain.programming.execution_registry import execution_for
    with pytest.raises(ValueError, match='keine reale Ausführung'):
        execution_for(model, real=True)


@pytest.mark.parametrize('real', [False, True], ids=['offline', 'real'])
@pytest.mark.parametrize('model', ['None', ''])
def test_a_model_without_execution_is_refused_and_never_run_as_system_b(model, real):
    from knxplain.programming.execution_registry import execution_for
    with pytest.raises(ValueError, match='kein eigenes Ausführungsmodell'):
        execution_for(model, real=real)


def test_simulation_profiles_are_the_offline_download_masks_with_a_registered_model():
    from knxplain.programming.execution_registry import simulation_profiles
    assert simulation_profiles() == SIMULATION_MASKS


@pytest.mark.parametrize('mask', ['MV-0700', 'MV-0701', 'MV-5705'])
def test_memory_controlled_system7_masks_run_offline_with_their_own_identity(mask):
    context, report = offline_job(archive(*m112(mask)))
    assert type(context).__name__ == 'OfflineSystem7Execution'
    assert report['simulation_only'] and not report['hardware_verified']
    assert any(r['service'] == 'MemoryWrite' and r['address'] == 260 for r in report['trace'])
    assert not any(r['service'] == 'LoadEvent' for r in report['trace'])
    identities = {r['response_hex'] for r in report['trace'] if r['service'] == 'Identity'}
    assert identities == {mask[3:].lower() + PROGRAM.hex()}


@pytest.mark.parametrize('mask', ['MV-0705', 'MV-0701'])
def test_the_system7_candidate_keeps_the_table_configuration_of_the_archive(mask):
    from knxplain.programming.offline import OfflineSystem7Execution
    links = [[4, '1/1/1'], [8, '1/1/1']]
    raw = archive(*m112(mask, com_objects=range(1, 9)), table_configuration={'links': links, 'flags': {}})
    context = OfflineSystem7Execution(raw)
    assert context.candidate()['tables']['links'] == links


def test_a_real_0705_job_with_a_reproducible_link_draft_passes_the_scope_check(monkeypatch):
    """The candidate carries the table configuration; the real scope check rebuilds and accepts the tables."""
    from knxplain.programming import execution_policy
    from knxplain.programming.job import context_for
    monkeypatch.setattr(execution_policy, 'require_hardware_evidence', lambda app, **_: None)
    links = [[4, '1/1/1'], [8, '1/1/1']]
    raw = archive(*ets_written(*m112('MV-0705', com_objects=range(1, 9))),
                  table_configuration={'links': links, 'flags': {}})
    ctx = context_for(raw, {}, '00010203abcd', simulated=False)
    assert ctx.candidate()['tables']['links'] == links


def test_a_real_0705_job_whose_rebuild_rewrites_untouched_objects_is_refused(monkeypatch):
    """The synthetic peer holds object descriptors that ETS never writes: even without changes the rebuild would
    rewrite untouched objects, so the real scope check refuses the job."""
    from knxplain.programming import execution_policy
    from knxplain.programming.job import context_for
    monkeypatch.setattr(execution_policy, 'require_hardware_evidence', lambda app, **_: None)
    raw = archive(*m112('MV-0705', com_objects=range(1, 9)),
                  table_configuration={'links': [[4, '1/1/1'], [8, '1/1/1']], 'flags': {}})
    with pytest.raises(ValueError, match='byte-genau'):
        context_for(raw, {}, '00010203abcd', simulated=False)


@pytest.mark.parametrize('service', ['LoadEvent', 'WriteProperty'])
def test_a_pid5_load_event_is_refused_on_memory_load_controls(service):
    from knxplain.simulation.system7 import System7Device, System7Execution
    device = System7Device(System7Execution(archive(*m112('MV-0701'))))
    device.execute({'service': 'Connect'})
    with pytest.raises(ValueError, match='Speicher-Ladesteuerung'):
        device.execute({'service': service, 'object_index': 3, 'property_id': 5, 'start_index': 1, 'count': 1,
                        'data': bytes([4]) + bytes(9)})
    assert device.states[3] == 1


def test_property_controlled_system7_mask_runs_offline_with_load_events():
    context, report = offline_job(archive(*m112('MV-2705')))
    assert type(context).__name__ == 'OfflineSystem7Execution'
    assert {r['object_index'] for r in report['trace'] if r['service'] == 'LoadEvent'} == {1, 2, 3}
    assert not any(r['service'] == 'MemoryWrite' and r['address'] == 260 for r in report['trace'])


@pytest.mark.parametrize('mask,procedure', [('MV-17B0', SYSTEM_B_PROCEDURE), ('MV-27B0', ''), ('MV-57B0', '')],
                         ids=['17B0-product-procedure', '27B0-mask-procedure', '57B0-mask-procedure'])
def test_system_b_sister_masks_run_offline(mask, procedure):
    context, report = offline_job(archive(*property_system_b(mask, procedure)))
    assert type(context).__name__ == 'OfflineSystemBExecution'
    assert report['simulation_only'] and not report['hardware_verified']


def test_a_mask_procedure_property_write_without_elements_is_a_blocker_not_a_crash():
    """Without a captured GroupAcknowledgeTable the 17B0 PID 53 write keeps Count 0; with one it takes the bitfield
    size (SB:1369)."""
    from family_products import capture
    from knxplain.configuration.image import build_image
    app, peer = property_system_b('MV-17B0', procedure='')
    snapshot = capture(app, peer)
    codes = lambda s: {b['code'] for b in build_image(app, s, {}, address='1.1.1', product_sha256='a' * 64)
                       ['bound_load_plan']['blockers']}
    assert 'property_write_without_elements' not in codes(snapshot)
    del snapshot['tables']['acknowledge_hex']
    assert 'property_write_without_elements' in codes(snapshot)


@pytest.mark.parametrize('mask,family', [('MV-0701', m112), ('MV-2705', m112), ('MV-17B0', property_system_b)])
def test_real_execution_of_a_sister_mask_stays_refused(mask, family):
    from knxplain.programming.job import context_for
    with pytest.raises(ValueError, match=f'0x{mask[3:]}.*nicht freigegeben'):
        context_for(archive(*family(mask)), {}, '', simulated=False)


def zero_count_plan(code):
    write = {'operation': 'LdCtrlWriteProp', 'index': 0, 'attributes': {},
             'property_request': {'object_index': 1, 'property_id': 53, 'start_index': 1, 'count': 0}}
    return {'operations': [write], 'blockers': [{'code': code, 'index': 0}]}


def test_only_the_zero_element_blocker_lets_a_zero_count_write_pass_dependency_binding():
    from knxplain.downloads.runtime_image import bind_dependencies
    from knxplain.transport.apdu import APDUError
    assert bind_dependencies(zero_count_plan('property_write_without_elements'))['blockers']
    with pytest.raises(APDUError, match='extent'):
        bind_dependencies(zero_count_plan('profile_image_property_unbound'))


def test_the_real_scope_names_the_hardware_proven_masks(monkeypatch):
    from knxplain.programming import execution_policy, service
    monkeypatch.setattr(execution_policy, 'HARDWARE_PROVEN_MASKS', frozenset({0x0705, 0x0701}))
    assert 'Maske 0x0701, 0x0705' in service.scope_text()


def test_the_scope_names_every_registered_offline_model():
    from knxplain.programming import service
    text = service.scope_text()
    assert all(model in text for model in ('Bcu1', 'Bcu2', 'BimM112', 'SystemB', 'PropertyBased'))
