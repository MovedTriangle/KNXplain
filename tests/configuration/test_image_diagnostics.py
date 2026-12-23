"""Image blockers whose download cause is established move to the resolved diagnostics; all others stay."""
import copy

from knxplain.configuration.image_diagnostics import resolve_current_diagnostics

DYNAMIC = {'code': 'dynamic_table_layout_requires_download_adapter'}
LEGACY = {'code': 'legacy_download_semantics_unverified'}
MAPPING = 'unverified_segment_mapping'
HARDWARE = {'code': 'hardware_mismatch'}


def image(*blockers, rules=(), prepared=(), policy=None, recipe='ets6.4.8718.0', roles=(), resolved=()):
    return {'blockers': [copy.deepcopy(b) for b in blockers],
            'bound_load_plan': {'native_execution_preparation': [{'rule': r} for r in rules],
                                'recipe_semantics': recipe},
            'parameter_segment_preparation': {'segments': [{'id': s} for s in prepared]},
            'legacy_parameter_image': policy or {},
            'evidence': {'parameter_roles': [dict(r) for r in roles]},
            'resolved_download_diagnostics': [dict(r) for r in resolved]}


def resolve(data):
    resolve_current_diagnostics(data)
    return data


class TestDynamicTableLayout:
    def test_the_bound_system7_rule_resolves_the_blocker(self):
        result = resolve(image(DYNAMIC, rules=('ets_system7_dynamic_table',)))

        assert result['blockers'] == []
        assert [(r['code'], r['scope']) for r in result['resolved_download_diagnostics']] == [
            (DYNAMIC['code'], 'download_candidate_only')]
        assert result['resolved_download_diagnostics'][0]['proof']

    def test_without_the_rule_the_blocker_stays(self):
        assert resolve(image(DYNAMIC, rules=('other',)))['blockers'] == [DYNAMIC]


class TestLegacySemantics:
    def test_a_complete_legacy_image_of_the_known_recipe_resolves_the_blocker(self):
        result = resolve(image(LEGACY, policy={'complete': True}))

        assert result['blockers'] == [] and result['resolved_download_diagnostics'][0]['code'] == LEGACY['code']

    def test_an_incomplete_legacy_image_keeps_the_blocker(self):
        assert resolve(image(LEGACY, policy={'complete': False}))['blockers'] == [LEGACY]

    def test_another_recipe_keeps_the_blocker(self):
        assert resolve(image(LEGACY, policy={'complete': True}, recipe='ets5'))['blockers'] == [LEGACY]


class TestSegmentMapping:
    def test_prepared_segments_are_resolved_and_the_rest_stays_blocked(self):
        result = resolve(image({'code': MAPPING, 'items': ['a', 'b']}, prepared=('a',)))

        assert result['blockers'] == [{'code': MAPPING, 'items': ['b']}]
        assert result['resolved_download_diagnostics'] == [
            {'code': MAPPING, 'items': ['a'], 'proof': result['resolved_download_diagnostics'][0]['proof'],
             'scope': 'download_candidate_only'}]

    def test_a_fully_prepared_mapping_leaves_no_blocker(self):
        result = resolve(image({'code': MAPPING, 'items': ['a']}, prepared=('a', 'b')))

        assert result['blockers'] == []
        assert result['resolved_download_diagnostics'][0]['items'] == ['a']

    def test_blockers_after_a_fully_prepared_mapping_are_still_judged(self):
        result = resolve(image({'code': MAPPING, 'items': ['a']}, HARDWARE, DYNAMIC, prepared=('a',),
                               rules=('ets_system7_dynamic_table',)))

        assert result['blockers'] == [HARDWARE]
        assert [r['code'] for r in result['resolved_download_diagnostics']] == [MAPPING, DYNAMIC['code']]

    def test_without_prepared_segments_the_mapping_stays_blocked(self):
        result = resolve(image({'code': MAPPING, 'items': ['a']}))

        assert result['blockers'] == [{'code': MAPPING, 'items': ['a']}]
        assert result['resolved_download_diagnostics'] == []


class TestOtherBlockers:
    def test_unrelated_blockers_are_never_removed(self):
        result = resolve(image(HARDWARE, DYNAMIC, rules=('ets_system7_dynamic_table',)))

        assert result['blockers'] == [HARDWARE]

    def test_earlier_resolved_diagnostics_are_kept_in_front(self):
        earlier = {'code': 'earlier'}

        result = resolve(image(DYNAMIC, rules=('ets_system7_dynamic_table',), resolved=(earlier,)))

        assert [r['code'] for r in result['resolved_download_diagnostics']] == ['earlier', DYNAMIC['code']]

    def test_the_original_blocker_objects_are_not_changed(self):
        blocker = {'code': MAPPING, 'items': ['a', 'b']}
        data = image(prepared=('a',))
        data['blockers'] = [blocker]

        resolve_current_diagnostics(data)

        assert blocker == {'code': MAPPING, 'items': ['a', 'b']}

    def test_an_image_without_plan_or_policy_keeps_its_blockers(self):
        data = {'blockers': [DYNAMIC, LEGACY]}

        resolve_current_diagnostics(data)

        assert data['blockers'] == [DYNAMIC, LEGACY] and data['resolved_download_diagnostics'] == []


class TestParameterReconstruction:
    def test_decoded_parameters_and_helpers_make_a_complete_reconstruction(self):
        roles = ({'id': 'p1', 'role': 'device', 'status': 'decoded'},
                 {'id': 'p2', 'role': 'ui_helper', 'status': 'unknown'})

        result = resolve(image(roles=roles))['parameter_reconstruction']

        assert result['complete'] is True and result['unresolved_parameter_ids'] == []
        assert result['original_project_values_inferred'] is False

    def test_an_undecoded_device_parameter_is_unresolved(self):
        roles = ({'id': 'p1', 'role': 'device', 'status': 'unknown'},)

        result = resolve(image(roles=roles))['parameter_reconstruction']

        assert (result['complete'], result['unresolved_parameter_ids']) == (False, ['p1'])

    def test_incomplete_parameter_semantics_make_it_incomplete(self):
        result = resolve(image(policy={'parameter_semantics_complete': False}))['parameter_reconstruction']

        assert result['complete'] is False

    def test_without_preserved_unknowns_the_list_is_empty(self):
        assert resolve(image())['parameter_reconstruction']['preserved_unknowns'] == []

    def test_preserved_unknowns_are_copied(self):
        unknowns = [{'id': 'x'}]

        result = resolve(image(policy={'preserved_unknowns': unknowns}))['parameter_reconstruction']

        assert result['preserved_unknowns'] == unknowns and result['preserved_unknowns'] is not unknowns
