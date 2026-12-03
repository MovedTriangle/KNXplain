"""Independent source-backed partial selection and preliminary decision tests."""
from fixture_data import current_archive_path
from fixture_data import ets_rules
import copy
import io
import json
import subprocess
import sys
from pathlib import Path
import zipfile
import pytest
from knxplain.products.application import Application
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.plan import compile_load_plan
from knxplain.downloads.selection import applies_to, transform_auto, evaluate_preliminaries
from knxplain.downloads.partial import compile_partial_download

ARCHIVE = current_archive_path('1.1.7')
IDENTITY = {'manufacturer': 100, 'number': 6209, 'version': 16}


def source():
    raw = ARCHIVE.read_bytes()
    image, _ = archive_input(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            app = Application.from_archive(product, image['application'])
    return app, image


PREDICATE_MODES = [('full', 128), ('par', 1), ('grp', 2), ('par,grp', 3)]
AUTO_MODES = {1: 'par', 2: 'grp', 3: 'par,grp'}
EVIDENCE = ets_rules('auto-selection')
PREDICATE_CASES = [pytest.param(value, mode, bool(row[str(flags)]), id=f'{value}-{mode}')
                   for value, row in EVIDENCE['predicate'].items() for mode, flags in PREDICATE_MODES]


def auto_case(name, key, result):
    """One saved CIL row: the key reads object type / partial flags / has AP2 / property id."""
    typ, flags, ap2, pid = map(int, key.split('/'))
    return pytest.param(name, typ, AUTO_MODES[flags], bool(ap2), pid, result == 'self', id=f'{name}-{key}')


# The LoadControlBase rows are not compared by this table.
AUTO_CASES = [auto_case(name, key, result) for name, row in EVIDENCE['auto'].items() if name != 'LoadControlBase'
              for key, result in row.items()]


@pytest.fixture(scope='module')
def static_app():
    return source()[0]


@pytest.mark.parametrize('value,mode,expected', PREDICATE_CASES)
def test_predicate_matches_static_cil_results_for_every_mode(value, mode, expected):
    assert applies_to(value, mode) == expected


@pytest.mark.parametrize('name,typ,mode,has_ap2,pid,expected', AUTO_CASES)
def test_compiler_matches_static_cil_results_for_supported_transforms(static_app, name, typ, mode, has_ap2, pid, expected):
    attrs = {'ObjType': str(typ), 'PropId': str(pid)}
    context = {'expected_ap2': IDENTITY if has_ap2 else None}
    assert transform_auto(static_app, 'LdCtrl' + name, attrs, mode, context) == expected


def test_schneider_parameter_plan_preserves_allocation_and_pid27_without_unloads():
    app, image = source()
    before = copy.deepcopy(image)
    plan = compile_load_plan(app, image, mode='par')
    assert plan['instruction_graph_complete']
    assert plan['partial_context']['expected_ap2'] is None
    assert not any(op['operation'] == 'LdCtrlUnload' for op in plan['operations'])
    assert [int(op['attributes']['LsmIdx']) for op in plan['operations'] if op['operation'] == 'LdCtrlLoad'] == [4]
    assert [op['attributes']['Mode'] for op in plan['operations'] if op['operation'] == 'LdCtrlRelSegment'] == ['0']
    assert sum(op['operation'] == 'LdCtrlWriteProp' and op['attributes']['PropId'] == '27' for op in plan['operations']) == 8
    assert image == before and not plan['executable']


def test_a_cleared_download_program_context_blocks_the_plan_with_an_unknown_ap2_context():
    app, image = source()
    app.download_program_context.clear()
    plan = compile_load_plan(app, image, mode='par')
    assert 'partial_ap2_context_unknown' in {b['code'] for b in plan['blockers']}
    assert not plan['instruction_graph_complete']


def test_an_object_type_changed_in_the_mask_definition_makes_the_ap2_context_unknown():
    app, _ = source()
    app.mask_definition.find('.//{*}InterfaceObject[@Index="4"]').set('ObjectType', '4')
    assert transform_auto(app, 'LdCtrlRelSegment', {'LsmIdx':'4'}, 'par', {}) == 'partial_ap2_context_unknown'


@pytest.mark.parametrize('operation,attributes', [('LdCtrlLoad', {'LsmIdx': '4'}), ('LdCtrlAbsSegment', {})])
def test_a_missing_mask_definition_leaves_the_object_type_unresolved(operation, attributes):
    app, _ = source()
    app.mask_definition = None
    assert transform_auto(app, operation, attributes, 'par', {}) == 'partial_object_type_unresolved'


def check(observed=None, context=None, **kw):
    return evaluate_preliminaries(mode=kw.pop('mode', 'par'), expected_ap1=IDENTITY,
        context=context if context is not None else {'expected_ap2': None},
        observed=observed if observed is not None else {'mask_compatible':True, 'ap1_state':1,
            'ap1':IDENTITY, 'ap2_error':'DeviceManagementException'}, **kw)


@pytest.mark.parametrize('kwargs,decision', [({}, 'partial'), (dict(context={}), 'blocked')],
                         ids=['ap2 absent by DeviceManagementException', 'no ap2 context'])
def test_preliminaries_do_not_infer_ap2_absence(kwargs, decision):
    assert check(**kwargs)['decision'] == decision


@pytest.mark.parametrize('error', ['timeout', 'access_denied', 'protocol_error'])
def test_preliminaries_do_not_swallow_generic_ap2_errors(error):
    observed = {'mask_compatible':True, 'ap1_state':1, 'ap1':IDENTITY, 'ap2_error':error}
    assert 'ap2_read_error' in check(observed)['blockers']


def test_an_expected_ap2_with_a_read_error_is_blocked():
    assert 'ap2_read_error' in check(context={'expected_ap2':IDENTITY})['blockers']


def test_an_unobserved_ap2_state_is_required():
    result = check({'mask_compatible':True, 'ap1_state':1, 'ap1':IDENTITY})
    assert result['decision'] == 'blocked' and result['observations_required'] == ['ap2_loaded_state']


def test_legacy_ap2_exception_cannot_erase_ap1_or_mask_errors():
    context = {'options': {'LegacyAllowPartialDownloadIfAp2Mismatch':'true'}}
    mismatch = {'mask_compatible':False, 'ap1_state':1, 'ap1':dict(IDENTITY,version=17)}
    result = check(mismatch, context)
    assert set(result['blockers']) == {'mask_incompatible', 'ap1_identity_mismatch'}
    result = check(mismatch, context, mode='full', prefer_partial=True)
    assert result['decision'] == 'blocked'


@pytest.mark.parametrize('version,kwargs,decision', [
    (16, {}, 'partial'),
    (17, {}, 'blocked'),
    (17, dict(mode='full', prefer_partial=True), 'full_recompile_required'),
    (17, dict(mode='full'), 'full')],
    ids=['patched manufacturer id', 'other version', 'no explicit partial fallback', 'full download'])
def test_narrow_manufacturer_patch_and_no_explicit_partial_fallback(version, kwargs, decision):
    context = {'expected_ap2':None, 'options':{'LegacyPatchManufacturerIdInTaskSegment':'true'}}
    observed = {'mask_compatible':True, 'ap1_state':1, 'ap1':dict(IDENTITY,manufacturer=2,version=version),
                'ap2_error':'DeviceManagementException'}
    assert check(observed, context, **kwargs)['decision'] == decision


@pytest.mark.parametrize('ap2,ap2_state,kwargs,field,expected', [
    (IDENTITY, 1, {}, 'decision', 'partial'),
    (dict(IDENTITY,version=17), 1, {}, 'blockers', ['ap2_identity_mismatch']),
    (dict(IDENTITY,version=17), 0, dict(mode='full', prefer_partial=True), 'decision', 'full_recompile_required')],
    ids=['same identity', 'other version', 'not loaded and full recompile'])
def test_expected_ap2_loaded_identity_is_checked(ap2, ap2_state, kwargs, field, expected):
    observed = {'mask_compatible':True,'ap1_state':1,'ap1':IDENTITY, 'ap2_state':ap2_state, 'ap2':ap2}
    assert check(observed, {'expected_ap2':IDENTITY}, **kwargs)[field] == expected


BASELINE = {4: bytes.fromhex('00000400'), 5: bytes.fromhex('00000800')}


def test_a_partial_download_without_baseline_is_blocked():
    app, image = source()
    missing = compile_partial_download(app, image, mode='par')
    assert 'partial_reference_baseline_required' in {b['code'] for b in missing['blockers']}


def test_bound_partial_comparisons_use_explicit_baseline_not_zero_or_write_address():
    app, image = source()
    original = copy.deepcopy(image)
    plan = compile_partial_download(app, image, mode='par', baseline=BASELINE)
    comparisons = [o for o in plan['operations'] if o['operation'] == 'LdCtrlCompareProp']
    assert [o['prepared_data_hex'] for o in comparisons] == ['00000800', '00000400']
    assert [o['inline_data_hex'] for o in comparisons] == ['00000000', '00000000']
    assert not plan['executable'] and not plan['baseline_freshness_proven']
    assert image == original


def test_pid27_writes_of_a_partial_plan_carry_eight_byte_mcb_entries():
    app, image = source()
    plan = compile_partial_download(app, image, mode='par', baseline=BASELINE)
    widths = {len(bytes.fromhex(o['prepared_data_hex'])) for o in plan['operations']
              if o['operation'] == 'LdCtrlWriteProp' and o['attributes']['PropId'] == '27'}
    assert len(plan['mcb_preparation']) == 8 and widths == {8}


def test_reviewed_observations_decide_partial_but_do_not_make_the_plan_executable():
    app, image = source()
    observations = {'mask_compatible': True, 'ap1_state': 1, 'ap1': IDENTITY,
                    'ap2_error': 'DeviceManagementException'}
    reviewed = compile_partial_download(app, image, mode='par', observations=observations, baseline=BASELINE)
    assert reviewed['resource_binding_complete'], reviewed['blockers']
    assert reviewed['preliminaries']['decision'] == 'partial'
    assert not reviewed['executable'] and not reviewed['baseline_freshness_proven']


def test_group_mode_does_not_report_other_profile_merges_as_missing():
    app, image = source()
    plan = compile_load_plan(app, image, mode='grp')
    assert plan['instruction_graph_complete']
    assert not any(b['code'] == 'unreferenced_product_merge' for b in plan['blockers'])
    assert not any(o['operation'] == 'LdCtrlWriteProp' and o['attributes']['PropId'] == '27' for o in plan['operations'])


@pytest.mark.research
def test_partial_cli_produces_reviewable_plan_without_gateway_or_project(tmp_path):
    target = tmp_path/'partial.json'
    result = subprocess.run([sys.executable, 'scripts/offline/compile_partial_download.py', str(ARCHIVE),
        '--mode', 'par', '--output', str(target)], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    plan = json.loads(target.read_text())
    assert plan['mode'] == 'par' and not plan['executable'] and not plan['written']
    assert 'partial_preliminaries_required' in {b['code'] for b in plan['blockers']}
