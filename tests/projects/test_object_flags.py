"""Local flag edits of communication objects: pending changes, following a device reading and setting flags."""
import copy

import pytest

from configuration.conftest import refused, translated
from knxplain import i18n
from knxplain.i18n import using_language
from knxplain.projects.editing import EditError, NotFound
from knxplain.projects.format import META_KEY
from knxplain.projects.object_flags import (
    FLAG_KEYS, FlagConflict, pending_flag_changes, reconcile_flag_changes, set_object_flags, settings_update)
from projects.parameter_data import CHANGES, DEVICE_A, DEVICE_B, FLAG_NAMES, flag_project, flags, with_flags

O1, O2, OB = f'{DEVICE_A}/O-1', f'{DEVICE_A}/O-2', f'{DEVICE_B}/O-1'
BASE = flags('communication', 'read')  # the flags of every object of `flag_project`


def pending(raw, object_id, base):
    """`raw` with a stored base for the object: the flags before a local change."""
    new = copy.deepcopy(raw)
    new.setdefault(META_KEY, {}).setdefault('settings', {}).setdefault(CHANGES, {})[object_id] = base
    return new


def stored_changes(raw):
    return raw.get(META_KEY, {}).get('settings', {}).get(CHANGES)


def source_of(call):
    with refused(EditError) as caught:
        call()
    return caught.value.args[0].source


class TestFlagKeys:
    def test_the_six_flags_of_a_communication_object_are_known(self):
        assert FLAG_KEYS == frozenset(FLAG_NAMES) and len(FLAG_KEYS) == 6

    def test_a_conflict_is_an_edit_error(self):
        assert issubclass(FlagConflict, EditError) and not issubclass(FlagConflict, NotFound)


class TestPendingFlagChanges:
    def test_a_project_without_stored_changes_has_none(self):
        assert pending_flag_changes(flag_project(), DEVICE_A) == {}
        assert pending_flag_changes(flag_project(settings={}), DEVICE_A) == {}
        assert pending_flag_changes({**flag_project(), META_KEY: {}}, DEVICE_A) == {}

    def test_a_changed_object_shows_the_flags_before_and_the_requested_flags(self):
        raw = with_flags(pending(flag_project(), O1, flags('communication')), O1, communication=True, read=True)

        assert pending_flag_changes(raw, DEVICE_A) == {O1: {'before': flags('communication'), 'requested': BASE}}

    def test_an_object_whose_flags_equal_the_stored_base_has_no_change(self):
        assert pending_flag_changes(pending(flag_project(), O1, dict(BASE)), DEVICE_A) == {}

    def test_only_the_objects_of_the_asked_device_are_listed(self):
        raw = pending(pending(flag_project(), O1, flags()), OB, flags())

        assert set(pending_flag_changes(raw, DEVICE_A)) == {O1}
        assert set(pending_flag_changes(raw, DEVICE_B)) == {OB}

    def test_a_base_of_an_object_that_the_device_does_not_hold_is_ignored(self):
        raw = pending(flag_project(), f'{DEVICE_A}/O-9', flags())

        assert pending_flag_changes(raw, DEVICE_A) == {}

    def test_the_answer_is_a_copy(self):
        raw = pending(flag_project(), O1, flags())

        pending_flag_changes(raw, DEVICE_A)[O1]['requested']['write'] = True
        pending_flag_changes(raw, DEVICE_A)[O1]['before']['write'] = True

        assert raw['communication_objects'][O1]['flags'] == BASE and stored_changes(raw)[O1] == flags()


class TestSettingsUpdate:
    def test_the_current_settings_are_kept_and_the_changes_of_the_project_are_added(self):
        raw = pending(flag_project(), O1, flags())

        update = settings_update(raw, {'language': 'de'})

        assert update == {'settings': {'language': 'de', CHANGES: {O1: flags()}}}

    def test_settings_of_the_project_data_other_than_the_changes_do_not_override_the_current_ones(self):
        raw = flag_project(settings={'language': 'en', CHANGES: {O1: flags()}})

        assert settings_update(raw, {'language': 'de'}) == {'settings': {'language': 'de', CHANGES: {O1: flags()}}}

    def test_old_changes_in_the_current_settings_are_replaced_by_those_of_the_project(self):
        raw = pending(flag_project(), O2, flags('write'))

        update = settings_update(raw, {CHANGES: {O1: flags()}, 'x': 1})

        assert update == {'settings': {'x': 1, CHANGES: {O2: flags('write')}}}

    def test_changes_that_the_project_no_longer_holds_leave_the_settings(self):
        assert settings_update(flag_project(), {CHANGES: {O1: flags()}, 'x': 1}) == {'settings': {'x': 1}}

    def test_empty_changes_of_the_project_are_not_stored(self):
        assert settings_update(flag_project(settings={CHANGES: {}}), {'x': 1}) == {'settings': {'x': 1}}

    def test_without_current_settings_and_without_changes_nothing_is_updated(self):
        assert settings_update(flag_project(), {}) == {}

    def test_empty_current_settings_are_written_back_when_the_changes_were_the_only_content(self):
        assert settings_update(flag_project(), {CHANGES: {O1: flags()}}) == {'settings': {}}

    def test_changes_without_other_settings_are_stored(self):
        assert settings_update(pending(flag_project(), O1, flags()), {}) == {'settings': {CHANGES: {O1: flags()}}}

    def test_the_update_does_not_share_data_with_its_inputs(self):
        raw = pending(flag_project(), O1, flags())
        current = {'nested': {'inner': {'a': 1}}}

        update = settings_update(raw, current)
        update['settings']['nested']['inner']['a'] = 2
        update['settings'][CHANGES][O1]['write'] = True

        assert current == {'nested': {'inner': {'a': 1}}} and stored_changes(raw)[O1] == flags()


class TestFollowingADeviceReading:
    def follow(self, raw, captured, **options):
        return reconcile_flag_changes(raw, DEVICE_A, captured, **options)

    def test_an_object_that_the_reading_does_not_hold_stays_as_it_is(self):
        raw = pending(flag_project(), O1, flags())

        new, notes = self.follow(raw, {})

        assert new is raw and notes == []

    def test_a_reading_equal_to_the_project_changes_nothing(self):
        raw = flag_project()

        new, notes = self.follow(raw, {1: dict(BASE), 2: dict(BASE)})

        assert new is raw and notes == []

    def test_the_device_wins_over_the_project_when_no_change_is_pending(self):
        raw = flag_project()

        new, notes = self.follow(raw, {1: flags('communication', 'write')})

        assert new['communication_objects'][O1]['flags'] == flags('communication', 'write')
        assert new['communication_objects'][O2]['flags'] == BASE
        assert len(notes) == 1 and translated(notes[0]) and notes[0].values == {'number': 1}
        assert raw['communication_objects'][O1]['flags'] == BASE

    def test_the_other_device_is_not_touched(self):
        new, _ = self.follow(flag_project(), {1: flags('update')})

        assert new['communication_objects'][OB]['flags'] == BASE
        assert new['communication_objects'][O1]['flags'] == flags('update')

    def test_the_numbers_of_the_reading_select_the_objects(self):
        new, notes = self.follow(flag_project(), {2: flags('update'), 1: flags('read')})

        assert new['communication_objects'][O1]['flags'] == flags('read')
        assert new['communication_objects'][O2]['flags'] == flags('update')
        assert [note.values['number'] for note in notes] == [1, 2]

    def test_a_pending_change_gets_the_device_flags_as_its_new_base(self):
        raw = pending(flag_project(), O1, flags('transmit'))

        new, notes = self.follow(raw, {1: flags('write')})

        assert stored_changes(new) == {O1: flags('write')}
        assert new['communication_objects'][O1]['flags'] == BASE
        assert len(notes) == 1 and translated(notes[0]) and notes[0].values == {'number': 1}

    def test_a_pending_change_whose_base_already_is_the_device_state_needs_no_note(self):
        raw = pending(flag_project(), O1, flags('write'))

        new, notes = self.follow(raw, {1: flags('write')})

        assert new is raw and notes == []

    def test_a_pending_change_vanishes_when_the_device_holds_the_requested_flags(self):
        raw = pending(flag_project(), O1, flags('transmit'))

        new, notes = self.follow(raw, {1: dict(BASE)})

        assert stored_changes(new) is None and new['communication_objects'][O1]['flags'] == BASE
        assert len(notes) == 1 and translated(notes[0]) and notes[0].values == {'number': 1}

    def test_the_notes_of_the_three_cases_differ(self):
        base_moved = self.follow(pending(flag_project(), O1, flags('transmit')), {1: flags('write')})[1][0]
        arrived = self.follow(pending(flag_project(), O1, flags('transmit')), {1: dict(BASE)})[1][0]
        taken = self.follow(flag_project(), {1: flags('write')})[1][0]

        assert len({base_moved.source, arrived.source, taken.source}) == 3

    def test_another_pending_change_stays_when_one_vanishes(self):
        raw = pending(pending(flag_project(), O1, flags('transmit')), O2, flags('update'))

        new, _ = self.follow(raw, {1: dict(BASE)})

        assert stored_changes(new) == {O2: flags('update')}

    def test_a_stale_base_equal_to_the_project_flags_is_dropped_without_a_note(self):
        raw = pending(flag_project(), O1, dict(BASE))

        new, notes = self.follow(raw, {1: dict(BASE)})

        assert stored_changes(new) is None and notes == [] and new is not raw

    def test_a_stale_base_is_dropped_and_the_device_flags_are_taken_over(self):
        raw = pending(flag_project(), O1, dict(BASE))

        new, notes = self.follow(raw, {1: flags('write')})

        assert stored_changes(new) is None and new['communication_objects'][O1]['flags'] == flags('write')
        assert len(notes) == 1

    def test_the_stored_base_of_an_object_without_reading_data_stays(self):
        raw = pending(flag_project(), O2, flags('update'))

        new, _ = self.follow(raw, {1: flags('write')})

        assert stored_changes(new) == {O2: flags('update')}

    def test_other_settings_stay_when_the_changes_are_rewritten(self):
        raw = flag_project(settings={'language': 'de', CHANGES: {O1: flags('transmit')}})

        new, _ = self.follow(raw, {1: dict(BASE)})

        assert new[META_KEY]['settings'] == {'language': 'de'}

    def test_a_project_without_metadata_gets_empty_settings_when_a_flag_is_taken_over(self):
        new, _ = self.follow(flag_project(), {1: flags('write')})

        assert new[META_KEY] == {'settings': {}}

    def test_the_given_project_is_never_changed(self):
        raw = pending(flag_project(), O1, flags('transmit'))
        before = copy.deepcopy(raw)

        self.follow(raw, {1: flags('write'), 2: flags('update')})

        assert raw == before

    def test_the_answer_shares_no_data_with_the_given_project(self):
        raw = pending(pending(flag_project(), O1, flags('transmit')), O2, flags('update'))
        before = copy.deepcopy(raw)

        new, _ = self.follow(raw, {1: dict(BASE)})
        stored_changes(new)[O2]['write'] = True
        new['communication_objects'][O2]['flags']['write'] = True

        assert raw == before

    @pytest.mark.parametrize('captured', [
        lambda: None, lambda: [], lambda: 'flags', lambda: {k: True for k in list(FLAG_KEYS)[:5]},
        lambda: {**{k: True for k in FLAG_KEYS}, 'extra': True}, lambda: {}], ids=['none', 'list', 'text', 'short',
                                                                              'long', 'empty'])
    def test_flags_of_a_reading_that_are_no_complete_set_are_ignored(self, captured):
        raw = flag_project()

        new, notes = self.follow(raw, {1: captured()})

        assert new is raw and notes == []

    def test_flags_of_a_dictionary_subclass_are_ignored(self):
        class Flags(dict):
            pass

        raw = flag_project()

        new, notes = self.follow(raw, {1: Flags(flags('write'))})

        assert new is raw and notes == []

    def test_a_fixed_flag_keeps_the_project_value(self):
        raw = flag_project()

        new, notes = self.follow(raw, {1: flags('communication', 'read', 'write')}, fixed=frozenset({'write'}))

        assert new is raw and notes == []

    def test_a_fixed_flag_does_not_stop_the_other_flags(self):
        new, _ = self.follow(flag_project(), {1: flags('communication', 'write', 'update')},
                             fixed=frozenset({'write'}))

        assert new['communication_objects'][O1]['flags'] == flags('communication', 'update')

    def test_a_mask_that_resets_unlinked_objects_keeps_their_communication_flag(self):
        raw = flag_project(links={O1: []})

        new, notes = self.follow(raw, {1: flags('read')})

        assert new is raw and notes == []

    def test_the_communication_flag_of_a_linked_object_follows_the_device(self):
        new, _ = self.follow(flag_project(), {1: flags('read')})

        assert new['communication_objects'][O1]['flags'] == flags('read')

    def test_an_unlinked_object_follows_the_device_when_the_mask_does_not_reset_it(self):
        raw = flag_project(links={O1: []})

        new, _ = self.follow(raw, {1: flags('read')}, reset_unlinked=False)

        assert new['communication_objects'][O1]['flags'] == flags('read')

    def test_only_the_communication_flag_of_an_unlinked_object_is_kept(self):
        raw = flag_project(links={O1: []})

        new, _ = self.follow(raw, {1: flags('write')})

        assert new['communication_objects'][O1]['flags'] == flags('communication', 'write')

    def test_the_reset_rule_is_on_by_default(self):
        raw = flag_project(links={O1: []})

        assert reconcile_flag_changes(raw, DEVICE_A, {1: flags('read')})[0] is raw


class TestSettingFlags:
    def set(self, raw, new_flags, *, expected=None, object_id=O1, device=DEVICE_A, **options):
        return set_object_flags(raw, device, object_id, new_flags, BASE if expected is None else expected, **options)

    def test_the_new_flags_are_saved_and_the_old_ones_are_kept_as_the_base(self):
        raw = flag_project()

        new, messages = self.set(raw, flags('communication', 'write'))

        assert new['communication_objects'][O1]['flags'] == flags('communication', 'write')
        assert stored_changes(new) == {O1: BASE}
        assert raw == flag_project()
        assert len(messages) == 1 and translated(messages[0]) and messages[0].values == {'number': 1}

    def test_the_number_of_the_object_is_named_in_the_message(self):
        _, messages = self.set(flag_project(), flags('communication'), object_id=O2)

        assert messages[0].values == {'number': 2}

    def test_a_second_change_keeps_the_first_base(self):
        first, _ = self.set(flag_project(), flags('write'))

        second, _ = self.set(first, flags('update'), expected=flags('write'))

        assert stored_changes(second) == {O1: BASE}
        assert second['communication_objects'][O1]['flags'] == flags('update')

    def test_changing_back_to_the_base_removes_the_change_and_the_field(self):
        first, _ = self.set(flag_project(), flags('write'))

        second, _ = self.set(first, dict(BASE), expected=flags('write'))

        assert stored_changes(second) is None and second['communication_objects'][O1]['flags'] == BASE
        assert second[META_KEY]['settings'] == {}

    def test_other_changes_stay_when_one_is_changed_back(self):
        first, _ = self.set(flag_project(), flags('write'))
        both, _ = self.set(first, flags('update'), object_id=O2)

        second, _ = self.set(both, dict(BASE), expected=flags('write'))

        assert stored_changes(second) == {O2: BASE}

    def test_flags_equal_to_the_current_ones_start_no_change(self):
        raw = flag_project()

        new, _ = self.set(raw, dict(BASE))

        assert stored_changes(new) is None and new['communication_objects'][O1]['flags'] == BASE

    def test_an_unchanged_save_keeps_the_stored_changes_of_other_objects(self):
        raw = pending(flag_project(), O2, flags('update'))

        new, _ = self.set(raw, dict(BASE))

        assert stored_changes(new) == {O2: flags('update')}

    def test_a_stored_base_equal_to_the_saved_flags_is_dropped(self):
        raw = pending(flag_project(), O1, dict(BASE))

        new, _ = self.set(raw, dict(BASE))

        assert stored_changes(new) is None

    def test_a_stored_base_that_differs_from_the_saved_flags_stays(self):
        raw = pending(flag_project(), O1, flags('update'))

        new, _ = self.set(raw, dict(BASE))

        assert stored_changes(new) == {O1: flags('update')}

    def test_the_bases_of_objects_that_the_project_no_longer_has_are_dropped(self):
        raw = pending(pending(flag_project(), f'{DEVICE_A}/O-9', flags()), O2, flags('update'))

        new, _ = self.set(raw, flags('write'))

        assert stored_changes(new) == {O2: flags('update'), O1: BASE}

    def test_other_settings_are_kept(self):
        raw = flag_project(settings={'language': 'de'})

        new, _ = self.set(raw, flags('write'))

        assert new[META_KEY]['settings'] == {'language': 'de', CHANGES: {O1: BASE}}

    def test_the_saved_flags_do_not_share_data_with_the_request(self):
        requested = flags('write')

        new, _ = self.set(flag_project(), requested)
        requested['read'] = True

        assert new['communication_objects'][O1]['flags'] == flags('write')

    def test_the_stored_base_does_not_share_data_with_the_project(self):
        new, _ = self.set(flag_project(), flags('write'))
        new['communication_objects'][O2]['flags']['update'] = True

        assert stored_changes(new)[O1] == BASE

    def test_a_fixed_flag_may_stay_as_it_is(self):
        new, _ = self.set(flag_project(), flags('communication', 'read', 'update'), fixed=frozenset({'write', 'read'}))

        assert new['communication_objects'][O1]['flags']['update'] is True

    def test_a_change_of_a_fixed_flag_is_refused(self):
        with refused(EditError) as caught:
            self.set(flag_project(), flags('communication'), fixed=frozenset({'read'}))

        assert isinstance(caught.value.args[0].values['flags'], str)

    def test_the_refusal_names_every_changed_fixed_flag_and_no_other(self):
        def names(requested, fixed):
            with using_language('de'), pytest.raises(EditError) as caught:
                self.set(flag_project(), requested, fixed=frozenset(fixed))
            return caught.value.args[0].values['flags'].split(', ')

        both = names(flags('write'), {'communication', 'read', 'write'})
        assert len(both) == 3 and both == sorted(both)
        assert len(names(flags('communication', 'read', 'write'), {'read', 'write'})) == 1
        german = set(i18n.catalog('de').values())
        assert all(part in german for part in both)

    def test_every_flag_has_its_own_name_in_the_refusal(self):
        shown = {}
        for name in FLAG_NAMES:
            current = flags(*FLAG_NAMES)
            requested = {**current, name: False}
            with using_language('de'), pytest.raises(EditError) as caught:
                set_object_flags(with_flags(flag_project(), O1, **current), DEVICE_A, O1, requested, current,
                                 frozenset({name}))
            shown[name] = caught.value.args[0].values['flags']

        assert len(set(shown.values())) == 6
        german = set(i18n.catalog('de').values())
        assert all(name in german for name in shown.values())

    def test_an_object_of_another_device_is_not_found(self):
        with refused(NotFound):
            self.set(flag_project(), dict(BASE), object_id=OB)

    def test_an_unknown_device_is_not_found(self):
        with refused(NotFound):
            self.set(flag_project(), dict(BASE), device=hex_unknown())

    def test_an_unknown_object_is_not_found(self):
        with refused(NotFound):
            self.set(flag_project(), dict(BASE), object_id=f'{DEVICE_A}/O-9')

    @pytest.mark.parametrize('broken', [
        lambda: {k: True for k in list(FLAG_KEYS)[:5]}, lambda: {**flags(), 'extra': False},
        lambda: {**flags(), 'write': 1}, lambda: {**flags(), 'write': None}, lambda: {**flags(), 'read': 'true'},
        lambda: {}], ids=['short', 'long', 'integer', 'none', 'text', 'empty'])
    def test_flags_that_are_no_complete_set_of_truth_values_are_refused(self, broken):
        raw = flag_project()

        with refused(EditError) as caught:
            self.set(raw, broken())
        with refused(EditError) as expected:
            self.set(raw, dict(BASE), expected=broken())

        assert not isinstance(caught.value, (NotFound, FlagConflict))
        assert caught.value.args[0].source == expected.value.args[0].source
        assert raw == flag_project()

    def test_the_four_refusals_answer_with_different_texts(self):
        shape = source_of(lambda: self.set(flag_project(), {}))
        conflict = source_of(lambda: self.set(flag_project(), dict(BASE), expected=flags('write')))
        locked = source_of(lambda: self.set(flag_project(), flags(), fixed=frozenset({'read'})))
        with refused(NotFound) as missing:
            self.set(flag_project(), dict(BASE), object_id=OB)

        assert len({shape, conflict, locked, missing.value.args[0].source}) == 4

    def test_flags_that_differ_from_the_stored_ones_are_a_conflict(self):
        with refused(FlagConflict):
            self.set(flag_project(), flags('write'), expected=flags('write'))

    def test_a_conflict_changes_nothing(self):
        raw = flag_project()

        with refused(FlagConflict):
            self.set(raw, flags('update'), expected=flags('transmit'))

        assert raw == flag_project()

    def test_the_conflict_is_found_before_the_fixed_flags_are_checked(self):
        with refused(FlagConflict):
            self.set(flag_project(), flags(), expected=flags('write'), fixed=frozenset({'read'}))


def hex_unknown():
    return 'f' * 32
