"""Fresh observations and retention checks of a partial download in the shared offline workflow.

The engine is a fake with a device in memory (`PartialEngine`); the transfers are planned by the real code of
`resources.plan_relative_transfer`. Nothing is sent to a bus."""
import asyncio
import copy

import pytest

from configuration.conftest import refused
from downloads.partial_images import (PartialEngine, compare_reference, load_event, op, plan_of, record, request_of,
                                      write_property)
from knxplain.downloads import partial_runtime
from knxplain.downloads.engine import SimulationError
from knxplain.downloads.partial_runtime import (begin, capture_baseline, has_mcb, observe,
                                                require_outside_writes_covered, validate_template, verify_retention)
from knxplain.transport.apdu import APDUCapacity

REFERENCE_4 = bytes.fromhex('00000100')
REFERENCE_5 = bytes.fromhex('00000200')
IDENTITY_4 = bytes.fromhex('0083' '0b5e' '0b')
IDENTITY_5 = bytes.fromhex('0083' '0b5f' '02')
DATA = bytes.fromhex('01020304')


def run(coroutine):
    return asyncio.run(coroutine)


def device(**changes):
    """Device values of both program objects: state, identity and table reference."""
    props = {(40, 5): b'\x03', (50, 5): b'\x01', (40, 13): IDENTITY_4, (50, 13): IDENTITY_5,
             (40, 7): REFERENCE_4, (50, 7): REFERENCE_5}
    return props | changes


def relative_write(index, ref, raw=DATA, *, offset=0, size=None, **extra):
    return op('LdCtrlWriteRelMem', index, {'ObjIdx': str(ref), 'Size': str(size or len(raw))},
              target={'kind': 'runtime_table_reference'},
              image_bindings=[{'offset': offset, 'size': len(raw), 'data_hex': raw.hex()}], **extra)


def segment_of(index, ref, size=len(DATA), **extra):
    return op('LdCtrlRelSegment', index, {'LsmIdx': str(ref), 'Size': str(size)}, **extra)


def original_plan(*, objects=(4, 5)):
    """The archived plan: a segment and a transfer per program object."""
    operations = []
    for ref in objects:
        operations += [segment_of(len(operations), ref), relative_write(len(operations) + 1, ref)]
    return {'bound_load_plan': plan_of(*operations)}


def partial_engine(*, mcb=(), **kwargs):
    engine = PartialEngine(props=device(), mcb=mcb, **kwargs)
    engine.put(0x100, DATA)
    engine.put(0x200, DATA)
    return engine


class TestValidateTemplate:
    def engine(self, *blockers, operations=()):
        plan = plan_of(*operations, blockers=blockers)
        return type('Engine', (), {'image': {'bound_load_plan': plan}})()

    def test_a_plan_without_blockers_is_valid(self):
        assert validate_template(self.engine()) is None

    @pytest.mark.parametrize('code', ['partial_preliminaries_required', 'partial_reference_baseline_required'])
    def test_the_two_awaited_blockers_are_allowed(self, code):
        assert validate_template(self.engine({'code': code})) is None

    def test_an_unbound_table_reference_comparison_is_allowed(self):
        engine = self.engine({'code': 'profile_image_property_unbound', 'index': 0},
                             operations=[compare_reference(0)])

        assert validate_template(engine) is None

    def test_the_operation_is_looked_up_by_the_index_of_the_blocker(self):
        engine = self.engine({'code': 'profile_image_property_unbound', 'index': 1},
                             operations=[write_property(0, 4, 60, b'\x01'), compare_reference(1)])

        assert validate_template(engine) is None

    def test_an_unbound_write_is_not_allowed(self):
        engine = self.engine({'code': 'profile_image_property_unbound', 'index': 0},
                             operations=[write_property(0, 4, 60, b'\x01')])

        with refused():
            validate_template(engine)

    def test_an_unbound_comparison_of_another_property_is_not_allowed(self):
        other = compare_reference(0, request=request_of(5, 8))
        engine = self.engine({'code': 'profile_image_property_unbound', 'index': 0}, operations=[other])

        with refused():
            validate_template(engine)

    def test_any_other_blocker_is_refused(self):
        with refused():
            validate_template(self.engine({'code': 'table_property_source_missing'}))

    def test_one_refused_blocker_among_allowed_ones_is_enough(self):
        allowed = {'code': 'partial_preliminaries_required'}

        with refused():
            validate_template(self.engine(allowed, {'code': 'other'}, allowed))

    def test_an_unbound_comparison_does_not_hide_a_later_blocker(self):
        engine = self.engine({'code': 'profile_image_property_unbound', 'index': 0}, {'code': 'other'},
                             operations=[compare_reference(0)])

        with refused():
            validate_template(engine)

    def test_an_awaited_blocker_does_not_hide_a_later_blocker(self):
        engine = self.engine({'code': 'partial_reference_baseline_required'}, {'code': 'other'})

        with refused():
            validate_template(engine)

    def test_the_refusal_names_the_code_of_the_blocker(self):
        with refused() as caught:
            validate_template(self.engine({'code': 'something_unresolved'}))

        assert 'something_unresolved' in str(caught.value)


class TestHasMcb:
    def test_a_declared_memory_control_table_is_found(self):
        assert has_mcb(partial_engine(mcb=(4,)), 4) is True

    def test_another_object_has_none(self):
        assert has_mcb(partial_engine(mcb=(4,)), 5) is False

    def test_another_property_is_no_memory_control_table(self):
        engine = partial_engine(contract_extra={(5, 7): {'pdt': 9, 'width': 4}})

        assert has_mcb(engine, 5) is False


class TestObserve:
    def test_the_identities_are_keyed_by_the_runtime_object(self):
        identities, _, _ = run(observe(partial_engine()))

        assert identities == {40: IDENTITY_4, 50: IDENTITY_5}

    def test_the_observations_hold_state_and_identity_of_both_programs(self):
        _, observations, _ = run(observe(partial_engine()))

        assert observations == {
            'mask_compatible': True,
            'ap1_state': 3, 'ap1': {'manufacturer': 0x0083, 'number': 0x0b5e, 'version': 0x0b},
            'ap2_state': 1, 'ap2': {'manufacturer': 0x0083, 'number': 0x0b5f, 'version': 2}}

    def test_the_state_is_the_first_byte(self):
        engine = partial_engine()
        engine.props[40, 5] = b'\x07\x09'

        assert run(observe(engine))[1]['ap1_state'] == 7

    def test_the_table_references_are_keyed_by_the_reference_of_the_profile(self):
        _, _, references = run(observe(partial_engine()))

        assert references == {4: REFERENCE_4, 5: REFERENCE_5}

    def test_the_identity_is_read_big_endian(self):
        engine = partial_engine()
        engine.props[40, 13] = bytes.fromhex('0102' '0304' '05')

        ap1 = run(observe(engine))[1]['ap1']

        assert ap1 == {'manufacturer': 0x0102, 'number': 0x0304, 'version': 5}

    @pytest.mark.parametrize('width', [0, 4, 6])
    @pytest.mark.parametrize('obj', [40, 50])
    def test_an_identity_of_another_width_is_refused(self, obj, width):
        engine = partial_engine()
        engine.props[obj, 13] = bytes(width)

        with pytest.raises(SimulationError):
            run(observe(engine))

    def test_the_identity_is_read_from_the_program_id_property(self):
        engine = partial_engine()

        run(observe(engine))

        reads = [(e[1], e[2]) for e in engine.log]
        assert (40, 13) in reads and (50, 13) in reads and (40, 5) in reads and (50, 7) in reads

    def test_nothing_but_reads_is_requested(self):
        engine = partial_engine()

        run(observe(engine))

        assert {entry[0] for entry in engine.log} == {'prop'}


class TestCaptureBaseline:
    def capture(self, engine, original=None, selected=(), references=None):
        references = {} if references is None else references
        original = original or original_plan()
        return run(capture_baseline(engine, original, set(selected), references)), references

    def test_every_relative_object_is_read_back_from_its_new_allocation(self):
        engine = partial_engine()

        baseline, _ = self.capture(engine)

        assert sorted(baseline) == [40, 50]
        assert baseline[40]['reference'] == REFERENCE_4
        assert baseline[50]['reference'] == REFERENCE_5
        assert [e for e in engine.log if e[0] == 'call'] == [
            ('call', 'MemoryRead', 0x100, 4), ('call', 'MemoryRead', 0x200, 4)]

    def test_a_request_keeps_its_plan_and_adds_the_bytes_that_were_read(self):
        engine = partial_engine()
        engine.put(0x200, bytes.fromhex('0a0b0c0d'))

        baseline, _ = self.capture(engine)

        [request] = baseline[50]['requests']
        assert request['data_hex'] == '0a0b0c0d'
        assert (request['service'], request['address'], request['count']) == ('MemoryWrite', 0x200, 4)
        assert request['expected_readback_hex'] == '01020304'

    def test_memory_above_64_kib_is_read_with_the_user_memory_service(self):
        engine = partial_engine()
        engine.props[40, 7] = bytes.fromhex('00010000')
        engine.put(0x10000, DATA)

        self.capture(engine, original_plan(objects=(4,)))

        assert ('call', 'UserMemoryRead', 0x10000, 4) in engine.log

    def test_a_long_transfer_is_read_in_blocks_of_the_capacity(self):
        engine = partial_engine(capacity=APDUCapacity(16, 16))
        raw = bytes(range(40))
        engine.put(0x100, raw)
        plan = {'bound_load_plan': plan_of(segment_of(0, 4, 40), relative_write(1, 4, raw))}

        baseline, _ = self.capture(engine, plan)

        counts = [e[3] for e in engine.log if e[0] == 'call']
        assert sum(counts) == 40 and len(counts) > 1
        assert b''.join(bytes.fromhex(r['data_hex']) for r in baseline[40]['requests']) == raw

    def test_the_references_of_the_caller_are_filled_in(self):
        _, references = self.capture(partial_engine())

        assert references == {4: REFERENCE_4, 5: REFERENCE_5}

    def test_the_allocation_is_recorded_for_the_engine(self):
        engine = partial_engine()

        self.capture(engine)

        assert engine.allocations == {40: (0x100, 4, REFERENCE_4), 50: (0x200, 4, REFERENCE_5)}

    def test_the_size_of_the_allocation_comes_from_the_relative_segment(self):
        engine = partial_engine()
        plan = {'bound_load_plan': plan_of(segment_of(0, 4, 16), relative_write(1, 4))}

        self.capture(engine, plan)

        assert engine.allocations[40] == (0x100, 16, REFERENCE_4)

    def test_a_prepared_size_wins_over_the_size_of_the_source(self):
        engine = partial_engine()
        segment = segment_of(0, 4, 16, prepared_attributes={'LsmIdx': '4', 'Size': '32'})
        plan = {'bound_load_plan': plan_of(segment, relative_write(1, 4))}

        self.capture(engine, plan)

        assert engine.allocations[40] == (0x100, 32, REFERENCE_4)

    def test_a_selected_object_must_equal_the_archived_source(self):
        engine = partial_engine()
        engine.put(0x100, bytes.fromhex('01020305'))

        with pytest.raises(SimulationError):
            self.capture(engine, selected={40})

    def test_a_selected_object_that_equals_the_source_is_marked(self):
        baseline, _ = self.capture(partial_engine(), selected={40})

        assert baseline[40]['selected'] is True
        assert baseline[50]['selected'] is False

    def test_an_object_that_is_not_selected_may_differ_and_is_retained_as_found(self):
        engine = partial_engine()
        engine.put(0x200, bytes.fromhex('ffffffff'))

        baseline, _ = self.capture(engine, selected={40})

        assert baseline[50]['requests'][0]['data_hex'] == 'ffffffff'

    def test_an_operation_that_is_no_relative_write_is_skipped_and_the_next_one_is_read(self):
        engine = partial_engine()
        operations = [segment_of(0, 4), op('LdCtrlConnect', 1), relative_write(2, 4), op('LdCtrlRestart', 3),
                      segment_of(4, 5), relative_write(5, 5)]

        baseline, _ = self.capture(engine, {'bound_load_plan': plan_of(*operations)})

        assert sorted(baseline) == [40, 50]

    def test_the_memory_control_table_is_read_for_an_object_that_has_one(self):
        engine = partial_engine(mcb=(5,))

        baseline, _ = self.capture(engine)

        assert baseline[50]['mcb'] is True and baseline[40]['mcb'] is False
        assert [e for e in engine.log if e[0] == 'loaded_mcb'] == [('loaded_mcb', 50, None)]

    def test_no_memory_control_table_is_read_without_declaration(self):
        engine = partial_engine()

        self.capture(engine)

        assert [e for e in engine.log if e[0] == 'loaded_mcb'] == []

    def test_the_reference_is_read_again_for_every_object(self):
        engine = partial_engine()

        self.capture(engine)

        assert [(e[1], e[2]) for e in engine.log if e[0] == 'prop'] == [(40, 7), (50, 7)]

    def test_the_memory_is_read_after_the_reference_of_its_object(self):
        engine = partial_engine()

        self.capture(engine)

        assert [e[0] for e in engine.log] == ['prop', 'call', 'prop', 'call']

    def test_the_archived_plan_is_not_changed(self):
        original = original_plan()
        before = copy.deepcopy(original)

        self.capture(partial_engine(), original)

        assert original == before

    def test_a_missing_segment_for_a_transfer_is_an_error(self):
        plan = {'bound_load_plan': plan_of(relative_write(0, 4))}

        with pytest.raises(KeyError):
            self.capture(partial_engine(), plan)


class TestOutsideWrites:
    """A property write outside the selected objects keeps the observed identity or repeats the capture."""

    def check(self, operations, *, selected=(), identities=None, snapshot=None, engine=None):
        engine = engine or PartialEngine(props={})
        rebuilt = plan_of(*operations)
        original = {'source_snapshot': snapshot or {}}
        return require_outside_writes_covered(engine, rebuilt, original, set(selected), identities or {})

    def program_id(self, obj_ref, raw, *, key='inline_data_hex'):
        return write_property(0, obj_ref, 13, raw, key=key)

    def test_a_plan_without_writes_is_covered(self):
        assert self.check([compare_reference(0)]) is None

    def test_a_write_in_a_selected_object_needs_no_proof(self):
        assert self.check([write_property(0, 4, 60, b'\x01')], selected={40}) is None

    def test_the_program_id_of_an_object_must_equal_the_observed_identity(self):
        operation = self.program_id(5, IDENTITY_5)

        assert self.check([operation], identities={50: IDENTITY_5}) is None

    def test_another_program_id_is_refused(self):
        with pytest.raises(SimulationError):
            self.check([self.program_id(5, IDENTITY_4)], identities={50: IDENTITY_5})

    def test_the_identity_of_another_object_does_not_count(self):
        with pytest.raises(SimulationError):
            self.check([self.program_id(5, IDENTITY_5)], identities={40: IDENTITY_5})

    def test_the_prepared_program_id_wins_over_the_inline_one(self):
        operation = dict(self.program_id(5, IDENTITY_4), prepared_data_hex=IDENTITY_5.hex())

        assert self.check([operation], identities={50: IDENTITY_5}) is None

    def test_a_prepared_program_id_alone_is_enough(self):
        operation = self.program_id(5, IDENTITY_5, key='prepared_data_hex')

        assert self.check([operation], identities={50: IDENTITY_5}) is None

    def test_a_write_that_repeats_the_captured_bytes_is_covered(self):
        snapshot = {'properties': [record(5, 60, b'\x01')]}

        assert self.check([write_property(0, 5, 60, b'\x01')], snapshot=snapshot) is None

    def test_a_write_that_changes_the_captured_bytes_is_refused(self):
        snapshot = {'properties': [record(5, 60, b'\x02')]}

        with pytest.raises(SimulationError):
            self.check([write_property(0, 5, 60, b'\x01')], snapshot=snapshot)

    def test_a_write_of_a_property_that_was_not_captured_is_refused(self):
        with pytest.raises(SimulationError):
            self.check([write_property(0, 5, 60, b'\x01')])

    def test_the_capture_does_not_cover_a_changed_program_id(self):
        snapshot = {'properties': [record(5, 13, IDENTITY_4)]}

        with pytest.raises(SimulationError):
            self.check([self.program_id(5, IDENTITY_4)], identities={50: IDENTITY_5}, snapshot=snapshot)

    def test_the_write_without_inline_data_of_another_property_needs_no_such_key(self):
        operation = write_property(0, 5, 60, b'\x01', key='prepared_data_hex')
        snapshot = {'properties': [record(5, 60, b'\x01')]}

        assert self.check([operation], snapshot=snapshot) is None

    def test_the_memory_control_block_is_never_covered(self):
        snapshot = {'properties': [record(5, 27, b'\x01')]}

        with pytest.raises(SimulationError):
            self.check([write_property(0, 5, 27, b'\x01')], snapshot=snapshot)

    def test_the_first_uncovered_write_among_covered_ones_is_found(self):
        snapshot = {'properties': [record(5, 60, b'\x01')]}
        operations = [write_property(0, 5, 60, b'\x01'), write_property(1, 5, 61, b'\x01')]

        with pytest.raises(SimulationError):
            self.check(operations, snapshot=snapshot)

    def test_a_write_in_a_selected_object_does_not_hide_a_later_uncovered_one(self):
        operations = [write_property(0, 4, 60, b'\x01'), write_property(1, 5, 60, b'\x01')]

        with pytest.raises(SimulationError):
            self.check(operations, selected={40})

    def test_the_selection_is_given_as_runtime_objects(self):
        with pytest.raises(SimulationError):
            self.check([write_property(0, 4, 60, b'\x01')], selected={4})


def selected_plan(*extra, blockers=()):
    """The bound plan of the run: the segment load of the application (reference 4) selects its object."""
    return plan_of(load_event(0, 4), *extra, blockers=blockers)


def rebuilt_for(plan, *, blockers=(), complete=True, mutate=None):
    """What the compiler returns after the observations: the same graph, closed or open."""
    rebuilt = copy.deepcopy(plan) | {'blockers': list(blockers), 'resource_binding_complete': complete,
                                     'preliminaries': {'ap1': 'x'}}
    if mutate:
        mutate(rebuilt)
    return rebuilt


class TestBegin:
    """Two stable reads of the live state, then the rebuild of the plan before anything is sent."""

    def prepare(self, monkeypatch, *, rebuilt=None, mcb=(), props=None, mode='par'):
        plan = selected_plan()
        engine = partial_engine(mcb=mcb, plan=plan, mode=mode, original=original_plan() | {'source_snapshot': {}})
        engine.props.update(props or {})
        calls = []

        def compile_partial_download(app, image, **options):
            calls.append((app, image, options))
            return rebuilt if rebuilt is not None else rebuilt_for(plan)

        monkeypatch.setattr(partial_runtime, 'compile_partial_download', compile_partial_download)
        return engine, plan, calls

    def test_the_run_ends_with_a_closed_report_of_the_preliminaries(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch)

        run(begin(engine))

        report = engine.report
        assert report['partial_preliminaries'] == {'ap1': 'x', 'ap2_state': 1}
        assert report['baseline_freshness_proven'] is True
        assert report['baseline_scope'] == 'two stable local simulator reads, not an atomic or hardware capture'
        assert report['partial_selected_objects'] == [40]
        assert (report['partial_comparisons'], report['skipped_unchanged_properties'],
                report['retention_checks']) == ([], [], [])

    def test_only_an_operation_with_a_load_event_selects_its_object(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        plan['operations'].append(op('LdCtrlRelSegment', 1, {'LsmIdx': '9', 'Size': '1'}))
        rebuilt = rebuilt_for(plan)
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        run(begin(engine))

        assert engine.report['partial_selected_objects'] == [40]

    def test_the_selection_is_reported_sorted(self, monkeypatch):
        engine, plan, calls = self.prepare(monkeypatch)
        plan['operations'].insert(0, load_event(5, 5))
        rebuilt = rebuilt_for(plan)
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        run(begin(engine))

        assert engine.report['partial_selected_objects'] == [40, 50]

    def test_the_compiler_gets_the_mode_the_observations_and_the_references(self, monkeypatch):
        engine, plan, calls = self.prepare(monkeypatch, mode='par,grp')

        run(begin(engine))

        [(app, image, options)] = calls
        assert app == 'app'
        assert image is engine.image
        assert options['mode'] == 'par,grp'
        assert options['observations']['ap1_state'] == 3
        assert options['baseline'] == {4: REFERENCE_4, 5: REFERENCE_5}

    def test_the_rebuilt_plan_replaces_the_plan_of_the_image(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan)
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        run(begin(engine))

        assert engine.image['bound_load_plan'] is rebuilt

    def test_the_operations_list_of_the_old_plan_stays_the_list_of_the_run(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        loop_list = plan['operations']
        rebuilt = rebuilt_for(plan, mutate=lambda p: p['operations'][0].update(prepared='yes'))
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        run(begin(engine))

        assert rebuilt['operations'] is loop_list
        assert loop_list[0]['prepared'] == 'yes'

    def test_the_baseline_and_the_identities_are_kept_for_the_retention_check(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch)

        run(begin(engine))

        assert sorted(engine.partial_baseline) == [40, 50]
        assert engine.partial_baseline[40]['selected'] is True
        assert engine.partial_identities == {40: IDENTITY_4, 50: IDENTITY_5}

    def test_the_state_of_the_second_program_is_added_to_the_preliminaries(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch, props={(50, 5): b'\x02'})

        run(begin(engine))

        assert engine.report['partial_preliminaries']['ap2_state'] == 2

    def test_identities_and_references_are_read_again_with_the_first_values_expected(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch)

        run(begin(engine))

        expected = [e for e in engine.log if e[0] == 'prop' and e[5] is not None]
        assert sorted((e[1], e[2], e[5]) for e in expected) == sorted([
            (40, 13, IDENTITY_4), (50, 13, IDENTITY_5), (40, 7, REFERENCE_4), (50, 7, REFERENCE_5)])

    def test_the_memory_of_every_object_is_verified_after_the_second_read(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch)

        run(begin(engine))

        assert [e for e in engine.log if e[0] == 'verify_memory'] == [
            ('verify_memory', [0x100]), ('verify_memory', [0x200])]

    def test_a_memory_control_table_is_checked_against_its_first_stamp(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch, mcb=(4,))

        run(begin(engine))

        assert [e for e in engine.log if e[0] == 'loaded_mcb'] == [
            ('loaded_mcb', 40, None), ('loaded_mcb', 40, 'stamp-40')]

    def test_an_object_without_memory_control_table_is_not_stamped(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch)

        run(begin(engine))

        assert [e for e in engine.log if e[0] == 'loaded_mcb'] == []

    def test_a_device_that_changes_its_identity_stops_the_run(self, monkeypatch):
        changed = bytes.fromhex('0083' '0b5f' '09')
        engine, _, _ = self.prepare(monkeypatch, props={(50, 13): [IDENTITY_5, changed]})

        with pytest.raises(ValueError):
            run(begin(engine))

        assert 'partial_preliminaries' not in engine.report

    def test_a_device_that_moves_a_table_reference_stops_the_run(self, monkeypatch):
        engine, _, _ = self.prepare(monkeypatch, props={(40, 7): [REFERENCE_4, REFERENCE_4, REFERENCE_5]})

        with pytest.raises(ValueError):
            run(begin(engine))

    def test_a_blocker_of_the_rebuilt_plan_stops_the_run(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan, blockers=[{'code': 'x'}])
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

        assert engine.image['bound_load_plan'] is plan

    def test_an_incomplete_binding_stops_the_run(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan, complete=False)
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

    def test_the_blockers_are_named_in_the_error(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan, blockers=[{'code': 'visible_code'}])
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError, match='visible_code'):
            run(begin(engine))

    def test_a_write_outside_the_selection_that_the_capture_does_not_cover_stops_the_run(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan, mutate=lambda p: p['operations'].append(write_property(9, 5, 60, b'\x01')))
        plan['operations'].append(write_property(9, 5, 60, b'\x01'))
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

    def test_a_program_id_write_outside_the_selection_is_checked_against_the_observed_identity(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        plan['operations'].append(write_property(9, 5, 13, IDENTITY_5))
        rebuilt = rebuilt_for(plan)
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        run(begin(engine))

        assert engine.image['bound_load_plan'] is rebuilt

    def test_a_program_id_write_that_differs_from_the_observed_identity_stops_the_run(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        plan['operations'].append(write_property(9, 5, 13, IDENTITY_4))
        rebuilt = rebuilt_for(plan)
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

    @pytest.mark.parametrize('field', ['operation', 'attributes', 'index'])
    def test_a_graph_that_changed_during_the_observation_stops_the_run(self, monkeypatch, field):
        engine, plan, _ = self.prepare(monkeypatch)
        changes = {'operation': 'LdCtrlRestart', 'attributes': {'LsmIdx': '5', 'Size': '4'}, 'index': 7}
        rebuilt = rebuilt_for(plan, mutate=lambda p: p['operations'][0].update({field: changes[field]}))
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

        assert engine.image['bound_load_plan'] is plan

    def test_a_change_of_other_fields_is_no_change_of_the_graph(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan, mutate=lambda p: p['operations'][0].update(prepared_data_hex='aa'))
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        run(begin(engine))

        assert engine.image['bound_load_plan'] is rebuilt

    def test_a_graph_with_another_number_of_operations_stops_the_run(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        rebuilt = rebuilt_for(plan, mutate=lambda p: p['operations'].append(op('LdCtrlRestart', 5)))
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

    def test_the_plan_that_stops_the_run_is_left_unchanged(self, monkeypatch):
        engine, plan, _ = self.prepare(monkeypatch)
        before = copy.deepcopy(plan)
        rebuilt = rebuilt_for(plan, blockers=[{'code': 'x'}])
        monkeypatch.setattr(partial_runtime, 'compile_partial_download', lambda *a, **k: rebuilt)

        with pytest.raises(SimulationError):
            run(begin(engine))

        assert plan == before


class TestVerifyRetention:
    def engine(self, *, selected=False, written=()):
        engine = partial_engine()
        engine.partial_baseline = {
            40: {'reference': REFERENCE_4, 'selected': True, 'requests': [{'address': 0x100, 'count': 4}]},
            50: {'reference': REFERENCE_5, 'selected': selected,
                 'requests': [{'address': 0x200, 'count': 3}, {'address': 0x203, 'count': 5}]}}
        engine.partial_identities = {40: IDENTITY_4, 50: IDENTITY_5}
        engine.written_properties = set(written)
        engine.report['retention_checks'] = []
        return engine

    def test_an_object_that_is_not_selected_keeps_reference_and_memory(self):
        engine = self.engine()

        run(verify_retention(engine))

        assert engine.report['retention_checks'] == [
            {'operation_index': 11, 'object_index': 50, 'bytes_verified': 8}]
        assert ('verify_memory', [0x200, 0x203]) in engine.log
        assert ('prop', 50, 7, 1, 1, REFERENCE_5) in engine.log

    def test_a_selected_object_is_not_checked_for_retention(self):
        engine = self.engine(selected=True)

        run(verify_retention(engine))

        assert engine.report['retention_checks'] == []
        assert [e for e in engine.log if e[0] == 'verify_memory'] == []

    def test_a_selected_object_does_not_stop_the_check_of_the_next_one(self):
        engine = self.engine()

        run(verify_retention(engine))

        assert [c['object_index'] for c in engine.report['retention_checks']] == [50]

    def test_a_moved_reference_is_an_error(self):
        engine = self.engine()
        engine.props[50, 7] = REFERENCE_4

        with pytest.raises(ValueError):
            run(verify_retention(engine))

    def test_the_identity_of_every_program_is_read_again(self):
        engine = self.engine()

        run(verify_retention(engine))

        assert ('prop', 40, 13, 1, 1, IDENTITY_4) in engine.log
        assert ('prop', 50, 13, 1, 1, IDENTITY_5) in engine.log

    def test_an_identity_that_changed_is_an_error(self):
        engine = self.engine()
        engine.props[40, 13] = IDENTITY_5

        with pytest.raises(ValueError):
            run(verify_retention(engine))

    def test_a_written_identity_is_not_read_again(self):
        engine = self.engine(written={(40, 13, 1)})
        engine.props[40, 13] = IDENTITY_5

        run(verify_retention(engine))

        assert ('prop', 40, 13, 1, 1, IDENTITY_4) not in engine.log
        assert ('prop', 50, 13, 1, 1, IDENTITY_5) in engine.log

    @pytest.mark.parametrize('written', [(40, 13, 2), (40, 14, 1), (41, 13, 1), (4, 13, 1)])
    def test_a_write_of_another_element_does_not_excuse_the_identity(self, written):
        engine = self.engine(written={written})
        engine.props[40, 13] = IDENTITY_5

        with pytest.raises(ValueError):
            run(verify_retention(engine))

    def test_the_check_names_the_operation_that_asked(self):
        engine = self.engine()
        engine.index = 42

        run(verify_retention(engine))

        assert engine.report['retention_checks'][0]['operation_index'] == 42

    def test_the_checks_of_two_runs_add_up(self):
        engine = self.engine()

        run(verify_retention(engine))
        run(verify_retention(engine))

        assert len(engine.report['retention_checks']) == 2
