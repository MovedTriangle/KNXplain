"""Evidence of a reading for a download: which properties the reader must capture and how a stored capture is
validated offline (object resolution, program identity, table reference, properties of the load plan)."""
import copy

import pytest

from configuration.conftest import make_app, refused, translated
from downloads.ids import safe_id
from downloads.evidence_readings import (IO_LIST, APPLICATION_ID, bracketed_audit, digest, hawk, identity_capture,
                                         identity_resource, identity_snapshot, plan_write_app, reference_capture,
                                         reference_snapshot, resolution, resource, row, second_program_app,
                                         system_b, with_mask, write_capture, write_snapshot)
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.downloads import evidence
from knxplain.downloads.evidence import (identity_read_targets, index_mismatch, outdated_reading,
                                         reference_read_targets, require_object_resolution,
                                         require_resolution_procedure, validated_identity_properties,
                                         validated_reference_properties, validated_write_properties,
                                         write_read_targets)

FIXED_MASK = 'MV-0300-01000000000000000000'
OBJECT_TYPE_MASK = 'MV-0701'
KIND = row('PropertyValueRead', 4, 1, 1, 1)
DESCRIPTION = row('PropertyDescriptionRead', 4, 13)
VALUE = row('PropertyValueRead', 4, 13, 1, 1)
MEMORY = row('MemoryRead')
EXTENDED = row('MemoryExtendedRead')


def source_of(caught):
    return caught.value.args[0].source


def with_audit(snapshot, *rows):
    snapshot['audit'] = list(rows)
    return snapshot


def with_both(snapshot, index=0, key='resource_properties', **changes):
    """Change fields of the before and the after record of a capture alike."""
    for side in ('before', 'after'):
        snapshot[key][index][side].update(changes)
    return snapshot


class TestMessages:
    def test_both_texts_are_translated(self):
        assert translated(outdated_reading())
        assert translated(index_mismatch())

    def test_the_two_texts_differ(self):
        assert outdated_reading().source != index_mismatch().source


class TestResolutionProcedure:
    def test_the_procedure_of_the_mask_family_is_accepted(self):
        require_resolution_procedure(system_b(), {'object_resolution': 'io_list'})

    def test_a_reading_without_resolution_is_outdated(self):
        with refused() as caught:
            require_resolution_procedure(system_b(), {})

        assert source_of(caught) == outdated_reading().source

    def test_a_reading_with_a_missing_procedure_name_is_outdated(self):
        with refused() as caught:
            require_resolution_procedure(system_b(), {'object_resolution': None})

        assert source_of(caught) == outdated_reading().source

    def test_the_procedure_of_another_family_is_refused(self):
        with refused() as caught:
            require_resolution_procedure(system_b(), {'object_resolution': 'object_type'})

        assert source_of(caught) != outdated_reading().source

    def test_an_empty_procedure_name_is_no_match(self):
        with refused() as caught:
            require_resolution_procedure(system_b(), {'object_resolution': ''})

        assert source_of(caught) != outdated_reading().source


class TestObjectResolutionEntry:
    @pytest.mark.parametrize('reference', [None, True, '4', 4.0])
    def test_a_reference_that_is_no_integer_is_outdated(self, reference):
        entry = {'object_reference': reference, 'object_index': 4}

        with refused() as caught:
            require_object_resolution(system_b(), {}, entry, fixed=True)

        assert source_of(caught) == outdated_reading().source

    @pytest.mark.parametrize('index', [None, True, '4', 4.0])
    def test_an_index_that_is_no_integer_is_outdated(self, index):
        entry = {'object_reference': 4, 'object_index': index}

        with refused() as caught:
            require_object_resolution(system_b(), {}, entry, fixed=True)

        assert source_of(caught) == outdated_reading().source

    def test_a_record_without_reference_and_index_is_outdated(self):
        with refused() as caught:
            require_object_resolution(system_b(), {}, {}, fixed=True)

        assert source_of(caught) == outdated_reading().source

    def test_a_fixed_target_is_read_at_its_reference(self):
        require_object_resolution(system_b(), {}, {'object_reference': 4, 'object_index': 4}, fixed=True)

    def test_a_fixed_target_at_another_index_is_a_mismatch(self):
        with refused() as caught:
            require_object_resolution(system_b(), {}, {'object_reference': 4, 'object_index': 5}, fixed=True)

        assert source_of(caught) == index_mismatch().source

    def test_a_fixed_target_ignores_the_resolution_evidence(self):
        entry = {'object_reference': 3, 'object_index': 3}

        require_object_resolution(system_b(), resolution([]), entry, fixed=True)

    def test_a_profile_target_needs_the_resolution_evidence(self):
        entry = {'object_reference': 3, 'object_index': 1}

        with refused() as caught:
            require_object_resolution(system_b(), {}, entry)

        assert source_of(caught) == outdated_reading().source

    def test_a_profile_target_is_read_at_the_index_of_the_object_list(self):
        entry = {'object_reference': 3, 'object_index': 1}

        require_object_resolution(system_b(), resolution([]), entry)

    def test_a_profile_target_at_its_reference_instead_of_its_index_is_a_mismatch(self):
        entry = {'object_reference': 3, 'object_index': 3}

        with refused() as caught:
            require_object_resolution(system_b(), resolution([]), entry)

        assert source_of(caught) == index_mismatch().source


class TestFixedResolution:
    """System 300 memory format: every reference is its own index."""

    def entry(self, index=7):
        return {'object_reference': 7, 'object_index': index}

    def test_the_reference_is_the_index(self):
        app = make_app(FIXED_MASK)

        require_object_resolution(app, {'object_resolution': 'fixed'}, self.entry())

    def test_another_index_is_a_mismatch(self):
        app = make_app(FIXED_MASK)

        with refused() as caught:
            require_object_resolution(app, {'object_resolution': 'fixed'}, self.entry(8))

        assert source_of(caught) == index_mismatch().source


class TestObjectTypeResolution:
    """System 7: the reference is the index, and the object type read at the reference proves it."""

    def snapshot(self, types=((3, 3),), pid=1, index=3):
        return {'object_resolution': 'object_type', 'object_types': [list(t) for t in types],
                'audit': [row('PropertyValueRead', index, pid, 1, 1)]}

    def check(self, snapshot, reference=3):
        require_object_resolution(make_app(OBJECT_TYPE_MASK), snapshot,
                                  {'object_reference': reference, 'object_index': reference})

    def test_a_type_that_was_read_and_matches_the_profile_is_accepted(self):
        self.check(self.snapshot())

    def test_an_object_beyond_the_profile_keeps_the_type_it_reported(self):
        self.check(self.snapshot(types=((7, 77),), index=7), reference=7)

    def test_a_type_that_differs_from_the_profile_is_refused(self):
        with refused():
            self.check(self.snapshot(types=((3, 4),)))

    def test_a_reference_without_a_recorded_type_is_refused(self):
        with refused():
            self.check(self.snapshot(types=((4, 4),)))

    def test_no_recorded_types_are_refused(self):
        snapshot = self.snapshot()
        del snapshot['object_types']

        with refused():
            self.check(snapshot)

    def test_a_type_without_a_read_of_the_type_property_is_refused(self):
        with refused():
            self.check(self.snapshot(pid=2))

    def test_a_type_read_at_another_object_is_refused(self):
        with refused():
            self.check(self.snapshot(index=4))

    def test_a_type_without_any_audit_row_is_refused(self):
        snapshot = self.snapshot()
        del snapshot['audit']

        with refused():
            self.check(snapshot)

    def test_a_read_that_is_no_value_read_is_refused(self):
        snapshot = self.snapshot()
        snapshot['audit'] = [row('PropertyDescriptionRead', 3, 1)]

        with refused():
            self.check(snapshot)


class TestObjectListResolution:
    def entry(self, reference=3, index=1):
        return {'object_reference': reference, 'object_index': index}

    def check(self, snapshot, **entry):
        require_object_resolution(system_b(), snapshot, self.entry(**entry))

    def test_the_audit_must_show_the_read_of_the_object_list(self):
        for audit in ([], [row('PropertyValueRead', 0, 72, 1, 1)], [row('PropertyValueRead', 1, 71, 1, 1)],
                      [row('PropertyDescriptionRead', 0, 71)]):
            snapshot = resolution([]) | {'audit': audit}

            with refused():
                self.check(snapshot)

    def test_a_missing_audit_is_refused(self):
        snapshot = resolution([])
        del snapshot['audit']

        with refused():
            self.check(snapshot)

    @pytest.mark.parametrize('io_list', [None, (0, 9, 4, 1, 2, 3), '0941', [0, 9, True, 1, 2, 3], [0, 9, '4', 1]])
    def test_an_object_list_that_is_no_list_of_integers_is_refused(self, io_list):
        snapshot = resolution([]) | {'io_list': io_list}

        with refused():
            self.check(snapshot)

    def test_a_missing_object_list_is_refused(self):
        snapshot = resolution([])
        del snapshot['io_list']

        with refused():
            self.check(snapshot)

    def test_a_reference_beyond_the_profile_is_refused(self):
        with refused():
            self.check(resolution([]), reference=9, index=1)

    def test_a_type_that_is_not_in_the_object_list_is_a_mismatch(self):
        snapshot = resolution([], io_list=[0, 1, 2, 3, 4])

        with refused() as caught:
            self.check(snapshot)

        assert source_of(caught) == index_mismatch().source

    def test_a_type_that_occurs_twice_in_the_object_list_is_a_mismatch(self):
        snapshot = resolution([], io_list=[0, 9, 4, 9, 1])

        with refused() as caught:
            self.check(snapshot)

        assert source_of(caught) == index_mismatch().source

    @pytest.mark.parametrize('io_list', [[9, 0, 4, 1, 2, 3], [0, 4, 9, 1, 2, 3], [0, 1, 2, 3, 4, 9]])
    def test_the_index_follows_the_position_in_the_object_list(self, io_list):
        position = io_list.index(9)

        self.check(resolution([], io_list=io_list), index=position)

    def test_an_empty_object_list_is_a_mismatch(self):
        with refused():
            self.check(resolution([], io_list=[]))


class TestIdentityReadTargets:
    def app(self, *resources, legacy=(), configs=None):
        """A System B product whose mask has these resources in its (one) current configuration."""
        current = configs if configs is not None else [hawk(resources)]
        return with_mask(system_b(), *current, *[hawk(r, legacy='1') for r in legacy])

    def test_the_bundled_system_b_mask_maps_both_program_identities(self):
        assert identity_read_targets(system_b()) == [(4, 13), (5, 13)]

    @pytest.mark.parametrize('mask', ['MV-0020', 'MV-0701', 'MV-0010'])
    def test_other_management_models_have_no_target(self, mask):
        assert identity_read_targets(make_app(mask)) == []

    def test_an_application_without_a_mask_definition_has_no_target(self):
        app = system_b()
        app.mask_definition = None

        assert identity_read_targets(app) == []

    def test_targets_are_sorted_whatever_the_resource_order(self):
        app = self.app(identity_resource('PeiprogId'), identity_resource('ApplicationId'))

        assert identity_read_targets(app) == [(4, 13), (5, 13)]

    def test_a_repeated_resource_gives_one_target(self):
        app = self.app(identity_resource(), identity_resource())

        assert identity_read_targets(app) == [(4, 13)]

    def test_a_legacy_configuration_is_ignored(self):
        app = self.app(identity_resource(), legacy=[[identity_resource('PeiprogId')]])

        assert identity_read_targets(app) == [(4, 13)]

    def test_two_current_configurations_are_ambiguous(self):
        app = self.app(configs=[hawk([identity_resource()]), hawk([identity_resource()])])

        assert identity_read_targets(app) == []

    def test_a_mask_without_a_current_configuration_has_no_target(self):
        app = with_mask(system_b(), hawk([identity_resource()], legacy='1'))

        assert identity_read_targets(app) == []

    def test_a_configuration_without_resources_has_no_target(self):
        app = with_mask(system_b(), '<HawkConfigurationData/>')

        assert identity_read_targets(app) == []

    @pytest.mark.parametrize('changes', [
        {'access': 'local2'}, {'access': 'notremote'}, {'access': None}, {'length': '4'}, {'length': None},
        {'space': 'Constant'}, {'space': None}, {'pid': '14'}, {'pid': None}, {'start': '1'}, {'start': None},
        {'ref': '5'}, {'ref': None}], ids=repr)
    def test_a_resource_that_is_no_explicit_program_identity_is_skipped(self, changes):
        app = self.app(identity_resource(**changes), identity_resource('PeiprogId'))

        assert identity_read_targets(app) == [(5, 13)]

    def test_the_peiprog_resource_belongs_to_object_5(self):
        app = self.app(identity_resource('PeiprogId', ref='4'), identity_resource())

        assert identity_read_targets(app) == [(4, 13)]

    def test_another_resource_name_is_no_program_identity(self):
        app = self.app(identity_resource('DeviceOrderId'), identity_resource('PeiprogId'))

        assert identity_read_targets(app) == [(5, 13)]

    def test_a_resource_without_location_is_skipped_and_the_next_one_still_counts(self):
        app = self.app(resource('ApplicationId', length=5), identity_resource('PeiprogId'))

        assert identity_read_targets(app) == [(5, 13)]

    def test_a_resource_without_type_is_skipped_and_the_next_one_still_counts(self):
        app = self.app(resource('ApplicationId', space='SystemProperty', ref=4, pid=13),
                       identity_resource('PeiprogId'))

        assert identity_read_targets(app) == [(5, 13)]

    def test_the_remote_token_may_stand_among_others(self):
        app = self.app(identity_resource(access='local2 remote'))

        assert identity_read_targets(app) == [(4, 13)]


class TestValidatedIdentityProperties:
    def valid(self):
        return identity_snapshot()

    def test_stable_captures_are_returned_with_their_source(self):
        snapshot = self.valid()

        result = validated_identity_properties(system_b(), snapshot)

        expected = [{**c['before'], 'start_index': 1, 'source': 'stable_profile_resource_capture'}
                    for c in snapshot['resource_properties']]
        assert result == expected

    def test_a_reading_without_captures_gives_no_result(self):
        assert validated_identity_properties(system_b(), {}) == []

    def test_a_single_capture_without_memory_reads_is_accepted(self):
        snapshot = identity_snapshot((4,))
        snapshot['audit'] = resolution(bracketed_audit([(4, 13)], memory=0))['audit']

        assert len(validated_identity_properties(system_b(), snapshot)) == 1

    def test_extended_memory_reads_count_as_memory_reads(self):
        snapshot = with_audit(identity_snapshot((4,)), KIND, DESCRIPTION, VALUE, EXTENDED, KIND, DESCRIPTION, VALUE)

        assert len(validated_identity_properties(system_b(), snapshot)) == 1

    def test_the_result_does_not_change_the_reading(self):
        snapshot = self.valid()
        before = copy.deepcopy(snapshot)

        validated_identity_properties(system_b(), snapshot)

        assert snapshot == before

    @pytest.mark.parametrize('changes', [
        {'object_reference': True, 'object_index': True}, {'object_reference': '4', 'object_index': '4'},
        {'object_index': 5}, {'object_index': None}], ids=repr)
    def test_a_record_without_a_matching_reference_and_index_is_refused(self, changes):
        snapshot = with_both(self.valid(), **changes)

        with refused():
            validated_identity_properties(system_b(), snapshot)

    def test_a_target_that_the_mask_does_not_map_is_refused(self):
        snapshot = with_both(self.valid(), object_reference=6, object_index=6)

        with refused() as caught:
            validated_identity_properties(system_b(), snapshot)

        assert source_of(caught) not in {outdated_reading().source, index_mismatch().source}

    def test_a_property_other_than_13_is_refused(self):
        with refused():
            validated_identity_properties(system_b(), with_both(self.valid(), property_id=14))

    def test_a_capture_that_occurs_twice_is_refused(self):
        snapshot = identity_snapshot((4,))
        snapshot['resource_properties'].append(identity_capture(4))

        with refused():
            validated_identity_properties(system_b(), snapshot)

    def test_a_capture_that_changed_between_the_reads_is_refused(self):
        snapshot = self.valid()
        snapshot['resource_properties'][0]['after']['sha256'] = digest(b'other')

        with refused():
            validated_identity_properties(system_b(), snapshot)

    @pytest.mark.parametrize('changes', [
        {'count': 2}, {'count': True}, {'count': None}, {'data_type': 20}, {'data_type': None}, {'object_type': 4},
        {'object_type': None}, {'sha256': 'x'}, {'sha256': None}, {'data_hex': '0083' '0b5e', 'sha256': None}],
        ids=repr)
    def test_a_capture_with_a_wrong_count_type_or_checksum_is_refused(self, changes):
        with refused():
            validated_identity_properties(system_b(), with_both(self.valid(), **changes))

    @pytest.mark.parametrize('size', [4, 6])
    def test_data_of_another_length_is_refused_even_with_a_matching_checksum(self, size):
        raw = bytes(range(size))
        snapshot = with_both(self.valid(), data_hex=raw.hex(), sha256=digest(raw))

        with refused():
            validated_identity_properties(system_b(), snapshot)

    def test_object_5_has_object_type_4(self):
        snapshot = identity_snapshot((5,))
        with_both(snapshot, object_type=3)

        with refused():
            validated_identity_properties(system_b(), snapshot)

    def test_a_missing_audit_is_refused(self):
        snapshot = self.valid()
        del snapshot['audit']

        with refused():
            validated_identity_properties(system_b(), snapshot)

    @pytest.mark.parametrize('audit', [
        (KIND, DESCRIPTION, VALUE, MEMORY, KIND, VALUE),
        (KIND, VALUE, MEMORY, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, VALUE, MEMORY, KIND, row('PropertyDescriptionRead', 4, 14)),
        (KIND, DESCRIPTION, VALUE, MEMORY, KIND, row('PropertyDescriptionRead', 5, 13)),
        (KIND, DESCRIPTION, VALUE, MEMORY, KIND, row('PropertyValueRead', 4, 13, 1, 1))],
        ids=['one description', 'one description first', 'description of another property',
             'description of another object', 'description row of another type'])
    def test_two_descriptions_of_the_property_are_needed(self, audit):
        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    @pytest.mark.parametrize('audit', [
        (KIND, MEMORY, DESCRIPTION, VALUE, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, VALUE, KIND, DESCRIPTION, VALUE, MEMORY),
        (KIND, DESCRIPTION, VALUE, EXTENDED, KIND, DESCRIPTION, VALUE, EXTENDED),
        (KIND, EXTENDED, DESCRIPTION, VALUE, KIND, DESCRIPTION, VALUE)],
        ids=['memory before the first description', 'memory after the last description',
             'extended memory after the last description', 'extended memory before the first description'])
    def test_every_memory_read_lies_between_the_two_descriptions(self, audit):
        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    @pytest.mark.parametrize('audit', [
        (KIND, DESCRIPTION, MEMORY, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, VALUE, MEMORY, KIND, DESCRIPTION),
        (KIND, DESCRIPTION, VALUE, VALUE, MEMORY, KIND, DESCRIPTION),
        (KIND, DESCRIPTION, VALUE, MEMORY, KIND, DESCRIPTION, DESCRIPTION)],
        ids=['no read after the first description', 'no read after the last description',
             'both reads after the first description', 'the last description is the last row'])
    def test_each_description_is_followed_by_a_value_read(self, audit):
        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    @pytest.mark.parametrize('read', [
        row('PropertyValueRead', 4, 14, 1, 1), row('PropertyValueRead', 5, 13, 1, 1),
        row('PropertyValueRead', 4, 13, 2, 1), row('PropertyValueRead', 4, 13, 1, 2),
        row('PropertyValueRead', 4, 13, None, 1), row('PropertyValueRead', 4, 13, 1, None),
        row('PropertyValueWrite', 4, 13, 1, 1)],
        ids=['other property', 'other object', 'other start', 'other count', 'no start', 'no count', 'other type'])
    def test_a_value_read_must_read_exactly_element_1(self, read):
        audit = (KIND, DESCRIPTION, read, MEMORY, KIND, DESCRIPTION, read)

        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    @pytest.mark.parametrize('read', [
        row('PropertyValueRead', 4, 2, 1, 1), row('PropertyValueRead', 5, 1, 1, 1),
        row('PropertyValueRead', 4, 1, 2, 1), row('PropertyValueRead', 4, 1, 1, 2),
        row('PropertyValueWrite', 4, 1, 1, 1)],
        ids=['other property', 'other object', 'other start', 'other count', 'other type'])
    def test_the_object_type_must_be_read_at_element_1(self, read):
        audit = (read, DESCRIPTION, VALUE, MEMORY, read, DESCRIPTION, VALUE)

        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    @pytest.mark.parametrize('audit', [
        (KIND, DESCRIPTION, VALUE, MEMORY, DESCRIPTION, VALUE),
        (DESCRIPTION, KIND, VALUE, MEMORY, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, VALUE, MEMORY, DESCRIPTION, KIND, VALUE),
        (KIND, DESCRIPTION, VALUE, DESCRIPTION, MEMORY, KIND, VALUE)],
        ids=['one type read', 'the type is read after the first description', 'no type read between the descriptions',
             'the last type read is before the last description'])
    def test_the_type_reads_enclose_the_first_description_and_precede_the_last(self, audit):
        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    def test_a_memory_read_after_the_last_type_read_is_refused(self):
        audit = (KIND, DESCRIPTION, VALUE, KIND, MEMORY, DESCRIPTION, VALUE)

        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    def test_the_type_reads_may_stand_far_apart(self):
        audit = (KIND, DESCRIPTION, VALUE, MEMORY, MEMORY, KIND, DESCRIPTION, VALUE)

        assert validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    @pytest.mark.parametrize('audit', [
        (KIND, DESCRIPTION, VALUE, DESCRIPTION, MEMORY, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, DESCRIPTION, VALUE, MEMORY, KIND, DESCRIPTION, VALUE),
        (KIND, KIND, DESCRIPTION, VALUE, DESCRIPTION, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, VALUE, KIND, DESCRIPTION, KIND, DESCRIPTION, VALUE),
        (KIND, DESCRIPTION, VALUE, KIND, MEMORY, KIND, DESCRIPTION, VALUE)],
        ids=['memory after the second of three descriptions', 'value read after the second description only',
             'three type reads', 'a type read between the second and the third description',
             'memory between the second and the third type read'])
    def test_the_first_and_the_last_read_decide_when_there_are_more_than_two(self, audit):
        assert validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    def test_a_value_read_after_the_middle_description_does_not_prove_the_last_one(self):
        audit = (KIND, DESCRIPTION, VALUE, DESCRIPTION, VALUE, KIND, DESCRIPTION)

        with refused():
            validated_identity_properties(system_b(), with_audit(identity_snapshot((4,)), *audit))

    def test_the_recorded_application_id_must_match_the_program_identity(self):
        snapshot = identity_snapshot((4,), application_object=4, program={'manufacturer': 0x83, 'number': 0x0B5E,
                                                                         'version': 0x0B})

        assert validated_identity_properties(system_b(), snapshot)[0]['data_hex'] == APPLICATION_ID.hex()

    @pytest.mark.parametrize('program', [{'manufacturer': 0x84, 'number': 0x0B5E, 'version': 0x0B},
                                         {'manufacturer': 0x83, 'number': 0x0B5F, 'version': 0x0B},
                                         {'manufacturer': 0x83, 'number': 0x0B5E, 'version': 0x0C}],
                             ids=['manufacturer', 'number', 'version'])
    def test_a_capture_that_contradicts_the_recorded_application_id_is_refused(self, program):
        snapshot = identity_snapshot((4,), application_object=4, program=program)

        with refused():
            validated_identity_properties(system_b(), snapshot)

    def test_the_comparison_applies_only_to_the_application_object(self):
        program = {'manufacturer': 1, 'number': 2, 'version': 3}
        snapshot = identity_snapshot((4,), application_object=5, program=program)

        assert validated_identity_properties(system_b(), snapshot)

    def test_without_a_recorded_program_nothing_is_compared(self):
        snapshot = identity_snapshot((4,), application_object=4, program=None)

        assert validated_identity_properties(system_b(), snapshot)

    def test_the_two_bytes_of_a_number_are_big_endian(self):
        raw = bytes.fromhex('0001' '0100' '02')
        snapshot = identity_snapshot((4,))
        with_both(snapshot, data_hex=raw.hex(), sha256=digest(raw))
        snapshot['application_object'] = 4
        snapshot['program'] = {'manufacturer': 1, 'number': 256, 'version': 2}

        assert validated_identity_properties(system_b(), snapshot)


class TestReferenceReadTargets:
    def test_a_product_with_a_second_program_reads_its_table_reference(self):
        assert reference_read_targets(second_program_app()) == [(5, 7)]

    @pytest.mark.parametrize('context', [{}, {'expected_ap2': None}, {'expected_ap2': {}},
                                         {'ap2_context_error': 'x'}], ids=repr)
    def test_a_product_without_a_second_program_needs_no_reference(self, context):
        app = system_b()
        app.download_program_context = context

        assert reference_read_targets(app) == []

    def test_a_product_that_maps_no_second_program_identity_needs_no_reference(self):
        app = with_mask(second_program_app(), hawk([identity_resource()]))

        assert reference_read_targets(app) == []

    def test_another_management_model_needs_no_reference(self):
        app = make_app('MV-0020')
        app.download_program_context = {'expected_ap2': {'manufacturer': 1, 'number': 1, 'version': 1}}

        assert reference_read_targets(app) == []

    def test_an_application_without_a_context_attribute_needs_no_reference(self):
        app = system_b()
        del app.download_program_context

        assert reference_read_targets(app) == []


class TestValidatedReferenceProperties:
    def valid(self):
        return reference_snapshot()

    def check(self, snapshot, app=None):
        return validated_reference_properties(app or second_program_app(), snapshot)

    def test_a_stable_capture_is_accepted(self):
        assert self.check(self.valid()) is None

    def test_a_reading_without_captures_is_accepted(self):
        assert self.check({}) is None

    def test_a_zero_reference_is_a_valid_reading(self):
        snapshot = self.valid()
        snapshot['reference_properties'][0] = reference_capture(data=bytes(4))

        self.check(snapshot)

    def test_the_highest_reference_below_24_bits_is_accepted(self):
        snapshot = self.valid()
        snapshot['reference_properties'][0] = reference_capture(data=bytes.fromhex('00ffffff'))

        self.check(snapshot)

    def test_a_reference_of_24_bits_or_more_is_refused(self):
        snapshot = self.valid()
        snapshot['reference_properties'][0] = reference_capture(data=bytes.fromhex('01000000'))

        with refused():
            self.check(snapshot)

    def test_the_reference_is_big_endian(self):
        snapshot = self.valid()
        snapshot['reference_properties'][0] = reference_capture(data=bytes.fromhex('00000001'))

        self.check(snapshot)

    def test_a_target_that_is_not_read_for_the_product_is_refused(self):
        with refused():
            self.check(self.valid(), app=system_b())

    def test_a_capture_of_another_property_is_refused(self):
        with refused():
            self.check(with_both(self.valid(), key='reference_properties', property_id=8))

    def test_a_capture_that_occurs_twice_is_refused(self):
        snapshot = self.valid()
        snapshot['reference_properties'].append(reference_capture())

        with refused():
            self.check(snapshot)

    def test_a_capture_that_changed_between_the_reads_is_refused(self):
        snapshot = self.valid()
        snapshot['reference_properties'][0]['after']['data_type'] = 4

        with refused():
            self.check(snapshot)

    def test_a_record_at_the_wrong_runtime_index_is_a_mismatch(self):
        snapshot = with_both(self.valid(), key='reference_properties', object_index=5)

        with refused() as caught:
            self.check(snapshot)

        assert source_of(caught) == index_mismatch().source

    @pytest.mark.parametrize('changes', [
        {'count': 2}, {'count': None}, {'data_type': 4}, {'data_type': None}, {'sha256': 'x'}, {'sha256': None},
        {'data_hex': '000123', 'sha256': digest(bytes.fromhex('000123'))},
        {'data_hex': '0001234567', 'sha256': digest(bytes.fromhex('0001234567'))}], ids=repr)
    def test_a_capture_with_a_wrong_count_type_size_or_checksum_is_refused(self, changes):
        with refused():
            self.check(with_both(self.valid(), key='reference_properties', **changes))

    @pytest.mark.parametrize('audit', [
        (row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1)),
        (row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1), MEMORY,
         row('PropertyDescriptionRead', 2, 7)),
        (row('PropertyDescriptionRead', 2, 7), MEMORY, row('PropertyDescriptionRead', 2, 7),
         row('PropertyValueRead', 2, 7, 1, 1)),
        (MEMORY, row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1),
         row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1)),
        (row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1),
         row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1), EXTENDED),
        (row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 2),
         row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1)),
        (row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 2, 1),
         row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1)),
        (row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 1, 7, 1, 1),
         row('PropertyDescriptionRead', 2, 7), row('PropertyValueRead', 2, 7, 1, 1))],
        ids=['one description', 'no read after the last description', 'no read after the first description',
             'memory before the first description', 'memory after the last description',
             'a read of two elements', 'a read from element 2', 'a read of another object'])
    def test_the_bracketing_reads_must_be_in_the_audit(self, audit):
        snapshot = self.valid()
        snapshot['audit'] = [row('PropertyValueRead', 0, 71, 1, 1), *audit]

        with refused():
            self.check(snapshot)

    def test_a_missing_audit_is_refused(self):
        snapshot = self.valid()
        del snapshot['audit']

        with refused():
            self.check(snapshot)

    def test_the_reads_are_taken_at_the_runtime_index_not_at_the_reference(self):
        snapshot = self.valid()
        snapshot['audit'] = resolution(bracketed_audit([(5, 7)], kind_reads=False))['audit']

        with refused():
            self.check(snapshot)

    def test_memory_reads_between_the_descriptions_are_accepted(self):
        snapshot = self.valid()
        snapshot['audit'] = resolution(bracketed_audit([(2, 7)], memory=3, kind_reads=False))['audit']

        self.check(snapshot)

    DESC = row('PropertyDescriptionRead', 2, 7)
    READ = row('PropertyValueRead', 2, 7, 1, 1)

    @pytest.mark.parametrize('audit', [
        (DESC, READ, DESC, MEMORY, DESC, READ),
        (DESC, DESC, READ, DESC, READ),
        (DESC, READ, DESC, READ, DESC, READ)],
        ids=['memory after the second of three descriptions', 'value read after the second description only',
             'three descriptions with a read after each'])
    def test_the_first_and_the_last_description_bracket_when_there_are_more_than_two(self, audit):
        snapshot = self.valid()
        snapshot['audit'] = [row('PropertyValueRead', 0, 71, 1, 1), *audit]

        self.check(snapshot)

    def test_a_value_read_after_the_middle_description_does_not_prove_the_last_one(self):
        snapshot = self.valid()
        snapshot['audit'] = [row('PropertyValueRead', 0, 71, 1, 1), self.DESC, self.READ, self.DESC, self.READ,
                             self.DESC]

        with refused():
            self.check(snapshot)

    def test_reads_of_the_value_are_no_descriptions(self):
        snapshot = self.valid()
        snapshot['audit'] = [row('PropertyValueRead', 0, 71, 1, 1), self.DESC, self.READ, self.READ]

        with refused():
            self.check(snapshot)

    def test_descriptions_of_other_properties_are_no_descriptions_of_this_one(self):
        other = row('PropertyDescriptionRead', 2, 8)
        snapshot = self.valid()
        snapshot['audit'] = [row('PropertyValueRead', 0, 71, 1, 1), self.DESC, self.READ, other, self.READ]

        with refused():
            self.check(snapshot)

    def test_a_reading_without_memory_reads_is_accepted(self):
        snapshot = self.valid()
        snapshot['audit'] = resolution(bracketed_audit([(2, 7)], memory=0, kind_reads=False))['audit']

        self.check(snapshot)


class TestWriteReadTargets:
    def test_the_properties_of_the_load_plan_are_the_targets(self):
        app = plan_write_app('ObjIdx="3" PropId="60"', 'ObjIdx="1" PropId="52"')

        assert write_read_targets(app) == [(1, 52), (3, 60)]

    def test_a_property_that_is_written_twice_is_listed_once(self):
        app = plan_write_app('ObjIdx="3" PropId="60"', 'ObjIdx="3" PropId="60"')

        assert write_read_targets(app) == [(3, 60)]

    def test_a_write_by_object_type_resolves_to_the_profile_reference(self):
        app = plan_write_app('ObjType="9" PropId="60"')

        assert write_read_targets(app) == [(3, 60)]

    def test_the_occurrence_of_an_object_type_selects_the_reference(self):
        app = plan_write_app('ObjType="9" Occurrence="0" PropId="60"')

        assert write_read_targets(app) == [(3, 60)]

    @pytest.mark.parametrize('attributes', ['ObjType="9" Occurrence="1" PropId="60"', 'ObjType="77" PropId="60"',
                                            'ObjIdx="3"', 'PropId="60"', ''])
    def test_a_write_that_cannot_be_resolved_stays_out(self, attributes):
        assert write_read_targets(plan_write_app(attributes)) == []

    def test_other_load_controls_are_no_targets(self):
        app = system_b(static='<LdCtrlWriteMem ObjIdx="3" PropId="60"/><LdCtrlCompareProp ObjIdx="3" PropId="60"/>')

        assert write_read_targets(app) == []

    def test_other_management_models_have_no_target(self):
        app = make_app('MV-0020', static='<LdCtrlWriteProp ObjIdx="3" PropId="60"/>')

        assert write_read_targets(app) == []

    def test_a_product_without_writes_has_no_target(self):
        assert write_read_targets(system_b()) == []

    @pytest.mark.parametrize('attributes', ['ObjIdx="0" PropId="1"', 'ObjIdx="255" PropId="255"'])
    def test_the_limits_of_index_and_property_id_are_valid(self, attributes):
        assert write_read_targets(plan_write_app(attributes))

    @pytest.mark.parametrize('attributes', ['ObjIdx="256" PropId="60"', 'ObjIdx="-1" PropId="60"',
                                            'ObjIdx="3" PropId="0"', 'ObjIdx="3" PropId="256"'])
    def test_an_index_or_property_outside_the_range_is_refused(self, attributes):
        with refused(ConfigurationReadError):
            write_read_targets(plan_write_app(attributes))

    def test_a_wrong_value_after_a_correct_one_is_refused(self):
        app = plan_write_app('ObjIdx="3" PropId="60"', 'ObjIdx="3" PropId="256"')

        with refused(ConfigurationReadError):
            write_read_targets(app)


def valid_write(**changes):
    return write_snapshot(**changes)


class TestValidatedWriteProperties:
    app_attributes = 'ObjIdx="3" PropId="60"'

    def check(self, snapshot, app=None):
        return validated_write_properties(app or plan_write_app(self.app_attributes), snapshot)

    def test_a_stable_capture_is_accepted(self):
        assert self.check(valid_write()) is None

    def test_a_reading_without_captures_is_accepted(self):
        assert self.check({}) is None

    def test_the_reading_is_not_changed(self):
        snapshot = valid_write()
        before = copy.deepcopy(snapshot)

        self.check(snapshot)

        assert snapshot == before

    def test_a_property_that_the_load_plan_does_not_write_is_refused(self):
        with refused():
            self.check(valid_write(), app=plan_write_app('ObjIdx="3" PropId="61"'))

    def test_a_capture_that_occurs_twice_is_refused(self):
        snapshot = valid_write(captures=[write_capture(), write_capture()])

        with refused():
            self.check(snapshot)

    def test_a_capture_that_changed_between_the_reads_is_refused(self):
        snapshot = valid_write()
        snapshot['write_properties'][0]['after']['data_hex'] = '1235'

        with refused():
            self.check(snapshot)

    def test_a_record_at_the_wrong_runtime_index_is_a_mismatch(self):
        snapshot = valid_write()
        with_both(snapshot, key='write_properties', object_index=3)

        with refused() as caught:
            self.check(snapshot)

        assert source_of(caught) == index_mismatch().source

    def test_a_record_without_a_reference_is_outdated(self):
        snapshot = valid_write()
        with_both(snapshot, key='write_properties', object_reference=None)

        with refused() as caught:
            self.check(snapshot)

        assert source_of(caught) == outdated_reading().source

    def test_a_wrong_checksum_is_refused(self):
        with refused():
            self.check(with_both(valid_write(), key='write_properties', sha256='0' * 64))

    def test_a_missing_checksum_is_refused(self):
        with refused():
            self.check(with_both(valid_write(), key='write_properties', sha256=None))

    @pytest.mark.parametrize('data', [b'\x12', b'\x12\x34\x56'], ids=safe_id)
    def test_data_that_does_not_fit_the_size_of_the_type_is_refused(self, data):
        snapshot = valid_write()
        with_both(snapshot, key='write_properties', data_hex=data.hex(), sha256=digest(data))

        with refused():
            self.check(snapshot)

    def test_two_elements_of_a_sized_type_need_twice_the_size(self):
        data = bytes(4)
        capture = write_capture(count=2, data=data)

        assert self.check(write_snapshot([capture], count=2)) is None

    def test_two_elements_with_the_data_of_one_are_refused(self):
        capture = write_capture(count=2, data=bytes(2))

        with refused():
            self.check(write_snapshot([capture], count=2))

    def test_an_empty_property_has_count_0_and_no_data(self):
        capture = write_capture(count=0, data=b'', state='empty')
        snapshot = write_snapshot([capture]) | {'audit': resolution(
            bracketed_audit([(1, 60)], kind_reads=False, value_reads=False))['audit']}

        assert self.check(snapshot) is None

    def test_a_count_of_0_with_data_is_refused(self):
        capture = write_capture(count=0, data=b'\x12\x34')
        snapshot = write_snapshot([capture]) | {'audit': resolution(
            bracketed_audit([(1, 60)], kind_reads=False, value_reads=False))['audit']}

        with refused():
            self.check(snapshot)

    @pytest.mark.parametrize('count', [-1, True, '1', None, 1.0])
    def test_a_count_that_is_no_natural_number_is_refused(self, count):
        capture = write_capture()
        for side in ('before', 'after'):
            capture[side]['count'] = count

        with refused():
            self.check(write_snapshot([capture]))

    @pytest.mark.parametrize('data_type', [64, -1, True, '4', None, 1.0])
    def test_a_data_type_outside_0_to_63_is_refused(self, data_type):
        capture = write_capture()
        for side in ('before', 'after'):
            capture[side]['data_type'] = data_type

        with refused():
            self.check(write_snapshot([capture]))

    @pytest.mark.parametrize('data_type', [0, 62, 63])
    def test_a_type_without_element_size_needs_whole_elements(self, data_type):
        data = bytes(range(6))
        capture = write_capture(count=3, data=data, data_type=data_type)

        assert self.check(write_snapshot([capture], count=3)) is None

    def test_a_type_without_element_size_refuses_data_that_does_not_divide_by_the_count(self):
        data = bytes(range(7))
        capture = write_capture(count=3, data=data, data_type=63)

        with refused():
            self.check(write_snapshot([capture], count=3))

    def test_a_type_without_element_size_refuses_empty_data(self):
        capture = write_capture(count=2, data=b'', data_type=63)

        with refused():
            self.check(write_snapshot([capture], count=2))

    def test_a_type_without_element_size_accepts_a_single_byte(self):
        capture = write_capture(count=1, data=b'\x07', data_type=63)

        assert self.check(write_snapshot([capture], count=1)) is None

    def test_a_type_without_element_size_accepts_an_empty_property(self):
        capture = write_capture(count=0, data=b'', data_type=63, state='empty')
        snapshot = write_snapshot([capture]) | {'audit': resolution(
            bracketed_audit([(1, 60)], kind_reads=False, value_reads=False))['audit']}

        assert self.check(snapshot) is None

    def test_a_type_that_is_not_defined_has_no_element_size(self):
        from xknx.profile.const import PropertyDataType
        unknown = next(v for v in range(64) if v not in {m.value for m in PropertyDataType})
        capture = write_capture(count=2, data=bytes(6), data_type=unknown)

        assert self.check(write_snapshot([capture], count=2)) is None

    def test_a_missing_audit_is_refused(self):
        snapshot = valid_write()
        del snapshot['audit']

        with refused():
            self.check(snapshot)

    def test_two_descriptions_are_needed(self):
        snapshot = valid_write()
        snapshot['audit'] = resolution([row('PropertyDescriptionRead', 1, 60),
                                        row('PropertyValueRead', 1, 60, 1, 1)])['audit']

        with refused():
            self.check(snapshot)

    def test_memory_reads_must_lie_between_the_descriptions(self):
        snapshot = valid_write()
        d, v = row('PropertyDescriptionRead', 1, 60), row('PropertyValueRead', 1, 60, 1, 1)
        snapshot['audit'] = resolution([MEMORY, d, v, d, v])['audit']

        with refused():
            self.check(snapshot)

    def test_the_value_read_must_read_all_elements(self):
        capture = write_capture(count=2, data=bytes(4))
        snapshot = write_snapshot([capture], count=2)
        snapshot['audit'] = resolution(bracketed_audit([(1, 60)], count=1, kind_reads=False))['audit']

        with refused():
            self.check(snapshot)

    def test_a_value_read_in_only_one_bracket_is_refused(self):
        d, v = row('PropertyDescriptionRead', 1, 60), row('PropertyValueRead', 1, 60, 1, 1)
        snapshot = valid_write()
        snapshot['audit'] = resolution([d, v, MEMORY, d])['audit']

        with refused():
            self.check(snapshot)

    def test_an_empty_property_needs_no_value_read(self):
        capture = write_capture(count=0, data=b'', state='empty')
        d = row('PropertyDescriptionRead', 1, 60)
        snapshot = write_snapshot([capture]) | {'audit': resolution([d, MEMORY, d])['audit']}

        assert self.check(snapshot) is None

    def test_the_description_reads_are_taken_at_the_runtime_index(self):
        d, v = row('PropertyDescriptionRead', 3, 60), row('PropertyValueRead', 3, 60, 1, 1)
        snapshot = valid_write()
        snapshot['audit'] = resolution([d, v, MEMORY, d, v])['audit']

        with refused():
            self.check(snapshot)


class TestWriteDescription:
    def check(self, description):
        capture = write_capture(description=description)
        return validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'), write_snapshot([capture]))

    @pytest.mark.parametrize('description', [
        {}, {'data_type': 4}, {'data_type': 0, 'max_count': 0, 'read_level': 0, 'write_level': 0},
        {'data_type': 63, 'max_count': 4095, 'read_level': 15, 'write_level': 15, 'write_enable': True},
        {'write_enable': False}], ids=repr)
    def test_a_description_within_its_ranges_is_accepted(self, description):
        assert self.check(description) is None

    @pytest.mark.parametrize('description', [
        None, [], 'x', {'unknown': 1}, {'data_type': 64}, {'max_count': 4096}, {'read_level': 16},
        {'write_level': 16}, {'data_type': -1}, {'max_count': -1}, {'read_level': -1}, {'write_level': -1},
        {'data_type': True}, {'max_count': 1.0}, {'read_level': '1'}, {'write_level': None},
        {'write_enable': 1}, {'write_enable': None}, {'write_enable': 'true'}], ids=safe_id)
    def test_an_invalid_description_is_refused(self, description):
        with refused():
            self.check(description)

    def test_the_description_is_optional(self):
        capture = write_capture()
        assert validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'),
                                          write_snapshot([capture])) is None


class TestWriteState:
    def check(self, state, count):
        data = bytes(2 * count)
        capture = write_capture(count=count, data=data, state=state)
        snapshot = write_snapshot([capture], count=count)
        if count == 0:
            d = row('PropertyDescriptionRead', 1, 60)
            snapshot['audit'] = resolution([d, MEMORY, d])['audit']
        return validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'), snapshot)

    @pytest.mark.parametrize(('state', 'count'), [('captured', 1), ('captured', 3), ('empty', 0)])
    def test_the_state_fits_the_value(self, state, count):
        assert self.check(state, count) is None

    @pytest.mark.parametrize(('state', 'count'), [('captured', 0), ('empty', 1), ('empty', 2), ('unknown', 1),
                                                  ('unknown', 0), (None, 1), ('Captured', 1)])
    def test_a_state_that_contradicts_the_value_is_refused(self, state, count):
        with refused():
            self.check(state, count)

    def test_the_state_is_optional(self):
        capture = write_capture()
        assert 'state' not in capture

        assert validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'),
                                          write_snapshot([capture])) is None


class TestWriteCountSource:
    def check(self, **fields):
        capture = write_capture(**fields)
        return validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'), write_snapshot([capture]))

    def with_source(self, source='element_1', description=None, count=1):
        capture = write_capture(count=count, data=bytes(2 * count))
        capture['before']['count_source'] = source
        capture['after']['count_source'] = source
        if description is not None:
            capture['description'] = description
        return validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'),
                                          write_snapshot([capture], count=count))

    def test_older_readings_have_no_marker(self):
        assert self.check() is None

    def test_a_single_element_read_from_element_1_is_accepted(self):
        assert self.with_source() is None

    def test_the_stored_description_may_say_the_property_has_one_element(self):
        assert self.with_source(description={'max_count': 1}) is None

    def test_a_description_that_says_more_elements_is_refused(self):
        with refused():
            self.with_source(description={'max_count': 2})

    def test_a_description_without_a_maximum_does_not_prove_a_single_element(self):
        with refused():
            self.with_source(description={'data_type': 4})

    @pytest.mark.parametrize('source', ['element_2', '', None, 'Element_1'])
    def test_another_marker_is_refused(self, source):
        with refused():
            self.with_source(source=source)

    def test_a_marker_with_more_than_one_element_is_refused(self):
        with refused():
            self.with_source(count=2)


class TestWriteSessionLevel:
    def check(self, level=None, audit=(row('AuthorizeRequest'),), present=True):
        snapshot = valid_write()
        if present:
            snapshot['session_level'] = level
        snapshot['audit'] = snapshot['audit'] + list(audit)
        return validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'), snapshot)

    def test_older_readings_have_no_level(self):
        assert self.check(present=False, audit=()) is None

    def test_a_failed_query_stores_none(self):
        assert self.check(None, audit=()) is None

    @pytest.mark.parametrize('level', [0, 7, 15])
    def test_a_level_from_0_to_15_with_the_query_in_the_audit_is_accepted(self, level):
        assert self.check(level) is None

    @pytest.mark.parametrize('level', [16, -1, True, False, '3', 3.0])
    def test_a_level_outside_the_range_or_of_another_type_is_refused(self, level):
        with refused():
            self.check(level)

    def test_a_level_without_the_query_in_the_audit_is_refused(self):
        with refused():
            self.check(3, audit=())

    def test_a_level_with_another_audit_row_is_refused(self):
        with refused():
            self.check(3, audit=(row('MemoryRead'),))

    def test_a_level_in_a_reading_without_audit_is_refused(self):
        with refused():
            validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'), {'session_level': 3})

    def test_a_failed_query_in_a_reading_without_audit_is_accepted(self):
        assert validated_write_properties(plan_write_app('ObjIdx="3" PropId="60"'), {'session_level': None}) is None


class TestUnreadableWriteTargets:
    app_attributes = 'ObjIdx="3" PropId="60"'

    def error(self, **changes):
        return {'object_reference': 3, 'object_index': 3, 'property_id': 60, 'error': 'refused'} | changes

    def check(self, *errors, captures=(), session_level=None, app=None):
        snapshot = valid_write(captures=list(captures))
        if not captures:
            snapshot['audit'] = resolution([])['audit']
        snapshot['write_read_errors'] = list(errors)
        if session_level is not None:
            snapshot['session_level'] = session_level
            snapshot['audit'] = snapshot['audit'] + [row('AuthorizeRequest')]
        return validated_write_properties(app or plan_write_app(self.app_attributes), snapshot)

    def test_an_unreadable_target_that_the_plan_writes_is_accepted(self):
        assert self.check(self.error()) is None

    def test_an_unreadable_target_without_error_list_is_accepted(self):
        assert self.check() is None

    @pytest.mark.parametrize('changes', [
        {'object_reference': None, 'object_index': None}, {'object_reference': True, 'object_index': True},
        {'object_reference': '3', 'object_index': '3'}], ids=repr)
    def test_a_reference_that_is_no_integer_is_outdated(self, changes):
        with refused() as caught:
            self.check(self.error(**changes))

        assert source_of(caught) == outdated_reading().source

    def test_an_index_that_differs_from_the_reference_is_outdated(self):
        with refused() as caught:
            self.check(self.error(object_index=1))

        assert source_of(caught) == outdated_reading().source

    def test_a_missing_index_is_outdated(self):
        error = self.error()
        del error['object_index']

        with refused() as caught:
            self.check(error)

        assert source_of(caught) == outdated_reading().source

    def test_a_target_that_the_plan_does_not_write_is_refused(self):
        with refused() as caught:
            self.check(self.error(property_id=61))

        assert source_of(caught) != outdated_reading().source

    def test_a_target_that_was_captured_is_refused(self):
        with refused():
            self.check(self.error(), captures=[write_capture()])

    def test_a_target_that_is_listed_twice_is_refused(self):
        with refused():
            self.check(self.error(), self.error())

    @pytest.mark.parametrize('text', [None, 5, b'x'])
    def test_an_error_that_is_no_text_is_refused(self, text):
        with refused():
            self.check(self.error(error=text))

    def test_a_missing_error_text_is_refused(self):
        error = self.error()
        del error['error']

        with refused():
            self.check(error)

    def test_an_invalid_description_is_refused(self):
        with refused():
            self.check(self.error(description={'data_type': 64}))

    def test_a_valid_description_is_accepted(self):
        assert self.check(self.error(description={'data_type': 4, 'max_count': 1})) is None

    @pytest.mark.parametrize('extra', [{'state': 'unreadable'}, {'reason': 'read_refused'}], ids=repr)
    def test_a_state_and_a_reason_come_together(self, extra):
        with refused():
            self.check(self.error(**extra))

    @pytest.mark.parametrize('state', ['captured', 'empty', 'Unreadable', None])
    def test_the_state_of_an_unreadable_target_is_unreadable(self, state):
        with refused():
            self.check(self.error(state=state, reason='read_refused'))

    @pytest.mark.parametrize('reason', ['unknown', '', None, 'Absent'])
    def test_an_unknown_reason_is_refused(self, reason):
        with refused():
            self.check(self.error(state='unreadable', reason=reason))

    def test_a_refused_read_needs_no_further_evidence(self):
        assert self.check(self.error(state='unreadable', reason='read_refused')) is None

    def test_an_absent_property_has_no_elements_in_its_description(self):
        error = self.error(state='unreadable', reason='absent', description={'max_count': 0})

        assert self.check(error) is None

    @pytest.mark.parametrize('description', [{'max_count': 1}, {}, {'data_type': 4}])
    def test_an_absent_property_with_elements_or_unknown_size_is_refused(self, description):
        with refused():
            self.check(self.error(state='unreadable', reason='absent', description=description))

    def test_an_absent_property_without_description_is_refused(self):
        with refused():
            self.check(self.error(state='unreadable', reason='absent'))

    def test_a_level_below_the_session_level_makes_the_property_readable(self):
        error = self.error(state='unreadable', reason='no_read_access', description={'read_level': 1})

        assert self.check(error, session_level=3) is None

    @pytest.mark.parametrize(('read_level', 'session_level'), [(3, 3), (4, 3), (15, 0)])
    def test_a_level_that_the_connection_reaches_gives_no_reason_for_missing_access(self, read_level, session_level):
        error = self.error(state='unreadable', reason='no_read_access', description={'read_level': read_level})

        with refused():
            self.check(error, session_level=session_level)

    def test_a_missing_access_level_of_the_connection_is_refused(self):
        error = self.error(state='unreadable', reason='no_read_access', description={'read_level': 1})

        with refused():
            self.check(error, session_level=None)

    def test_a_missing_read_level_in_the_description_is_refused(self):
        error = self.error(state='unreadable', reason='no_read_access', description={'max_count': 1})

        with refused():
            self.check(error, session_level=3)

    def test_the_level_0_of_the_connection_is_known(self):
        error = self.error(state='unreadable', reason='no_read_access', description={'read_level': 0})

        with refused():
            self.check(error, session_level=0)

    def test_a_read_level_of_0_is_below_the_level_1(self):
        error = self.error(state='unreadable', reason='no_read_access', description={'read_level': 0})

        assert self.check(error, session_level=1) is None

    def test_older_readings_have_no_state_and_no_reason(self):
        assert self.check(self.error()) is None
