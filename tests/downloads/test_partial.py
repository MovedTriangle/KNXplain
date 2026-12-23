"""Reviewable partial download compilation: the profile of the local partial adapter, the supported modes, the
reference baseline of the compiler and the simulator-only execution (`PartialExecution`)."""
import copy
import hashlib
import io
import zipfile

import pytest

from configuration.conftest import APP, refused
from configuration.image_snapshots import knxprod, product_xml
from downloads.evidence_readings import hawk, system_b, with_mask
from downloads.ids import safe_id
from downloads.partial_images import (APPLICATION_OBJECT, DEFAULT_DATA, SECOND_OBJECT, SEGMENT_ID, captured_segment,
                                      compare_reference, image_of, install_pipeline, load_event, op, plan_of, product,
                                      record, reference_record, request_of, segment, write_property)
from downloads.plan_products import ctrl, plan_app, procedure
from knxplain.configuration.image import digest
from knxplain.downloads import partial
from knxplain.downloads.partial import (MAX_ALLOCATION, PARTIAL_MODES, PartialExecution, captured_data,
                                        captured_reference, compile_partial_download, has_partial_variant,
                                        parameter_segments, partial_modes, partial_profile, supported_modes,
                                        write_is_covered, writes_stay_in_selected_objects)
from knxplain.simulation.adapter.management import ConnectedManagementAdapter
from knxplain.simulation.adapter.simulator import SimulatorAdapter


def snapshot_with(**parts):
    return {'source_snapshot': parts}


class TestPartialVariant:
    def app(self, *controls):
        return plan_app(procedure(*controls), mask='MV-07B0')

    @pytest.mark.parametrize('applies', ['par', 'par,grp', 'full,par', 'full,par,grp'])
    def test_a_step_for_parameters_makes_a_partial_variant(self, applies):
        assert has_partial_variant(self.app(ctrl('Connect', AppliesTo=applies))) is True

    @pytest.mark.parametrize('applies', ['grp', 'full', 'full,grp', 'all', 'auto', 'parx', 'apar', ''])
    def test_a_step_for_other_scopes_makes_none(self, applies):
        assert has_partial_variant(self.app(ctrl('Connect', AppliesTo=applies))) is False

    def test_a_step_without_scope_makes_none(self):
        assert has_partial_variant(self.app(ctrl('Connect'))) is False

    def test_a_product_without_load_procedures_has_none(self):
        assert has_partial_variant(plan_app(mask='MV-07B0')) is False

    def test_the_marker_counts_on_a_load_control_only(self):
        app = plan_app('<LoadProcedure AppliesTo="par"><Other AppliesTo="par"/></LoadProcedure>', mask='MV-07B0')

        assert has_partial_variant(app) is False

    def test_a_marked_step_inside_a_branch_counts(self):
        nested = '<Wrapper><LdCtrlConnect AppliesTo="par"/></Wrapper>'

        assert has_partial_variant(self.app(nested)) is True

    def test_one_marked_step_among_others_is_enough(self):
        app = self.app(ctrl('Connect', AppliesTo='full'), ctrl('Restart'), ctrl('Disconnect', AppliesTo='par'))

        assert has_partial_variant(app) is True


class TestParameterSegments:
    def test_only_the_segment_of_the_object_at_offset_0_counts(self):
        image = image_of(segments=[segment(object_index=4), segment(object_index=5, id='other'),
                                   segment(offset=16, id='later')])

        assert [s['id'] for s in parameter_segments(image, 4)] == [SEGMENT_ID]

    def test_a_segment_without_offset_lies_at_offset_0(self):
        bare = {'id': 'bare', 'object_index': 4}

        assert parameter_segments({'segments': [bare]}, 4) == [bare]

    def test_a_segment_without_object_belongs_to_no_object(self):
        assert parameter_segments({'segments': [{'id': 'x', 'offset': 0}]}, 4) == []

    def test_no_segment_gives_an_empty_list(self):
        assert parameter_segments({'segments': []}, 4) == []


class TestCapturedData:
    def image(self, **parts):
        return snapshot_with(**parts)

    def test_the_value_of_a_reading_is_the_before_value(self):
        before = record(4, 13, b'\x01\x02')['before'] | {'data_hex': 'aa'}
        after = {**before, 'data_hex': 'bb'}

        assert captured_data(self.image(properties=[{'before': before, 'after': after}]), 4, 13) == 'aa'

    def test_a_record_without_before_is_the_record_itself(self):
        flat = {'object_reference': 4, 'property_id': 13, 'data_hex': 'cc'}

        assert captured_data(self.image(properties=[flat]), 4, 13) == 'cc'

    @pytest.mark.parametrize('key', ['properties', 'load_properties', 'resource_properties',
                                     'reference_properties', 'write_properties'])
    def test_every_kind_of_captured_property_is_searched(self, key):
        assert captured_data(self.image(**{key: [record(4, 13, b'\x07')]}), 4, 13) == '07'

    def test_a_property_that_the_device_reports_empty_holds_no_value(self):
        assert captured_data(self.image(properties=[record(4, 13, b'', state='empty')]), 4, 13) is None

    def test_an_empty_record_does_not_hide_a_later_value(self):
        empty, filled = record(4, 13, b'', state='empty'), record(4, 13, b'\x09')

        assert captured_data(self.image(properties=[empty, filled]), 4, 13) == '09'

    @pytest.mark.parametrize(('reference', 'pid'), [(5, 13), (4, 14)])
    def test_object_and_property_must_both_match(self, reference, pid):
        assert captured_data(self.image(properties=[record(reference, pid, b'\x01')]), 4, 13) is None

    def test_an_object_that_matches_alone_does_not_end_the_search(self):
        wrong, right = record(4, 5, b'\x01'), record(4, 13, b'\x02')

        assert captured_data(self.image(properties=[wrong, right]), 4, 13) == '02'

    def test_a_property_that_matches_alone_does_not_end_the_search(self):
        wrong, right = record(5, 13, b'\x01'), record(4, 13, b'\x02')

        assert captured_data(self.image(properties=[wrong, right]), 4, 13) == '02'

    def test_the_first_match_wins_in_the_order_of_the_kinds(self):
        image = self.image(properties=[record(4, 13, b'\x01')], write_properties=[record(4, 13, b'\x02')])

        assert captured_data(image, 4, 13) == '01'

    def test_a_record_without_data_is_an_empty_value(self):
        assert captured_data(self.image(properties=[{'object_reference': 4, 'property_id': 13}]), 4, 13) == ''

    def test_a_reading_without_properties_holds_nothing(self):
        assert captured_data(self.image(), 4, 13) is None


class TestCapturedReference:
    def image(self, *records):
        return snapshot_with(reference_properties=list(records))

    def test_the_captured_value_is_returned_as_a_number(self):
        assert captured_reference(self.image(reference_record(5, 0x012345)), 5) == 0x012345

    @pytest.mark.parametrize(('value', 'usable'), [(0, False), (1, True), (MAX_ALLOCATION - 1, True),
                                                   (MAX_ALLOCATION, False), (MAX_ALLOCATION + 1, False)])
    def test_a_reference_must_be_a_usable_allocation(self, value, usable):
        result = captured_reference(self.image(reference_record(5, value)), 5)

        assert result == (value if usable else None)

    def test_the_limit_is_one_mebibyte(self):
        assert MAX_ALLOCATION == 1024 * 1024

    def test_another_object_does_not_match(self):
        assert captured_reference(self.image(reference_record(4, 9)), 5) is None

    def test_another_property_does_not_match(self):
        assert captured_reference(self.image(record(5, 8, (9).to_bytes(4, 'big'))), 5) is None

    def test_an_unusable_record_does_not_hide_a_later_usable_one(self):
        assert captured_reference(self.image(reference_record(5, 0), reference_record(5, 9)), 5) == 9

    def test_the_value_is_read_big_endian(self):
        assert captured_reference(self.image(record(5, 7, bytes.fromhex('00000100'))), 5) == 256

    def test_a_reading_without_references_gives_none(self):
        assert captured_reference(snapshot_with(), 5) is None

    def test_a_shorter_value_is_still_a_number(self):
        assert captured_reference(self.image(record(5, 7, b'\x01\x00')), 5) == 256


class TestWriteIsCovered:
    def image(self, *records):
        return snapshot_with(properties=list(records))

    def write(self, obj, pid, data=b'\x01', **request):
        return write_property(0, obj, pid, data, **request)

    def test_a_write_inside_the_selected_objects_is_covered(self):
        assert write_is_covered(self.image(), self.write(4, 60), {4}) is True

    def test_the_program_id_is_covered_everywhere(self):
        assert write_is_covered(self.image(), self.write(9, 13), set()) is True

    def test_a_write_that_repeats_the_captured_bytes_is_covered(self):
        assert write_is_covered(self.image(record(9, 60, b'\x01')), self.write(9, 60), set()) is True

    def test_the_comparison_ignores_the_case_of_the_hex(self):
        captured = self.image(record(9, 60, b'\xab'))

        assert write_is_covered(captured, self.write(9, 60, b'\xab'), set()) is True
        assert write_is_covered(captured, dict(self.write(9, 60, b'\xab'), inline_data_hex='AB'), set()) is True

    def test_a_write_that_changes_the_captured_bytes_is_not_covered(self):
        assert write_is_covered(self.image(record(9, 60, b'\x02')), self.write(9, 60), set()) is False

    def test_a_write_of_a_property_that_the_reading_lacks_is_not_covered(self):
        assert write_is_covered(self.image(), self.write(9, 60), set()) is False

    def test_the_memory_control_block_is_never_covered(self):
        assert write_is_covered(self.image(record(9, 27, b'\x01')), self.write(9, 27), set()) is False

    def test_a_write_from_another_element_is_no_repetition(self):
        assert write_is_covered(self.image(record(9, 60, b'\x01')), self.write(9, 60, start_index=2), set()) is False

    def test_a_request_without_start_index_starts_at_element_1(self):
        operation = self.write(9, 60)
        del operation['property_request']['start_index']

        assert write_is_covered(self.image(record(9, 60, b'\x01')), operation, set()) is True

    def test_a_write_without_data_is_not_covered(self):
        operation = self.write(9, 60)
        del operation['inline_data_hex']

        assert write_is_covered(self.image(record(9, 60, b'\x01')), operation, set()) is False

    def test_the_prepared_data_wins_over_the_inline_data(self):
        operation = dict(self.write(9, 60, b'\x01'), prepared_data_hex='02')

        assert write_is_covered(self.image(record(9, 60, b'\x02')), operation, set()) is True
        assert write_is_covered(self.image(record(9, 60, b'\x01')), operation, set()) is False

    def test_prepared_data_alone_is_enough(self):
        operation = self.write(9, 60, b'\x05', key='prepared_data_hex')

        assert write_is_covered(self.image(record(9, 60, b'\x05')), operation, set()) is True

    def test_a_property_that_is_present_but_empty_has_empty_bytes(self):
        captured = self.image({'before': {'object_reference': 9, 'property_id': 60}})
        operation = dict(self.write(9, 60), inline_data_hex='')

        assert write_is_covered(captured, operation, set()) is True

    def test_a_selected_object_needs_no_capture(self):
        operation = self.write(4, 27)

        assert write_is_covered(self.image(), operation, {4}) is True

    def test_the_program_id_of_the_object_wins_even_when_the_write_differs(self):
        assert write_is_covered(self.image(record(9, 13, b'\x02')), self.write(9, 13), set()) is True


class TestPartialModes:
    """`supported_modes` and `writes_stay_in_selected_objects` follow the plan of every mode; the plan is faked."""

    def plans(self, monkeypatch, plan=None, *, by_mode=None):
        calls = []
        self.given = []

        def compile_for(app, image, *, mode, **options):
            calls.append(mode)
            self.given.append((app, image))
            return by_mode[mode] if by_mode else plan

        monkeypatch.setattr(partial, 'compile_partial_download', compile_for)
        return calls

    def test_the_mode_check_compiles_the_product_and_the_image_that_it_was_given(self, monkeypatch):
        self.plans(monkeypatch, plan_of())
        app, image = product(), image_of()

        supported_modes(app, image, self.contract())

        assert self.given == [(app, image)] * 3

    def test_the_write_check_compiles_the_product_and_the_image_that_it_was_given(self, monkeypatch):
        self.plans(monkeypatch, plan_of())
        app, image = product(), image_of()

        writes_stay_in_selected_objects(app, image, 'par')

        assert self.given == [(app, image)]

    def contract(self, *second):
        return {'types': {4: 3} | {ref: 4 for ref in second}}

    def test_a_product_without_second_program_offers_every_mode(self, monkeypatch):
        self.plans(monkeypatch, plan_of())

        modes = supported_modes(product(), image_of(), self.contract(5))

        assert modes == ['par', 'grp', 'par,grp']
        assert tuple(modes) == PARTIAL_MODES

    def test_a_second_program_needs_its_reference_for_the_parameter_modes(self, monkeypatch):
        self.plans(monkeypatch, plan_of())

        assert supported_modes(product(second_program=True), image_of(), self.contract(5)) == ['grp']

    def test_a_captured_reference_opens_the_parameter_modes(self, monkeypatch):
        self.plans(monkeypatch, plan_of())
        image = image_of(snapshot={'reference_properties': [reference_record(5, 9)]})

        modes = supported_modes(product(second_program=True), image, self.contract(5))

        assert modes == ['par', 'grp', 'par,grp']

    def test_every_second_program_object_needs_its_reference(self, monkeypatch):
        self.plans(monkeypatch, plan_of())
        image = image_of(snapshot={'reference_properties': [reference_record(5, 9)]})

        assert supported_modes(product(second_program=True), image, self.contract(5, 6)) == ['grp']

    def test_a_second_program_without_object_in_the_contract_needs_no_reference(self, monkeypatch):
        self.plans(monkeypatch, plan_of())

        modes = supported_modes(product(second_program=True), image_of(), self.contract())

        assert modes == ['par', 'grp', 'par,grp']

    def test_an_unusable_reference_counts_as_missing(self, monkeypatch):
        self.plans(monkeypatch, plan_of())
        image = image_of(snapshot={'reference_properties': [reference_record(5, 0)]})

        assert supported_modes(product(second_program=True), image, self.contract(5)) == ['grp']

    def test_a_mode_that_writes_outside_the_selection_is_dropped(self, monkeypatch):
        stray = write_property(1, 9, 60, b'\x01')
        by_mode = {'par': plan_of(load_event(0, 4), stray), 'grp': plan_of(load_event(0, 4)),
                   'par,grp': plan_of(load_event(0, 4))}
        self.plans(monkeypatch, by_mode=by_mode)

        assert supported_modes(product(), image_of(), self.contract()) == ['grp', 'par,grp']

    def test_every_mode_is_compiled_for_the_check_with_the_same_image(self, monkeypatch):
        calls = self.plans(monkeypatch, plan_of())

        supported_modes(product(), image_of(), self.contract())

        assert calls == ['par', 'grp', 'par,grp']

    def test_the_group_mode_does_not_compile_without_need(self, monkeypatch):
        calls = self.plans(monkeypatch, plan_of())

        supported_modes(product(second_program=True), image_of(), self.contract(5))

        assert calls == ['grp']

    def test_a_write_in_a_loaded_object_stays_inside(self, monkeypatch):
        self.plans(monkeypatch, plan_of(load_event(0, 4), write_property(1, 4, 60, b'\x01')))

        assert writes_stay_in_selected_objects(product(), image_of(), 'par') is True

    def test_a_write_outside_without_capture_leaves_the_selection(self, monkeypatch):
        self.plans(monkeypatch, plan_of(load_event(0, 4), write_property(1, 9, 60, b'\x01')))

        assert writes_stay_in_selected_objects(product(), image_of(), 'par') is False

    def test_a_write_outside_that_repeats_the_capture_stays_inside(self, monkeypatch):
        self.plans(monkeypatch, plan_of(load_event(0, 4), write_property(1, 9, 60, b'\x01')))
        image = image_of(snapshot={'properties': [record(9, 60, b'\x01')]})

        assert writes_stay_in_selected_objects(product(), image, 'par') is True

    def test_other_operations_outside_are_not_writes(self, monkeypatch):
        outside = op('LdCtrlCompareProp', 1, property_request=request_of(9, 60), inline_data_hex='01')
        self.plans(monkeypatch, plan_of(load_event(0, 4), outside))

        assert writes_stay_in_selected_objects(product(), image_of(), 'par') is True

    def test_only_an_operation_with_a_load_event_selects_its_object(self, monkeypatch):
        plain = op('LdCtrlRelSegment', 0, {'LsmIdx': '9'})
        self.plans(monkeypatch, plan_of(load_event(1, 4), plain, write_property(2, 9, 60, b'\x01')))

        assert writes_stay_in_selected_objects(product(), image_of(), 'par') is False

    def test_the_mode_is_handed_to_the_compiler(self, monkeypatch):
        calls = self.plans(monkeypatch, plan_of())

        writes_stay_in_selected_objects(product(), image_of(), 'grp')

        assert calls == ['grp']


class TestPartialProfile:
    """The profile needs a System B capture, a product with partial steps, a contract and one parameter segment."""

    def app(self, *controls):
        return plan_app(procedure(*(controls or (ctrl('Connect', AppliesTo='par'),))), mask='MV-07B0')

    def contract(self, types=None):
        return {'types': types or {0: 0, 4: 3, 5: 4}}

    def prepare(self, monkeypatch, contract='default', modes=None):
        seen = []

        def contract_or_none(app, image):
            seen.append((app, image))
            return self.contract() if contract == 'default' else contract

        monkeypatch.setattr(partial, 'contract_or_none', contract_or_none)
        monkeypatch.setattr(partial, 'compile_partial_download', lambda *a, **k: plan_of())
        return seen

    def test_a_proven_product_gets_its_profile(self, monkeypatch):
        self.prepare(monkeypatch)
        app, image = self.app(), image_of()

        profile = partial_profile(app, image)

        assert profile == {'application_object': 4, 'contract': self.contract(),
                           'modes': ['par', 'grp', 'par,grp']}

    def test_the_contract_comes_from_the_product_and_the_image(self, monkeypatch):
        seen = self.prepare(monkeypatch)
        app, image = self.app(), image_of()

        partial_profile(app, image)

        assert seen == [(app, image)]

    @pytest.mark.parametrize('mask', ['0x0705', '0x07b0', None, '0x17B0'])
    def test_another_mask_has_no_profile(self, monkeypatch, mask):
        seen = self.prepare(monkeypatch)
        image = image_of()
        image['source_snapshot'].pop('mask')
        image['source_snapshot'].update({'mask': mask} if mask else {})

        assert partial_profile(self.app(), image) is None
        assert seen == []

    def test_a_product_without_partial_steps_has_no_profile(self, monkeypatch):
        seen = self.prepare(monkeypatch)

        assert partial_profile(self.app(ctrl('Connect', AppliesTo='full')), image_of()) is None
        assert seen == []

    def test_a_product_without_contract_has_no_profile(self, monkeypatch):
        self.prepare(monkeypatch, contract=None)

        assert partial_profile(self.app(), image_of()) is None

    @pytest.mark.parametrize('types', [((0, 0), (5, 4)), ((4, 3), (6, 3)), ((0, 0),)])
    def test_exactly_one_application_object_is_needed(self, monkeypatch, types):
        self.prepare(monkeypatch, contract=self.contract(dict(types)))

        assert partial_profile(self.app(), image_of()) is None

    def test_the_application_object_is_the_one_of_type_3(self, monkeypatch):
        self.prepare(monkeypatch, contract=self.contract({2: 1, 7: 3, 8: 4}))
        image = image_of(segments=[segment(object_index=7)])

        assert partial_profile(self.app(), image)['application_object'] == 7

    @pytest.mark.parametrize('count', [0, 2])
    def test_exactly_one_parameter_segment_is_needed(self, monkeypatch, count):
        self.prepare(monkeypatch)
        image = image_of(segments=[segment(id=f'seg-{n}') for n in range(count)])

        assert partial_profile(self.app(), image) is None

    def test_a_segment_at_another_offset_is_no_parameter_segment(self, monkeypatch):
        self.prepare(monkeypatch)
        image = image_of(segments=[segment(), segment(offset=8, id='later')])

        assert partial_profile(self.app(), image) is not None

    def test_the_modes_of_the_profile_are_the_supported_ones(self, monkeypatch):
        self.prepare(monkeypatch)
        app = self.app()
        app.download_program_context = {'expected_ap2': {'manufacturer': 1, 'number': 2, 'version': 3}}

        assert partial_profile(app, image_of())['modes'] == ['grp']

    def test_the_partial_modes_follow_the_profile(self, monkeypatch):
        self.prepare(monkeypatch)

        assert partial_modes(self.app(), image_of()) == ['par', 'grp', 'par,grp']

    def test_without_profile_there_are_no_partial_modes(self, monkeypatch):
        self.prepare(monkeypatch, contract=None)

        assert partial_modes(self.app(), image_of()) == []

    def test_a_profile_with_no_mode_has_no_partial_mode_either(self, monkeypatch):
        self.prepare(monkeypatch)
        monkeypatch.setattr(partial, 'supported_modes', lambda *a: [])

        assert partial_modes(self.app(), image_of()) == []


ZERO = '00000000'


def reference_plan(*extra, blockers=(), partial_context=None, index=0, object_index=SECOND_OBJECT, **compare):
    return plan_of(compare_reference(index, object_index, **compare), *extra, blockers=blockers,
                   partial_context=partial_context)


def baseline_of(value, ref=SECOND_OBJECT):
    return {ref: value.to_bytes(4, 'big')}


def compiled(monkeypatch, plan, *, baseline=None, app=None, image=None, **options):
    install_pipeline(monkeypatch, plan)
    return compile_partial_download(app or product(), image or image_of(), mode='par', baseline=baseline, **options)


class TestCompileSetup:
    def test_a_mode_must_be_named_explicitly(self, monkeypatch):
        install_pipeline(monkeypatch, plan_of())

        with refused():
            compile_partial_download(product(), image_of(), mode='full')

    @pytest.mark.parametrize('mode', ['', 'PAR', 'grp,par', 'par, grp'])
    def test_an_unknown_mode_is_refused(self, monkeypatch, mode):
        install_pipeline(monkeypatch, plan_of())

        with refused():
            compile_partial_download(product(), image_of(), mode=mode)

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_the_three_partial_modes_compile(self, monkeypatch, mode):
        install_pipeline(monkeypatch, plan_of())

        plan = compile_partial_download(product(), image_of(), mode=mode)

        assert plan['operations'] == []

    def test_the_stages_run_in_the_order_of_the_pipeline(self, monkeypatch):
        install_pipeline(monkeypatch, plan_of())

        plan = compile_partial_download(product(), image_of(), mode='par')

        assert plan['trace'] == ['load', 'absolute', 'tasks']

    def test_the_compiler_gets_the_mode_and_the_explicit_evidence(self, monkeypatch):
        fake = install_pipeline(monkeypatch, plan_of())
        context, observations, values = {'options': {}}, {'ap1_state': 3}, {'p': 1}

        compile_partial_download(product(), image_of(), mode='grp', context=context, observations=observations,
                                 values=values)

        assert fake.calls[0] == ('compile_load_plan', {'mode': 'grp', 'values': values, 'partial_context': context,
                                                       'observations': observations})

    def test_the_resources_are_built_from_the_candidate_with_the_new_plan(self, monkeypatch):
        fake = install_pipeline(monkeypatch, plan_of())
        image = image_of()

        compile_partial_download(product(), image, mode='par')

        _, candidate, options = fake.calls[1]
        assert candidate['load_plan'] == {'compiled': True}
        assert options == {'captured_identities': True}

    def test_the_binding_gets_the_resources_of_the_candidate(self, monkeypatch):
        fake = install_pipeline(monkeypatch, plan_of())

        compile_partial_download(product(), image_of(), mode='par')

        name, candidate, resources = fake.calls[2]
        assert (name, resources) == ('bind_load_plan', {'resources': True})
        assert 'load_plan' in candidate

    def test_the_image_of_the_caller_stays_unchanged(self, monkeypatch):
        install_pipeline(monkeypatch, plan_of())
        image = image_of()
        before = copy.deepcopy(image)

        compile_partial_download(product(), image, mode='par')

        assert image == before

    def test_a_stage_that_changes_its_candidate_does_not_reach_the_image_of_the_caller(self, monkeypatch):
        fake = install_pipeline(monkeypatch, plan_of())
        fake.touch = lambda candidate: candidate['segments'].append('stray')
        image = image_of()
        before = copy.deepcopy(image)

        compile_partial_download(product(), image, mode='par')

        assert image == before

    def test_every_stage_gets_the_product_and_the_candidate_of_the_image(self, monkeypatch):
        fake = install_pipeline(monkeypatch, plan_of())
        app, image = product(), image_of()

        compile_partial_download(app, image, mode='par')

        stages = {name: (given_app, given) for name, given_app, given in fake.stages}
        assert [given_app for _, given_app, _ in fake.stages] == [app] * 5
        assert stages['compile_load_plan'][1] == image
        candidates = [given for name, _, given in fake.stages if name != 'compile_load_plan']
        assert all(c['load_plan'] == {'compiled': True} and c['segments'] == image['segments'] for c in candidates)
        assert candidates[0] is candidates[1] is candidates[2] is candidates[3]

    def test_a_plan_is_never_executable_or_fresh_or_written(self, monkeypatch):
        plan = compiled(monkeypatch, plan_of())

        assert (plan['executable'], plan['written'], plan['baseline_freshness_proven']) == (False, False, False)

    def test_the_flags_are_real_booleans(self, monkeypatch):
        plan = compiled(monkeypatch, plan_of())

        assert [type(plan[k]) for k in ('executable', 'written', 'baseline_freshness_proven')] == [bool] * 3

    def test_a_plan_without_blockers_is_bound_completely(self, monkeypatch):
        assert compiled(monkeypatch, plan_of())['resource_binding_complete'] is True

    def test_a_plan_with_a_blocker_is_not_bound_completely(self, monkeypatch):
        plan = compiled(monkeypatch, plan_of(blockers=[{'code': 'x'}]))

        assert plan['resource_binding_complete'] is False


class TestReferenceBaseline:
    """The comparison of PID 7 against a zero placeholder takes an explicit 4 byte reference of the caller."""

    def blocker(self, object_index=SECOND_OBJECT, index=0):
        return {'code': 'partial_reference_baseline_required', 'index': index, 'object_index': object_index}

    def test_a_usable_baseline_becomes_the_prepared_value(self, monkeypatch):
        plan = compiled(monkeypatch, reference_plan(), baseline=baseline_of(0x012345))

        operation = plan['operations'][0]
        assert operation['prepared_data_hex'] == '00012345'
        assert operation['comparison_role'] == 'require_unchanged_base_after_preserving_allocation'
        assert plan['blockers'] == []

    def test_the_binding_names_the_rule_the_operation_and_the_object(self, monkeypatch):
        plan = compiled(monkeypatch, reference_plan(index=3), baseline=baseline_of(9))

        assert plan['bindings'] == [{'index': 3, 'rule': 'explicit_partial_reference_baseline',
                                     'object_index': SECOND_OBJECT}]

    def test_the_unbound_blocker_of_this_operation_is_removed(self, monkeypatch):
        unbound = {'code': 'profile_image_property_unbound', 'index': 0}
        plan = compiled(monkeypatch, reference_plan(blockers=[unbound]), baseline=baseline_of(9))

        assert plan['blockers'] == []
        assert plan['resource_binding_complete'] is True

    def test_the_unbound_blocker_of_another_operation_stays(self, monkeypatch):
        other = {'code': 'profile_image_property_unbound', 'index': 5}
        plan = compiled(monkeypatch, reference_plan(blockers=[other]), baseline=baseline_of(9))

        assert plan['blockers'] == [other]
        assert plan['resource_binding_complete'] is False

    def test_another_blocker_of_this_operation_stays(self, monkeypatch):
        other = {'code': 'something_else', 'index': 0}
        plan = compiled(monkeypatch, reference_plan(blockers=[other]), baseline=baseline_of(9))

        assert plan['blockers'] == [other]

    def test_a_blocker_without_index_stays(self, monkeypatch):
        other = {'code': 'profile_image_property_unbound'}
        plan = compiled(monkeypatch, reference_plan(blockers=[other]), baseline=baseline_of(9))

        assert plan['blockers'] == [other]

    @pytest.mark.parametrize('baseline', [None, {}, ((4, b'\x00\x00\x00\x01'),)])
    def test_a_missing_baseline_of_the_object_is_a_blocker(self, monkeypatch, baseline):
        given = dict(baseline) if baseline else baseline
        plan = compiled(monkeypatch, reference_plan(), baseline=given)

        assert plan['blockers'] == [self.blocker()]
        assert 'prepared_data_hex' not in plan['operations'][0]
        assert plan['resource_binding_complete'] is False

    @pytest.mark.parametrize('raw', ['00000001', bytearray(b'\x00\x00\x00\x01'), 1, None],
                             ids=['text', 'bytearray', 'integer', 'none'])
    def test_a_baseline_that_is_no_bytes_object_is_a_blocker(self, monkeypatch, raw):
        plan = compiled(monkeypatch, reference_plan(), baseline={SECOND_OBJECT: raw})

        assert plan['blockers'] == [self.blocker()]

    @pytest.mark.parametrize('raw', [b'', b'\x01', b'\x00\x00\x01', b'\x00\x00\x00\x00\x01'], ids=safe_id)
    def test_a_baseline_of_another_width_is_a_blocker(self, monkeypatch, raw):
        plan = compiled(monkeypatch, reference_plan(), baseline={SECOND_OBJECT: raw})

        assert plan['blockers'] == [self.blocker()]

    @pytest.mark.parametrize(('value', 'usable'), [(0, False), (1, True), ((1 << 20) - 1, True),
                                                   (1 << 20, False), ((1 << 20) + 1, False), (0xFFFFFFFF, False)])
    def test_a_baseline_must_be_a_usable_allocation(self, monkeypatch, value, usable):
        plan = compiled(monkeypatch, reference_plan(), baseline=baseline_of(value))

        assert (plan['blockers'] == []) is usable
        assert ('prepared_data_hex' in plan['operations'][0]) is usable

    def test_the_value_is_read_big_endian(self, monkeypatch):
        plan = compiled(monkeypatch, reference_plan(), baseline={SECOND_OBJECT: bytes.fromhex('00000100')})

        assert plan['blockers'] == []

    def test_a_little_endian_value_above_the_limit_is_a_blocker(self, monkeypatch):
        plan = compiled(monkeypatch, reference_plan(), baseline={SECOND_OBJECT: bytes.fromhex('00100000')})

        assert plan['blockers'] == [self.blocker()]

    @pytest.mark.parametrize('request_', [request_of(5, 7, count=2), request_of(5, 7, start_index=2),
                                          request_of(5, 7, count=0)], ids=['count-2', 'start-2', 'count-0'])
    def test_a_comparison_of_other_elements_is_a_blocker(self, monkeypatch, request_):
        plan = compiled(monkeypatch, reference_plan(request=request_), baseline=baseline_of(9))

        assert plan['blockers'] == [self.blocker()]

    @pytest.mark.parametrize('changes', ['name', 'source', 'pid', 'inline', 'no-inline', 'no-request'])
    def test_another_operation_is_left_alone(self, monkeypatch, changes):
        by_name = {
            'name': dict(name='LdCtrlWriteProp'), 'source': dict(source='product'),
            'pid': dict(request=request_of(5, 8)), 'inline': dict(inline='00000001'), 'no-inline': dict(inline=None),
            'no-request': {},
        }[changes]
        operation = compare_reference(**by_name)
        if changes == 'no-request':
            del operation['property_request']
        plan = compiled(monkeypatch, plan_of(operation))

        assert plan['blockers'] == []
        assert plan['bindings'] == []
        assert 'prepared_data_hex' not in plan['operations'][0]

    def test_a_blocked_operation_does_not_stop_the_next_one(self, monkeypatch):
        plan = reference_plan(compare_reference(1, 4))

        result = compiled(monkeypatch, plan, baseline=baseline_of(9, 4))

        assert result['blockers'] == [self.blocker()]
        assert result['operations'][1]['prepared_data_hex'] == '00000009'

    @pytest.mark.parametrize('first', ['other-inline', 'other-source', 'other-name'])
    def test_an_operation_that_is_left_alone_does_not_stop_the_next_one(self, monkeypatch, first):
        skipped = {'other-inline': compare_reference(0, 4, inline='00000001'),
                   'other-source': compare_reference(0, 4, source='product'),
                   'other-name': compare_reference(0, 4, name='LdCtrlWriteProp')}[first]
        plan = plan_of(skipped, compare_reference(1))

        result = compiled(monkeypatch, plan, baseline=baseline_of(9))

        assert result['operations'][1]['prepared_data_hex'] == '00000009'
        assert 'prepared_data_hex' not in result['operations'][0]

    def test_a_comparison_of_another_property_does_not_stop_the_next_one(self, monkeypatch):
        plan = plan_of(compare_reference(0, request=request_of(5, 8)), compare_reference(1))

        result = compiled(monkeypatch, plan, baseline=baseline_of(9))

        assert result['operations'][1]['prepared_data_hex'] == '00000009'

    def test_the_baseline_is_looked_up_per_object(self, monkeypatch):
        plan = reference_plan(compare_reference(1, 4))

        result = compiled(monkeypatch, plan, baseline=baseline_of(7, 4) | baseline_of(9))

        assert [o['prepared_data_hex'] for o in result['operations']] == ['00000009', '00000007']

    def test_a_blocker_of_an_object_names_the_operation_index(self, monkeypatch):
        plan = compiled(monkeypatch, reference_plan(index=7, object_index=4), baseline={})

        assert plan['blockers'] == [self.blocker(4, 7)]


class TestZeroReference:
    """A product without second program may compare the reference of its absent second program against zero."""

    def second(self, *extra, expected=None, **kwargs):
        context = {'expected_ap2': expected} if expected != 'unset' else {}
        return reference_plan(*extra, partial_context=context, **kwargs)

    def zero(self):
        return {SECOND_OBJECT: bytes(4)}

    def test_a_zero_reference_is_allowed_for_an_absent_second_program(self, monkeypatch):
        plan = compiled(monkeypatch, self.second(), baseline=self.zero())

        assert plan['blockers'] == []
        assert plan['operations'][0]['prepared_data_hex'] == ZERO

    def test_a_zero_reference_is_refused_without_context(self, monkeypatch):
        plan = compiled(monkeypatch, reference_plan(), baseline=self.zero())

        assert len(plan['blockers']) == 1

    def test_an_unknown_second_program_is_no_absent_one(self, monkeypatch):
        plan = compiled(monkeypatch, self.second(expected='unset'), baseline=self.zero())

        assert len(plan['blockers']) == 1

    def test_a_present_second_program_needs_a_nonzero_reference(self, monkeypatch):
        ap2 = {'manufacturer': 1, 'number': 2, 'version': 3}

        plan = compiled(monkeypatch, self.second(expected=ap2), baseline=self.zero())

        assert len(plan['blockers']) == 1

    def test_the_zero_reference_is_only_for_an_object_of_type_4(self, monkeypatch):
        plan = compiled(monkeypatch, self.second(object_index=APPLICATION_OBJECT), baseline=self.zero() | {4: bytes(4)})

        assert len(plan['blockers']) == 1

    def test_an_object_of_unknown_type_gets_no_zero_reference(self, monkeypatch):
        app = with_mask(system_b(), hawk(objects=[(0, 0)]))

        plan = compiled(monkeypatch, self.second(), baseline=self.zero(), app=app)

        assert len(plan['blockers']) == 1

    def test_a_loaded_segment_of_the_object_needs_a_real_reference(self, monkeypatch):
        loaded = op('LdCtrlRelSegment', 1, {'LsmIdx': str(SECOND_OBJECT), 'Size': '4'})

        plan = compiled(monkeypatch, self.second(loaded), baseline=self.zero())

        assert len(plan['blockers']) == 1

    def test_a_segment_of_another_object_does_not_matter(self, monkeypatch):
        loaded = op('LdCtrlRelSegment', 1, {'LsmIdx': str(APPLICATION_OBJECT), 'Size': '4'})

        plan = compiled(monkeypatch, self.second(loaded), baseline=self.zero())

        assert plan['blockers'] == []

    def test_a_segment_without_object_does_not_matter(self, monkeypatch):
        plan = compiled(monkeypatch, self.second(op('LdCtrlRelSegment', 1, {})), baseline=self.zero())

        assert plan['blockers'] == []

    @pytest.mark.parametrize('index', [0, 1, 2, 3])
    def test_a_segment_without_object_matches_no_object_index(self, monkeypatch, index):
        app = with_mask(system_b(), hawk(objects=[(0, 0), (index + 1, 4)]))
        plan = self.second(op('LdCtrlRelSegment', 9, {}), object_index=index + 1)

        result = compiled(monkeypatch, plan, baseline={index + 1: bytes(4)}, app=app)

        assert result['blockers'] == []

    def test_another_operation_on_the_object_does_not_count_as_a_segment(self, monkeypatch):
        other = op('LdCtrlLoad', 1, {'LsmIdx': str(SECOND_OBJECT)})

        plan = compiled(monkeypatch, self.second(other), baseline=self.zero())

        assert plan['blockers'] == []

    def test_the_zero_reference_keeps_the_upper_bound(self, monkeypatch):
        plan = compiled(monkeypatch, self.second(), baseline=baseline_of(1 << 20))

        assert len(plan['blockers']) == 1

    def test_a_real_reference_is_fine_in_the_same_context(self, monkeypatch):
        plan = compiled(monkeypatch, self.second(), baseline=baseline_of((1 << 20) - 1))

        assert plan['blockers'] == []


class TestMcbPreparation:
    def mcb(self, **extra):
        return write_property(0, SECOND_OBJECT, 27, bytes(8), **extra)

    def prepared(self, monkeypatch, plan, *, contract='contract', result=None, error=None):
        calls = []

        def prepare(given, contract_):
            calls.append((given, contract_))
            if error:
                raise error
            return result if result is not None else (dict(given, prepared=True), ['record'])

        self.fake = install_pipeline(monkeypatch, plan, contract=contract)
        monkeypatch.setattr(partial, 'prepare_mcb_plan', prepare)
        return calls

    def test_a_plan_without_mcb_write_is_not_prepared(self, monkeypatch):
        calls = self.prepared(monkeypatch, plan_of(write_property(0, 4, 60, b'\x01')))

        plan = compile_partial_download(product(), image_of(), mode='par')

        assert calls == [] and 'mcb_preparation' not in plan

    def test_another_property_with_the_prefix_is_not_the_mcb(self, monkeypatch):
        calls = self.prepared(monkeypatch, plan_of(write_property(0, 4, 270, b'\x01')))

        compile_partial_download(product(), image_of(), mode='par')

        assert calls == []

    def test_a_compare_of_the_mcb_is_no_write(self, monkeypatch):
        compare = op('LdCtrlCompareProp', 0, {'PropId': '27'})
        calls = self.prepared(monkeypatch, plan_of(compare))

        compile_partial_download(product(), image_of(), mode='par')

        assert calls == []

    def test_a_write_of_the_mcb_is_prepared_with_the_contract(self, monkeypatch):
        calls = self.prepared(monkeypatch, plan_of(self.mcb()), contract={'types': {}})

        plan = compile_partial_download(product(), image_of(), mode='par')

        assert plan['prepared'] is True
        assert plan['mcb_preparation'] == ['record']
        assert [c[1] for c in calls] == [{'types': {}}]

    def test_the_contract_is_derived_from_the_product_and_the_original_image(self, monkeypatch):
        self.prepared(monkeypatch, plan_of(self.mcb()))
        app, image = product(), image_of()

        compile_partial_download(app, image, mode='par')

        assert [s for s in self.fake.stages if s[0] == 'contract_or_none'] == [('contract_or_none', app, image)]

    def test_the_prepared_plan_is_made_from_the_bound_plan(self, monkeypatch):
        calls = self.prepared(monkeypatch, plan_of(self.mcb()))

        compile_partial_download(product(), image_of(), mode='par')

        assert calls[0][0]['trace'] == ['load', 'absolute', 'tasks']

    def test_a_missing_contract_is_a_blocker(self, monkeypatch):
        calls = self.prepared(monkeypatch, plan_of(self.mcb()), contract=None)

        plan = compile_partial_download(product(), image_of(), mode='par')

        assert calls == []
        assert [b['code'] for b in plan['blockers']] == ['partial_mcb_preparation_failed']
        assert plan['resource_binding_complete'] is False

    def test_a_refused_preparation_is_a_blocker_with_its_reason(self, monkeypatch):
        self.prepared(monkeypatch, plan_of(self.mcb()), error=ValueError('the buffer is too long'))

        plan = compile_partial_download(product(), image_of(), mode='par')

        assert plan['blockers'] == [{'code': 'partial_mcb_preparation_failed', 'detail': 'the buffer is too long'}]
        assert plan['resource_binding_complete'] is False
        assert 'mcb_preparation' not in plan

    def test_a_refused_preparation_keeps_the_plan_closed(self, monkeypatch):
        self.prepared(monkeypatch, plan_of(self.mcb()), error=ValueError('no'))

        plan = compile_partial_download(product(), image_of(), mode='par')

        assert (plan['executable'], plan['baseline_freshness_proven']) == (False, False)

    def test_another_error_is_not_swallowed(self, monkeypatch):
        self.prepared(monkeypatch, plan_of(self.mcb()), error=KeyError('x'))

        with pytest.raises(KeyError):
            compile_partial_download(product(), image_of(), mode='par')

    def test_the_preparation_is_decided_after_the_reference_baseline(self, monkeypatch):
        calls = self.prepared(monkeypatch, plan_of(compare_reference(0), self.mcb() | {'index': 1}))

        compile_partial_download(product(), image_of(), mode='par', baseline=baseline_of(9))

        assert calls[0][0]['operations'][0]['prepared_data_hex'] == '00000009'


PROFILE = {'application_object': APPLICATION_OBJECT, 'contract': {'properties': {}}, 'modes': ['par']}


class Offline:
    """Fake source, profile and stages for `PartialExecution.candidate`; `image` is what the archive holds."""

    def __init__(self, monkeypatch, image=None, *, profile=PROFILE, rebuilt=None):
        self.image = image or image_of()
        self.rebuilt, self.built, self.sources, self.stages = rebuilt, [], 0, []
        self.apps, self.asked = [], []  # the product that each stage was given, and the profile questions
        monkeypatch.setattr(PartialExecution, 'source', lambda execution: self.source())
        monkeypatch.setattr(partial, 'partial_profile', lambda app, image: self.ask(app, image, profile))
        monkeypatch.setattr(partial, 'build_resources', self.resources)
        monkeypatch.setattr(partial, 'compile_partial_download', self.compile)
        monkeypatch.setattr('knxplain.configuration.image.build_image', self.build_image)

    def source(self):
        self.sources += 1
        return 'app', copy.deepcopy(self.image), {'properties': {(4, 13): 'original'}}

    def ask(self, app, image, profile):
        self.asked.append((app, copy.deepcopy(image)))
        return profile

    def resources(self, app, image, **options):
        self.apps.append(('resources', app))
        self.stages.append(('resources', copy.deepcopy(image), options))
        return {'resources': True}

    def compile(self, app, image, *, mode, **options):
        self.apps.append(('compile', app))
        self.stages.append(('compile', mode, copy.deepcopy(image)))
        return {'plan': mode}

    def build_image(self, app, snapshot, values, **options):
        self.built.append((app, snapshot, values, options))
        return copy.deepcopy(self.rebuilt)


def execution(mode='par', **options):
    return PartialExecution(b'archive', mode, **options)


def patched(image, offset, value):
    data = bytearray(bytes.fromhex(image['segments'][0]['data_hex']))
    data[offset] = value
    return segment(bytes(data))


class TestCandidate:
    def test_without_changes_the_candidate_is_the_archive_image_with_plan_and_digest(self, monkeypatch):
        Offline(monkeypatch)

        image = execution().candidate()

        assert image['bound_load_plan'] == {'plan': 'par'}
        assert image['download_resources'] == {'resources': True}
        assert image['sha256'] == digest({k: v for k, v in image.items() if k != 'sha256'})

    def test_the_resources_and_the_plan_are_built_from_the_final_image(self, monkeypatch):
        offline = Offline(monkeypatch)

        execution(patches=((1, 9),)).candidate()

        (_, resource_image, options), (_, mode, plan_image) = offline.stages
        assert options == {'captured_identities': True}
        assert resource_image['segments'][0]['data_hex'] == '01090304'
        assert (mode, plan_image['segments'][0]['data_hex']) == ('par', '01090304')

    def test_every_stage_gets_the_product_of_the_archive(self, monkeypatch):
        offline = Offline(monkeypatch)

        execution().candidate()

        assert offline.apps == [('resources', 'app'), ('compile', 'app')]
        assert [a for a, _ in offline.asked] == ['app']

    def test_the_profile_is_asked_for_the_image_that_is_changed(self, monkeypatch):
        offline = Offline(monkeypatch)

        execution(patches=((1, 9),)).candidate()

        [(_, image)] = offline.asked
        assert image['segments'][0]['data_hex'] == '01020304'

    def test_a_stale_digest_of_the_archive_is_replaced(self, monkeypatch):
        Offline(monkeypatch, image_of() | {'sha256': 'stale'})

        image = execution().candidate()

        assert image['sha256'] != 'stale'
        assert image['sha256'] == digest({k: v for k, v in image.items() if k != 'sha256'})

    def test_a_byte_change_is_written_into_the_parameter_segment(self, monkeypatch):
        Offline(monkeypatch)

        data = execution(patches=((0, 255), (3, 0))).candidate()['segments'][0]

        assert data['data_hex'] == 'ff020300'
        assert data['sha256'] == hashlib.sha256(bytes.fromhex('ff020300')).hexdigest()

    def test_the_candidate_differs_when_a_byte_differs(self, monkeypatch):
        Offline(monkeypatch)

        assert execution().candidate()['sha256'] != execution(patches=((0, 9),)).candidate()['sha256']

    @pytest.mark.parametrize('offset', [0, 3])
    @pytest.mark.parametrize('value', [0, 255])
    def test_the_bounds_of_a_byte_change_are_allowed(self, monkeypatch, offset, value):
        Offline(monkeypatch)

        data = execution(patches=((offset, value),)).candidate()['segments'][0]['data_hex']

        assert data[2 * offset:2 * offset + 2] == f'{value:02x}'

    @pytest.mark.parametrize('patch', [(-1, 0), (4, 0), (0, -1), (0, 256), (0.0, 1), (0, 1.0), (True, 1), (0, True),
                                       (0, '1'), (0,), (0, 1, 2), ()], ids=safe_id)
    def test_an_invalid_byte_change_is_refused(self, monkeypatch, patch):
        Offline(monkeypatch)

        with refused():
            execution(patches=(patch,)).candidate()

    @pytest.mark.parametrize('make', [lambda: [0, 1], lambda: 'ab', lambda: {0: 1}, lambda: None, lambda: 7],
                             ids=['list', 'text', 'dict', 'none', 'integer'])
    def test_a_change_that_is_no_tuple_is_refused(self, monkeypatch, make):
        Offline(monkeypatch)

        with refused():
            execution(patches=(make(),)).candidate()

    def test_two_changes_of_one_byte_are_refused(self, monkeypatch):
        Offline(monkeypatch)

        with refused():
            execution(patches=((1, 5), (1, 6))).candidate()

    def test_changes_of_different_bytes_are_accepted(self, monkeypatch):
        Offline(monkeypatch)

        assert execution(patches=((1, 5), (2, 6))).candidate()['segments'][0]['data_hex'] == '01050604'

    def test_a_group_download_takes_no_byte_changes(self, monkeypatch):
        Offline(monkeypatch)

        with refused():
            execution('grp', patches=((0, 1),)).candidate()

    def test_patches_in_a_list_are_refused(self, monkeypatch):
        Offline(monkeypatch)

        with refused():
            execution(patches=[(0, 1)]).candidate()

    def test_a_group_download_without_changes_is_fine(self, monkeypatch):
        Offline(monkeypatch)

        assert execution('grp').candidate()['bound_load_plan'] == {'plan': 'grp'}

    def test_a_product_without_proven_profile_is_refused(self, monkeypatch):
        Offline(monkeypatch, profile=None)

        with refused():
            execution().candidate()

    @pytest.mark.parametrize('count', [0, 2])
    def test_the_parameter_area_must_be_unique(self, monkeypatch, count):
        image = image_of(segments=[segment(id=f'seg-{n}') for n in range(count)])
        Offline(monkeypatch, image)

        with refused():
            execution().candidate()

    def test_the_segment_of_the_application_object_is_the_one_that_is_changed(self, monkeypatch):
        image = image_of(segments=[segment(object_index=9, id='first'), segment(), segment(offset=8, id='later')])
        Offline(monkeypatch, image)

        result = execution(patches=((0, 7),)).candidate()['segments']

        assert [s['data_hex'] for s in result] == ['01020304', '07020304', '01020304']


class TestRebuiltCandidate:
    """Parameter values and table configuration enter through `build_image`; byte changes may only add to them."""

    def rebuilt(self, data=DEFAULT_DATA):
        return image_of(segments=[segment(data)]) | {'marker': 'rebuilt'}

    def test_without_values_or_tables_the_image_is_not_built_again(self, monkeypatch):
        offline = Offline(monkeypatch)

        execution().candidate()

        assert offline.built == []

    def test_parameter_values_build_the_image_from_the_reading(self, monkeypatch):
        offline = Offline(monkeypatch, rebuilt=self.rebuilt())

        image = execution(parameter_values_json='{"p": 1}').candidate()

        app, snapshot, values, options = offline.built[0]
        assert image['marker'] == 'rebuilt'
        assert (app, values) == ('app', {'p': 1})
        assert snapshot == offline.image['source_snapshot']
        assert options == {'address': '1.1.5', 'product_sha256': 'cd' * 32, 'load_context': None,
                           'table_configuration': None}

    def test_the_load_context_of_the_archive_is_kept(self, monkeypatch):
        image = image_of() | {'load_context': {'sparse_transfer': True}}
        offline = Offline(monkeypatch, image, rebuilt=self.rebuilt())

        execution(parameter_values_json='{"p": 1}').candidate()

        assert offline.built[0][3]['load_context'] == {'sparse_transfer': True}

    def test_a_table_configuration_is_handed_over_as_data(self, monkeypatch):
        offline = Offline(monkeypatch, rebuilt=self.rebuilt())

        execution('grp', table_configuration_json='{"links": [1]}').candidate()

        assert offline.built[0][2:] == ({}, offline.built[0][3])
        assert offline.built[0][3]['table_configuration'] == {'links': [1]}

    @pytest.mark.parametrize('mode', ['grp', 'par,grp'])
    def test_tables_belong_to_the_group_modes(self, monkeypatch, mode):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        assert execution(mode, table_configuration_json='{"a": 1}').candidate()['marker'] == 'rebuilt'

    def test_tables_outside_the_selected_groups_are_refused(self, monkeypatch):
        offline = Offline(monkeypatch, rebuilt=self.rebuilt())

        with refused():
            execution('par', table_configuration_json='{"a": 1}').candidate()

        assert offline.built == []

    def test_parameter_values_with_tables_need_no_group_check_for_par_values(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        assert execution('par,grp', table_configuration_json='{"a": 1}',
                         parameter_values_json='{"p": 1}').candidate()['marker'] == 'rebuilt'

    def test_parameter_values_are_not_possible_in_group_mode(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        with refused():
            execution('grp', parameter_values_json='{"p": 1}').candidate()

    @pytest.mark.parametrize('mode', ['par', 'par,grp'])
    def test_parameter_values_are_possible_in_the_other_modes(self, monkeypatch, mode):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        assert execution(mode, parameter_values_json='{"p": 1}').candidate()['marker'] == 'rebuilt'

    def test_an_empty_value_set_in_group_mode_is_no_parameter_change(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        assert execution('grp', parameter_values_json='{}').candidate()['marker'] == 'rebuilt'

    def test_a_rebuilt_segment_equal_to_the_baseline_plus_changes_is_accepted(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt(bytes.fromhex('01090304')))

        image = execution(table_configuration_json='{"a": 1}', mode='par,grp', patches=((1, 9),)).candidate()

        assert image['segments'][0]['data_hex'] == '01090304'

    def test_a_rebuilt_segment_that_the_changes_do_not_explain_is_refused(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt(bytes.fromhex('01020305')))

        with refused():
            execution('par,grp', table_configuration_json='{"a": 1}').candidate()

    def test_changes_that_do_not_reach_the_rebuilt_segment_are_refused(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        with refused():
            execution('par,grp', table_configuration_json='{"a": 1}', patches=((1, 9),)).candidate()

    def test_changes_next_to_explicit_values_are_a_conflict(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        with refused():
            execution(parameter_values_json='{"p": 1}', patches=((1, 9),)).candidate()

    def test_a_change_that_repeats_the_built_byte_is_no_conflict(self, monkeypatch):
        Offline(monkeypatch, rebuilt=self.rebuilt())

        image = execution(parameter_values_json='{"p": 1}', patches=((0, 1),)).candidate()

        assert image['segments'][0]['data_hex'] == '01020304'

    def test_the_candidate_stays_without_patches_when_nothing_is_rebuilt(self, monkeypatch):
        Offline(monkeypatch)

        assert execution().candidate()['segments'][0]['data_hex'] == '01020304'


class TestSparseCandidate:
    def image(self, source=DEFAULT_DATA, current=DEFAULT_DATA):
        image = image_of(segments=[segment(current)])
        image['source_snapshot']['segments'] = [captured_segment(b'\xaa' * 4, id='other'), captured_segment(source)]
        return image

    def test_the_mask_marks_the_bytes_that_differ_from_the_reading(self, monkeypatch):
        Offline(monkeypatch, self.image(bytes.fromhex('01000304'), bytes.fromhex('01020304')))

        mask = execution(sparse=True).candidate()['segments'][0]['write_mask_hex']

        assert mask == '00ff0000'

    def test_a_patched_byte_that_equals_the_reading_is_masked_out(self, monkeypatch):
        Offline(monkeypatch, self.image())

        mask = execution(patches=((1, 2), (3, 9)), sparse=True).candidate()['segments'][0]['write_mask_hex']

        assert mask == '000000ff'

    def test_without_the_flag_no_mask_is_made(self, monkeypatch):
        Offline(monkeypatch, self.image())

        assert 'write_mask_hex' not in execution(patches=((0, 9),)).candidate()['segments'][0]

    def test_the_sparse_mask_belongs_to_the_digest(self, monkeypatch):
        Offline(monkeypatch, self.image())

        assert execution(sparse=True).candidate()['sha256'] != execution(sparse=False).candidate()['sha256']

    @pytest.mark.parametrize('mode', ['par', 'par,grp'])
    def test_the_parameter_modes_may_transfer_sparsely(self, monkeypatch, mode):
        Offline(monkeypatch, self.image())

        assert execution(mode, sparse=True).candidate()['segments'][0]['write_mask_hex'] == '00000000'

    def test_a_group_download_cannot_transfer_sparsely(self, monkeypatch):
        Offline(monkeypatch, self.image())

        with refused():
            execution('grp', sparse=True).candidate()

    def test_a_segment_of_another_size_than_the_reading_is_refused(self, monkeypatch):
        Offline(monkeypatch, self.image(source=b'\x01\x02\x03'))

        with refused():
            execution(sparse=True).candidate()

    def test_a_segment_that_the_reading_lacks_is_an_error(self, monkeypatch):
        image = self.image()
        image['source_snapshot']['segments'] = [captured_segment(id='other')]
        Offline(monkeypatch, image)

        with pytest.raises(StopIteration):
            execution(sparse=True).candidate()

    def test_the_reading_is_taken_from_a_fresh_source(self, monkeypatch):
        offline = Offline(monkeypatch, self.image(bytes.fromhex('00000000')))

        image = execution(patches=((0, 5),), sparse=True).candidate()

        assert image['segments'][0]['write_mask_hex'] == 'ffffffff'
        assert offline.sources == 2


class TestBaselinePlusChanges:
    def image(self, data=DEFAULT_DATA, id=SEGMENT_ID):
        return image_of(segments=[segment(data, id=id)])

    def test_the_baseline_with_the_changes_must_give_the_segment(self):
        baseline = {'segments': [segment(b'\xaa' * 4, id='other'), segment()]}

        execution(patches=((0, 9), (3, 7)))._require_baseline_plus_patches(baseline, segment(bytes.fromhex('09020307')))

    def test_a_segment_with_another_byte_is_refused(self):
        baseline = {'segments': [segment()]}

        with refused():
            execution(patches=((0, 9),))._require_baseline_plus_patches(baseline, segment(bytes.fromhex('09020305')))

    def test_a_missing_change_is_refused(self):
        with refused():
            execution()._require_baseline_plus_patches({'segments': [segment()]}, segment(bytes.fromhex('09020304')))

    def test_the_baseline_is_the_segment_of_the_same_id(self):
        baseline = {'segments': [segment(b'\xaa' * 4, id='other'), segment()]}

        with refused():
            execution()._require_baseline_plus_patches(baseline, segment(b'\xaa' * 4))

    def test_the_baseline_of_the_caller_is_not_changed(self):
        baseline = {'segments': [segment()]}

        execution(patches=((0, 9),))._require_baseline_plus_patches(baseline, segment(bytes.fromhex('09020304')))

        assert baseline['segments'][0]['data_hex'] == '01020304'


def archive_of(program=''):
    """An archive whose product file holds a System B application; `program` adds attributes to its program."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as outer:
        outer.writestr('product.knxprod', knxprod(product_xml(mask='MV-07B0', program=program)))
    return buffer.getvalue()


class TestSource:
    def stub(self, monkeypatch, image, contract='contract'):
        self.opened = []
        monkeypatch.setattr('knxplain.downloads.candidate.archive_input',
                            lambda raw: self.opened.append(raw) or (image, contract))

    def test_the_archive_of_the_execution_is_opened(self, monkeypatch):
        self.stub(monkeypatch, self.image())
        raw = archive_of()

        PartialExecution(raw, 'par').source()

        assert self.opened == [raw]

    def image(self, **extra):
        return {'application': APP, 'security_mode_required': 'off'} | extra

    def test_the_application_comes_from_the_product_file_of_the_archive(self, monkeypatch):
        self.stub(monkeypatch, self.image())

        app, image, contract = PartialExecution(archive_of(), 'par').source()

        assert app.program.get('MaskVersion') == 'MV-07B0'
        assert contract == 'contract'
        assert image == self.image()

    @pytest.mark.parametrize('mode', ['par', 'grp', 'par,grp'])
    def test_the_three_partial_modes_are_accepted(self, monkeypatch, mode):
        self.stub(monkeypatch, self.image())

        assert PartialExecution(archive_of(), mode).source()[2] == 'contract'

    @pytest.mark.parametrize('mode', ['full', '', 'PAR'])
    def test_another_mode_is_refused(self, monkeypatch, mode):
        self.stub(monkeypatch, self.image())

        with refused():
            PartialExecution(archive_of(), mode).source()

    def test_an_archive_without_contract_is_refused(self, monkeypatch):
        self.stub(monkeypatch, self.image(), contract=None)

        with refused():
            PartialExecution(archive_of(), 'par').source()

    def test_an_empty_contract_is_still_a_contract(self, monkeypatch):
        self.stub(monkeypatch, self.image(), contract={})

        assert PartialExecution(archive_of(), 'par').source()[2] == {}

    @pytest.mark.parametrize('flag', ['true', '1'])
    @pytest.mark.parametrize('security', [None, 'on', 'unknown', ''])
    def test_a_secure_product_needs_the_stored_security_check(self, monkeypatch, flag, security):
        image = self.image()
        image['security_mode_required'] = security
        self.stub(monkeypatch, image)

        with refused():
            PartialExecution(archive_of(f'IsSecureEnabled="{flag}"'), 'par').source()

    def test_a_secure_product_with_the_security_check_off_is_accepted(self, monkeypatch):
        self.stub(monkeypatch, self.image())

        app, _, _ = PartialExecution(archive_of('IsSecureEnabled="true"'), 'par').source()

        assert app.program.get('IsSecureEnabled') == 'true'

    def test_an_image_without_the_security_entry_of_a_secure_product_is_refused(self, monkeypatch):
        image = self.image()
        del image['security_mode_required']
        self.stub(monkeypatch, image)

        with refused():
            PartialExecution(archive_of('IsSecureEnabled="true"'), 'par').source()

    @pytest.mark.parametrize('security', [None, 'on'])
    def test_a_product_without_security_needs_no_check(self, monkeypatch, security):
        image = self.image()
        image['security_mode_required'] = security
        self.stub(monkeypatch, image)

        assert PartialExecution(archive_of('IsSecureEnabled="false"'), 'par').source()[1] == image


class TestContract:
    def prepare(self, monkeypatch, *, candidate=None):
        original = image_of()
        compiled_for = []
        monkeypatch.setattr(PartialExecution, 'source', lambda self: ('app', copy.deepcopy(original),
                                                                      {'properties': {(0, 1): 'base'}, 'x': 1}))
        monkeypatch.setattr(PartialExecution, 'candidate', lambda self: candidate or {'bound_load_plan': 'candidate'})
        self.apps = []

        def compile_for(app, image, *, mode, **options):
            self.apps.append(app)
            compiled_for.append((mode, image['segments'][0]['data_hex']))
            return 'plan-' + mode

        def typed(app, image):
            self.apps.append(app)
            return {'properties': {('typed', image['bound_load_plan']): True}}

        monkeypatch.setattr(partial, 'compile_partial_download', compile_for)
        monkeypatch.setattr(partial, 'typed_contract', typed)
        return compiled_for

    def test_the_product_of_the_archive_goes_into_every_stage(self, monkeypatch):
        self.prepare(monkeypatch)

        execution().contract()

        assert self.apps == ['app', 'app', 'app']

    def test_the_contract_adds_the_typed_properties_of_the_candidate_and_of_the_parameter_plan(self, monkeypatch):
        self.prepare(monkeypatch)

        contract = execution('grp').contract()

        assert contract['properties'] == {(0, 1): 'base', ('typed', 'candidate'): True, ('typed', 'plan-par'): True}
        assert contract['x'] == 1

    def test_the_parameter_plan_is_compiled_for_the_parameter_mode_of_the_original_image(self, monkeypatch):
        compiled_for = self.prepare(monkeypatch)

        execution('grp', patches=((0, 9),)).contract()

        assert compiled_for == [('par', '01020304')]

    def test_the_original_image_of_the_source_is_not_changed_by_the_parameter_plan(self, monkeypatch):
        self.prepare(monkeypatch)

        contract = execution().contract()

        assert 'bound_load_plan' not in contract


class TestValidate:
    def adapter(self, cls):
        return cls.__new__(cls)

    def prepare(self, monkeypatch, *, candidate='image', contract='contract'):
        monkeypatch.setattr(PartialExecution, 'candidate', lambda self: candidate)
        monkeypatch.setattr(PartialExecution, 'contract', lambda self: contract)

    @pytest.mark.parametrize('cls', [SimulatorAdapter, ConnectedManagementAdapter])
    def test_an_unchanged_local_context_is_accepted(self, monkeypatch, cls):
        self.prepare(monkeypatch)

        assert execution().validate('image', self.adapter(cls), 'contract') is None

    @pytest.mark.parametrize('cls', [SimulatorAdapter, ConnectedManagementAdapter])
    def test_a_subclass_of_a_local_adapter_is_not_a_local_adapter(self, monkeypatch, cls):
        self.prepare(monkeypatch)
        sub = type('Sub', (cls,), {})

        with refused():
            execution().validate('image', self.adapter(sub), 'contract')

    def test_another_adapter_is_refused(self, monkeypatch):
        self.prepare(monkeypatch)

        with refused():
            execution().validate('image', object(), 'contract')

    def test_a_changed_image_is_refused(self, monkeypatch):
        self.prepare(monkeypatch)

        with refused():
            execution().validate('changed', self.adapter(SimulatorAdapter), 'contract')

    def test_a_changed_contract_is_refused(self, monkeypatch):
        self.prepare(monkeypatch)

        with refused():
            execution().validate('image', self.adapter(SimulatorAdapter), 'changed')


class TestRealPipeline:
    """No fake stage: the real compiler binds a product without load steps. It stays closed and unwritten."""

    def test_a_trivial_product_gives_a_closed_plan(self):
        app = plan_app(procedure(ctrl('Connect', AppliesTo='par')), mask='MV-07B0')
        image = {'segments': [], 'source_snapshot': {'mask': '0x07B0'}, 'address': '1.1.5'}

        plan = compile_partial_download(app, image, mode='par')

        assert (plan['executable'], plan['written'], plan['baseline_freshness_proven']) == (False, False, False)
        assert plan['mode'] == 'par'
        assert plan['resource_binding_complete'] is False
        assert 'partial_preliminaries_required' in [b['code'] for b in plan['blockers']]
