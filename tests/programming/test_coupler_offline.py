"""Router group filter table offline: image from a coupler reading, mask Load procedure, local coupler model.

Synthetic mask 0910 and coupler (tests/coupler_fixtures.py); no hardware evidence and no bus access. Real coupler
jobs stay refused (decision E6).
"""
import asyncio

import pytest

from coupler_fixtures import (COUPLER, FILTER_LENGTH, FILTER_START, coupler_app, coupler_archive,
                              coupler_configuration, coupler_snapshot)
from family_archives import offline_run


def bound_plan(configuration=None):
    from knxplain.configuration.image import build_image
    app = coupler_app()
    image = build_image(app, coupler_snapshot(app), {}, address=COUPLER, product_sha256='a' * 64,
                        table_configuration=configuration)
    return image, image['bound_load_plan']


def test_line_coupler_filter_table_roundtrip():
    context, report, fresh = offline_run(coupler_archive(coupler_configuration()))
    assert type(context).__name__ == 'OfflineCouplerExecution'
    assert report['simulation_only'] and report['hardware_verified'] is False and report['written'] is False
    assert fresh['filter_table']['group_addresses'] == ['1/0/1', '1/0/2']
    assert [r['operation'] for r in report['trace']] == [
        'LdCtrlConnect', 'LdCtrlClearLCFilterTable', 'LdCtrlWriteMem', 'LdCtrlDisconnect']


def test_real_coupler_job_is_refused():
    from knxplain.programming.job import context_for
    raw = coupler_archive(coupler_configuration())
    with pytest.raises(ValueError, match='0x0910.*nicht freigegeben'):
        context_for(raw, {}, '', simulated=False)


def test_the_filter_change_is_a_table_change_of_the_image():
    image, _ = bound_plan(coupler_configuration())
    change, = image['changes']
    assert change == {'kind': 'filter_table_rebuild', 'target': ['filter_table'],
                      'group_addresses': ['1/0/1', '1/0/2'], 'added': ['1/0/2'], 'removed': []}
    segment, = image['segments']
    assert (segment['address_space'], segment['address'], segment['size']) == ('LcFilter', FILTER_START, FILTER_LENGTH)
    assert image['filter_table']['group_addresses'] == ['1/0/1', '1/0/2']


def test_an_unchanged_image_keeps_the_read_filter_table():
    image, _ = bound_plan()
    assert image['changes'] == [] and image['filter_table']['group_addresses'] == ['1/0/1']


def test_clear_lc_filter_table_masks_the_zero_runs_of_the_filter_write():
    _, plan = bound_plan(coupler_configuration())
    write, = [op for op in plan['operations'] if op['operation'] == 'LdCtrlWriteMem']
    binding, = write['image_bindings']
    mask, data = bytes.fromhex(binding['write_mask_hex']), bytes.fromhex(binding['data_hex'])
    assert [i for i, m in enumerate(mask) if m] == [i for i, b in enumerate(data) if b] == [256]  # 1/0/1 and 1/0/2
    assert {'index': write['index'], 'rule': 'clear_lc_filter_zero_runs', 'written_bytes': 1} in plan['bindings']
    assert plan['blockers'] == [] and write['target']['address_space'] == 'LcFilter'


def test_a_device_address_gets_no_filter_image():
    from knxplain.configuration.image import build_image
    app = coupler_app()
    snapshot = coupler_snapshot(app)
    snapshot['address'] = '1.1.1'
    with pytest.raises(ValueError, match='Koppleradresse'):
        build_image(app, snapshot, {}, address='1.1.1', product_sha256='a' * 64)


def test_a_coupler_image_takes_no_parameters():
    from knxplain.configuration.image import build_image
    app = coupler_app()
    with pytest.raises(ValueError, match='Parameter'):
        build_image(app, coupler_snapshot(app), {'P': '1'}, address=COUPLER, product_sha256='a' * 64)


def test_a_filter_reading_that_contradicts_its_bytes_is_refused():
    from knxplain.configuration.image import build_image
    app = coupler_app()
    snapshot = coupler_snapshot(app)
    snapshot['filter_table']['group_addresses'] = ['1/0/9']
    with pytest.raises(ValueError, match='Filtertabelle'):
        build_image(app, snapshot, {}, address=COUPLER, product_sha256='a' * 64)


def test_a_group_address_beyond_the_filter_resource_is_refused():
    from knxplain.configuration.image import build_image
    app = coupler_app()
    with pytest.raises(ValueError, match='passt nicht in die Filtertabelle'):
        build_image(app, coupler_snapshot(app), {}, address=COUPLER, product_sha256='a' * 64,
                    table_configuration={'filter': ['31/7/255']})


def test_a_filter_table_profile_has_the_router_execution_model():
    from knxplain.downloads.execution_profile import execution_model
    assert execution_model(coupler_app()) == 'Router'


def test_the_coupler_model_refuses_a_step_outside_the_filter_procedure():
    from knxplain.simulation.coupler import CouplerDevice
    from knxplain.programming.offline import OfflineCouplerExecution
    context = OfflineCouplerExecution(coupler_archive(coupler_configuration()))
    plan = context.candidate()['bound_load_plan']
    plan['operations'].insert(1, {'operation': 'LdCtrlRestart', 'attributes': {}, 'index': 99})
    report = CouplerDevice(context).run(plan, lambda audit: None)
    assert not report['success'] and 'LdCtrlRestart' in report['error']


def queued_job(folder, raw):
    """Job folder of a confirmed local coupler job, like programming/service.py writes it."""
    import hashlib
    import json
    source = {'device_id': 'a' * 32, 'profile_name': 'koppler_' + 'a' * 32, 'address': COUPLER, 'serial_number': '',
              'parameters': {}, 'archive_sha256': hashlib.sha256(raw).hexdigest(), 'mode': 'simulation'}
    report = {**{k: source[k] for k in ('device_id', 'profile_name', 'address', 'serial_number', 'parameters',
                                        'archive_sha256')}, 'status': 'queued', 'simulated': True,
              'approval_digest': hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()}
    (folder / 'source.json').write_text(json.dumps(source))
    (folder / 'report.json').write_text(json.dumps(report))
    (folder / 'candidate.zip').write_bytes(raw)


def test_a_local_coupler_job_completes_through_the_programming_job(tmp_path):
    from knxplain.programming.job import ProgrammingJob, context_for
    from knxplain.programming.offline import OfflineProgrammingBackend
    raw = coupler_archive(coupler_configuration())
    queued_job(tmp_path, raw)
    job = ProgrammingJob(tmp_path, OfflineProgrammingBackend(context_for(raw, {}, '', simulated=True)))
    report = asyncio.run(job.run())
    assert report['status'] == 'simulation_completed' and report['success'], report.get('error')
    assert report['bytes_verified'] == 1 and 'difference_baseline' not in report
    assert not report['hardware_verified'] and not report['written']


def test_the_coupler_model_waits_after_the_disconnect_like_the_ets_procedure():
    from knxplain.simulation.coupler import CouplerDevice
    from knxplain.programming.offline import OfflineCouplerExecution
    context = OfflineCouplerExecution(coupler_archive(coupler_configuration()))
    plan = context.candidate()['bound_load_plan']
    plan['operations'].append({'operation': 'LdCtrlDelay', 'attributes': {'MilliSeconds': '400'}, 'index': 99})
    report = CouplerDevice(context).run(plan, lambda audit: None)
    assert report['success'], report.get('error')
    assert report['trace'][-1]['operation'] == 'LdCtrlDelay'


@pytest.mark.parametrize('change', [{'complete': False}, {'mask': '0x0911'}, {'filter_table': None}],
                         ids=['incomplete', 'other-mask', 'no-coupler-reading'])
def test_a_fresh_reading_that_is_no_complete_coupler_reading_is_refused(change):
    from knxplain.programming.job import check_snapshot, context_for
    from knxplain.programming.offline import OfflineProgrammingBackend
    context = context_for(coupler_archive(coupler_configuration()), {}, '', simulated=True)
    fresh = asyncio.run(OfflineProgrammingBackend(context).acquire(context))
    fresh.update(change)
    if fresh['filter_table'] is None:
        fresh.pop('filter_table')
    with pytest.raises(ValueError, match='Koppler-Auslesung'):
        check_snapshot(context, fresh, desired=False)


def test_a_fresh_coupler_reading_before_the_run_equals_the_source():
    from knxplain.programming.job import check_snapshot, context_for
    from knxplain.programming.offline import OfflineProgrammingBackend
    context = context_for(coupler_archive(coupler_configuration()), {}, '', simulated=True)
    backend = OfflineProgrammingBackend(context)
    before = asyncio.run(backend.acquire(context))
    check_snapshot(context, before, desired=False)
    with pytest.raises(ValueError, match='Filtertabelle'):
        check_snapshot(context, before, desired=True)


@pytest.mark.parametrize('damage', ['drop_start', 'drop_length', 'text_start'])
def test_a_broken_filter_table_resource_gets_a_german_error_not_a_type_error(damage):
    from knxplain.downloads.resources import filter_resource
    from knxplain.products.application import _child, _children
    app = coupler_app()
    resource = next(n for c in _children(app.mask_definition, 'HawkConfigurationData')
                    for n in _children(_child(c, 'Resources'), 'Resource') if n.get('Name') == 'GroupFilterTable')
    location, kind = _child(resource, 'Location'), _child(resource, 'ResourceType')
    if damage == 'drop_start':
        del location.attrib['StartAddress']
    elif damage == 'drop_length':
        del kind.attrib['Length']
    else:
        location.set('StartAddress', 'abc')
    with pytest.raises(ValueError, match='Die Filtertabelle der Maskendatei hat keine gültige Startadresse oder Länge.'):
        filter_resource(app)
