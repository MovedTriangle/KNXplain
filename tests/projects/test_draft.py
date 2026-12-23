"""Tests of `projects.draft`: the draft of planned changes, kept in memory and in a JSON file."""
import copy
import json
import logging
import re
import threading
from datetime import datetime, timezone

import pytest

from configuration.conftest import refused
from knxplain.devices.keys import UnsupportedArtifact
from knxplain.i18n import t
from downloads.ids import safe_id
from knxplain.projects import draft
from knxplain.projects.changes import (
    CreateGroupAddress, LinkObject, RemoveFunctionUnit, change_to_dict, placeholder_group_name)
from knxplain.projects.draft import DraftConflict, DraftStore
from knxplain.projects.functions import FunctionPlan, plan_function, plan_function_edit
from knxplain.projects.linking import LinkPlan, plan_link
from projects.linking_data import House, fresh_caches, german, home, planned, says  # noqa: F401


def custom(model, n, address='7/1/20', name='Licht', sender=None, receiver=None):
    """A plan that creates `address` and links two objects."""
    plan = plan_link(model, sender or n.key, receiver or n.channels[0], name, custom_address=address)
    assert plan.ok, plan.errors
    return plan


def reuse(model, sender, receiver):
    plan = plan_link(model, sender, receiver)
    assert plan.ok, plan.errors
    return plan


def function(model, n, name='Licht', channel=0):
    plan = plan_function(model, template_id='switch', name=name, room_id=n.kitchen,
                         bindings={'switch': [n.channels[channel]]})
    assert plan.ok, plan.errors
    return plan


@pytest.fixture
def world():
    house, n = home()
    return house.model(), n


class TestAddingPlans:
    def test_a_plan_without_errors_is_added_as_a_record(self, world):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)

        record = store.add(plan)

        assert record['sender'] == n.key and record['receiver'] == n.channels[0]
        assert record['address'] == '7/1/20'
        assert record['warnings'] == [] and record['descriptions'] == list(plan.descriptions)
        assert record['changes'] == [change_to_dict(c) for c in plan.changes]
        assert 'kind' not in record and 'reservation_warnings' not in record
        assert store.plans() == [record]

    def test_the_model_of_the_draft_holds_the_changes(self, world):
        model, n = world
        store = DraftStore(model)

        store.add(custom(model, n))

        assert '7/1/20' in store.model.group_addresses
        assert store.model.objects[n.key].group_addresses == ('7/1/20',)
        assert '7/1/20' not in model.group_addresses

    def test_a_record_gets_an_identifier_of_eight_hex_characters_and_a_creation_time(self, world):
        model, n = world
        store = DraftStore(model)

        record = store.add(custom(model, n))

        assert re.fullmatch(r'[0-9a-f]{8}', record['id'])
        created = datetime.fromisoformat(record['created'])
        assert created.utcoffset().total_seconds() == 0
        assert abs((datetime.now(timezone.utc) - created).total_seconds()) < 60

    def test_the_creation_time_is_in_utc_and_in_whole_seconds(self, world, monkeypatch):
        model, n = world

        class Clock:
            @staticmethod
            def now(zone):
                return datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=zone)

        monkeypatch.setattr(draft, 'datetime', Clock)

        record = DraftStore(model).add(custom(model, n))

        assert record['created'] == '2026-01-02T03:04:05+00:00'

    def test_two_records_get_different_identifiers(self, world):
        model, n = world
        store = DraftStore(model)

        first = store.add(custom(model, n))
        second = store.add(custom(store.model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1]))

        assert first['id'] != second['id']
        assert [p['id'] for p in store.plans()] == [first['id'], second['id']]

    def test_a_plan_with_errors_is_refused(self, world):
        model, n = world
        store = DraftStore(model)

        with refused():
            store.add(LinkPlan('a', 'b', errors=('x',)))
        with refused():
            store.add(LinkPlan('a', 'b'))

        assert store.plans() == []

    def test_the_warnings_and_the_reservation_warnings_are_kept(self, world):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n, address='3/2/9')

        record = store.add(plan)

        assert record['reservation_warnings'] == list(plan.reservation_warnings) and plan.reservation_warnings

    def test_the_warnings_of_the_plan_are_copied_into_the_record(self, world):
        house, n = home()
        house.objects[n.key]['dpts'] = []
        model = house.model()
        plan = custom(model, n)

        record = DraftStore(model).add(plan)

        assert record['warnings'] == list(plan.warnings) and record['warnings']

    def test_a_function_plan_adds_its_function_its_addresses_and_its_reservation(self, world):
        model, n = world
        store = DraftStore(model)
        plan = function(model, n)

        record = store.add(plan)

        assert record['kind'] == 'function'
        assert record['function'] == plan.function
        assert record['addresses'] == list(plan.addresses)
        assert record['reservation'] == plan.reservation
        assert record['address'] == '1/0/10'

    def test_the_record_does_not_share_its_data_with_the_plan_or_with_the_store(self, world):
        model, n = world
        store = DraftStore(model)
        plan = function(model, n)

        record = store.add(plan)
        record['function']['name'] = 'changed'
        record['function']['roles']['switch']['address'] = 'changed'
        record['addresses'][0]['address'] = 'changed'
        record['addresses'][0]['objects'].append('changed')
        record['reservation']['start'] = 'changed'
        record['changes'].clear()
        plan.function['name'] = 'later'
        plan.function['roles']['switch']['address'] = 'later'
        plan.addresses[0]['objects'].append('later')
        plan.reservation['start'] = 'later'

        assert record['function']['name'] == 'changed'
        stored = store.plans()[0]
        assert stored['function']['name'] == 'Licht'
        assert stored['function']['roles']['switch']['address'] == '1/0/10'
        assert stored['addresses'][0]['address'] == '1/0/10' and stored['addresses'][0]['objects'] == [n.channels[0]]
        assert stored['reservation']['start'] == '1/0/10' and stored['changes']

    def test_the_reservation_warnings_of_the_record_are_copies_too(self, world):
        model, n = world
        store = DraftStore(model)
        plan = plan_function(model, template_id='switch', name='Licht', room_id=n.kitchen,
                             bindings={'switch': [n.channels[0]]}, addresses={'switch': '1/0/5'})
        assert plan.reservation_warnings

        record = store.add(plan)
        record['reservation_warnings'][0]['owner_id'] = 'changed'
        plan.reservation_warnings[0]['owner_id'] = 'later'

        assert store.plans()[0]['reservation_warnings'][0]['owner_id'] == 'central:1/0'

    def test_the_plans_that_the_store_returns_are_copies(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))

        store.plans()[0]['changes'].clear()
        store.plans().clear()

        assert len(store.plans()) == 1 and store.plans()[0]['changes']

    def test_a_plan_that_does_not_fit_the_project_is_refused_and_changes_nothing(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))
        twin = custom(model, n)

        with pytest.raises(ValueError):
            store.add(twin)

        assert len(store.plans()) == 1

    def test_many_plans_are_added_in_one_step(self, world):
        model, n = world
        store = DraftStore(model)
        plans = [custom(model, n), custom(model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1])]

        records = store.add_many(plans)

        assert [r['address'] for r in records] == ['7/1/20', '7/1/21']
        assert store.plans() == records

    def test_many_plans_are_added_after_the_ones_that_exist(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(custom(model, n))

        records = store.add_many([custom(model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1])])

        assert [p['id'] for p in store.plans()] == [first['id'], records[0]['id']]

    def test_many_plans_are_added_all_or_none(self, world):
        model, n = world
        store = DraftStore(model)
        good = custom(model, n)
        bad = LinkPlan('a', 'b', errors=('x',))

        with refused():
            store.add_many([good, bad])
        with pytest.raises(ValueError):
            store.add_many([good, custom(model, n)])

        assert store.plans() == []

    def test_no_plans_at_all_are_a_valid_step(self, world):
        model, n = world

        assert DraftStore(model).add_many([]) == []

    def test_the_records_of_many_plans_are_copies(self, world):
        model, n = world
        store = DraftStore(model)

        store.add_many([custom(model, n)])[0]['changes'].clear()

        assert store.plans()[0]['changes']


class TestRemovingPlans:
    def test_a_plan_is_removed_by_its_id(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(custom(model, n))
        second = store.add(custom(store.model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1]))

        assert store.remove(first['id']) is True

        assert [p['id'] for p in store.plans()] == [second['id']]
        assert '7/1/20' not in store.model.group_addresses and '7/1/21' in store.model.group_addresses

    def test_a_plan_that_does_not_exist_is_not_removed(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))

        assert store.remove('nothing') is False
        assert len(store.plans()) == 1

    def test_the_first_plan_is_found_when_the_id_is_at_index_zero(self, world):
        model, n = world
        store = DraftStore(model)
        record = store.add(custom(model, n))

        assert store.remove(record['id']) is True
        assert store.plans() == []

    def test_a_plan_whose_address_a_later_plan_uses_stays(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(custom(model, n))
        store.add(reuse(store.model, n.key_living, n.channels[0]))

        with refused(DraftConflict) as caught:
            store.remove(first['id'])

        assert '7/1/20' in caught.value.args[0].values['addresses']
        assert len(store.plans()) == 2

    def test_the_addresses_in_the_refusal_are_sorted_and_joined(self, world):
        model, n = world
        store = DraftStore(model)
        plan = plan_function(model, template_id='switch', name='Licht', room_id=n.kitchen,
                             dpts={'switch_status': '1.011'},
                             bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})
        first = store.add(plan)
        store.add(reuse(store.model, n.key, n.channels[0]))

        with refused(DraftConflict) as caught:
            store.remove(first['id'])

        assert caught.value.args[0].values['addresses'] == '1/0/10, 1/0/11'

    def test_a_plan_that_a_later_plan_needs_stays_even_without_a_shared_address(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(function(model, n))
        later = copy.deepcopy(store.plans()[0])
        later.update(id='later001', changes=[change_to_dict(RemoveFunctionUnit(first['function']['id']))])
        store._set([*store.plans(), later])

        with refused(DraftConflict) as caught:
            store.remove(first['id'])

        assert caught.value.args[0].source == (
            'Later changes need this function or its reserved area. Remove them first.')
        assert len(store.plans()) == 2

    def test_a_later_plan_of_another_address_does_not_stop_the_removal(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(custom(model, n))
        store.add(custom(store.model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1]))

        assert store.remove(first['id']) is True

    def test_an_earlier_plan_that_uses_the_address_does_not_stop_the_removal(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(custom(model, n, '7/1/20', 'Eins'))
        second = store.add(custom(store.model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1]))

        assert store.remove(second['id']) is True
        assert [p['id'] for p in store.plans()] == [first['id']]

    def test_the_whole_draft_is_cleared(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))

        store.clear()

        assert store.plans() == [] and store.model.group_addresses.keys() == model.group_addresses.keys()


class TestReplacingAFunction:
    def test_the_plan_of_a_function_is_replaced_and_keeps_its_id_and_creation_time(self, world):
        model, n = world
        store = DraftStore(model)
        original = store.add(function(model, n))
        edited = plan_function(model, template_id='switch', name='Anders', room_id=n.kitchen,
                               bindings={'switch': [n.channels[1]]})

        record = store.replace_function(original['function']['id'], edited)

        assert record['id'] == original['id'] and record['created'] == original['created']
        assert record['function']['name'] == 'Anders'
        assert store.plans() == [record]

    def test_the_creation_time_of_the_old_record_is_kept_and_not_taken_from_the_clock(self, world, monkeypatch):
        model, n = world
        times = iter(datetime(2026, 1, 1, 0, 0, second, tzinfo=timezone.utc) for second in range(1, 10))

        class Clock:
            @staticmethod
            def now(zone):
                return next(times)

        monkeypatch.setattr(draft, 'datetime', Clock)
        store = DraftStore(model)
        original = store.add(function(model, n))
        edited = plan_function(model, template_id='switch', name='Anders', room_id=n.kitchen,
                               bindings={'switch': [n.channels[1]]})

        record = store.replace_function(original['function']['id'], edited)

        assert original['created'] == '2026-01-01T00:00:01+00:00'
        assert record['created'] == original['created'] and store.plans()[0]['created'] == original['created']

    def test_the_record_that_is_returned_is_a_copy(self, world):
        model, n = world
        store = DraftStore(model)
        original = store.add(function(model, n))
        edited = plan_function(model, template_id='switch', name='Anders', room_id=n.kitchen,
                               bindings={'switch': [n.channels[1]]})

        record = store.replace_function(original['function']['id'], edited)
        record['changes'][0]['address'] = 'changed'
        record['function']['roles']['switch']['address'] = 'changed'

        assert store.plans()[0]['changes'][0]['address'] == '1/0/10'
        assert store.plans()[0]['function']['roles']['switch']['address'] == '1/0/10'

    def test_the_removal_of_the_old_unit_is_not_part_of_the_new_changes(self, world):
        model, n = world
        store = DraftStore(model)
        original = store.add(function(model, n))
        edited = plan_function_edit(store.model, original['function']['id'], name='Anders')
        assert any(isinstance(c, RemoveFunctionUnit) for c in edited.changes)

        record = store.replace_function(original['function']['id'], edited)

        assert not any(c['kind'] == 'remove_function_unit' for c in record['changes'])
        assert store.model.project_data()['function_units'][original['function']['id']]['name'] == 'Anders'

    def test_a_plan_in_front_and_a_plan_behind_stay_in_place(self, world):
        model, n = world
        store = DraftStore(model)
        before = store.add(custom(model, n, '7/1/20', 'Vor', n.key_living, n.channels[3]))
        original = store.add(function(store.model, n))
        after = store.add(custom(store.model, n, '7/1/21', 'Nach', n.key_living, n.channels[2]))
        edited = plan_function_edit(store.model, original['function']['id'], name='Anders')

        store.replace_function(original['function']['id'], edited)

        assert [p['id'] for p in store.plans()] == [before['id'], original['id'], after['id']]
        assert store.plans()[1]['function']['name'] == 'Anders'

    def test_a_function_that_the_draft_does_not_hold_is_refused(self, world):
        model, n = world
        store = DraftStore(model)

        with refused(DraftConflict) as caught:
            store.replace_function('f' * 32, function(model, n))

        assert caught.value.args[0].source == 'This function draft no longer exists.'

    def test_a_plan_with_errors_is_refused_before_the_draft_is_searched(self, world):
        model, n = world
        store = DraftStore(model)

        with refused(ValueError) as caught:
            store.replace_function('f' * 32, FunctionPlan(errors=('x',)))

        assert not isinstance(caught.value, DraftConflict)

    def test_later_plans_that_need_the_old_addresses_stop_the_replacement(self, world):
        model, n = world
        store = DraftStore(model)
        original = store.add(function(model, n))
        store.add(reuse(store.model, n.key, n.channels[0]))
        edited = plan_function(model, template_id='switch', name='Anders', room_id=n.kitchen,
                               bindings={'switch': [n.channels[1]]}, addresses={'switch': '1/0/15'})

        with refused(DraftConflict) as caught:
            store.replace_function(original['function']['id'], edited)

        assert caught.value.args[0].source.startswith('Later changes need the previous role addresses')
        assert store.plans()[0]['function']['name'] == 'Licht'

    def test_a_plan_that_is_not_a_function_draft_is_not_found_by_its_function(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))

        with refused(DraftConflict):
            store.replace_function('f' * 32, function(model, n))


class TestTakeNotes:
    def test_the_notes_are_given_once(self, world):
        model, n = world
        store = DraftStore(model)
        store.notes.append('eins')

        assert store.take_notes() == ['eins']
        assert store.take_notes() == []
        assert store.notes == []

    def test_a_new_draft_has_no_notes(self, world):
        model, n = world

        assert DraftStore(model).take_notes() == []


class TestPersistence:
    def test_the_draft_is_written_to_the_file_in_the_documented_format(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'sub' / 'deeper' / 'draft.json'
        store = DraftStore(model, path)

        record = store.add(custom(model, n, name='Küche Licht'))

        data = json.loads(path.read_text(encoding='utf-8'))
        assert data == {'format': 'knxplain-link-draft', 'version': 2, 'plans': [record]}
        assert 'Küche Licht' in path.read_text(encoding='utf-8')
        assert path.read_text(encoding='utf-8').startswith('{\n ')

    def test_no_temporary_file_stays_behind(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        store = DraftStore(model, path)

        store.add(custom(model, n))
        store.clear()

        assert sorted(p.name for p in tmp_path.iterdir()) == ['draft.json']

    def test_a_stored_draft_is_loaded_by_the_next_store(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        record = DraftStore(model, path).add(custom(model, n))

        again = DraftStore(model, path)

        assert again.plans() == [record]
        assert '7/1/20' in again.model.group_addresses

    def test_a_store_without_a_path_writes_nothing(self, world, tmp_path):
        model, n = world

        DraftStore(model).add(custom(model, n))

        assert list(tmp_path.iterdir()) == []

    def test_a_path_that_does_not_exist_gives_an_empty_draft(self, world, tmp_path):
        model, n = world

        store = DraftStore(model, tmp_path / 'none.json')

        assert store.plans() == [] and store.model is model

    def test_the_file_is_rewritten_after_every_change(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        store = DraftStore(model, path)
        record = store.add(custom(model, n))

        store.remove(record['id'])

        assert json.loads(path.read_text())['plans'] == []

    def test_a_refused_change_leaves_the_file_as_it_was(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        store = DraftStore(model, path)
        store.add(custom(model, n))
        before = path.read_text()

        with pytest.raises(ValueError):
            store.add(custom(model, n))

        assert path.read_text() == before

    @pytest.mark.parametrize('content', [
        'no json', '', '{}', '{"format": "other", "version": 2, "plans": []}',
        '{"format": "knxplain-link-draft", "version": 2}',
        '{"format": "knxplain-link-draft", "version": 2, "plans": 5}',
        '{"format": "knxplain-link-draft", "version": 2, "plans": [{"changes": [{"kind": "nothing"}]}]}',
        '{"format": "knxplain-link-draft", "version": 2, "plans": [{}]}',
    ], ids=safe_id)
    def test_a_file_that_does_not_fit_is_moved_aside_and_the_draft_starts_empty(self, content, world, tmp_path, caplog):
        model, n = world
        path = tmp_path / 'draft.json'
        path.write_text(content)

        with caplog.at_level(logging.ERROR, logger='knxplain'):
            store = DraftStore(model, path)

        assert store.plans() == [] and store.model is model
        assert not path.exists()
        assert (tmp_path / 'draft.broken').read_text() == content
        assert str(path) in caplog.text and str(tmp_path / 'draft.broken') in caplog.text

    @pytest.mark.parametrize('content', ['[]', '5', 'null', '"text"'], ids=safe_id)
    def test_a_file_that_holds_no_json_object_is_moved_aside_like_any_damaged_file(self, content, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        path.write_text(content)

        store = DraftStore(model, path)

        assert store.plans() == [] and (tmp_path / 'draft.broken').read_text() == content

    def test_a_file_with_a_plan_that_does_not_fit_the_project_is_moved_aside(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        record = DraftStore(model, path).add(custom(model, n))
        house, _ = home()
        house.group('7/1/20', 'jetzt vorhanden')
        taken = house.model()

        store = DraftStore(taken, path)

        assert store.plans() == [] and (tmp_path / 'draft.broken').exists()

    @pytest.mark.parametrize('content', [
        '{"format": "knxplain-link-draft", "version": 1, "plans": []}',
        '{"plans": []}',
        '{"format": "knxplain-link-draft", "version": "2", "plans": []}',
        '{"format": "knxplain-link-draft", "version": 3, "plans": []}',
        '{"format": "knxplain-link-draft", "plans": []}',
    ], ids=safe_id)
    def test_an_unsupported_old_file_stops_the_load_and_stays_where_it_is(self, content, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        path.write_text(content)

        with refused(UnsupportedArtifact):
            DraftStore(model, path)

        assert path.read_text() == content and not (tmp_path / 'draft.broken').exists()

    def test_a_file_that_a_later_start_broke_is_replaced_in_the_broken_file(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        (tmp_path / 'draft.broken').write_text('old')
        path.write_text('no json')

        DraftStore(model, path)

        assert (tmp_path / 'draft.broken').read_text() == 'no json'

    def test_a_loaded_draft_is_checked_by_the_same_rules_as_a_new_one(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        record = DraftStore(model, path).add(custom(model, n))
        data = json.loads(path.read_text())
        data['plans'].append(copy.deepcopy(data['plans'][0]))
        path.write_text(json.dumps(data))

        store = DraftStore(model, path)

        assert store.plans() == [] and (tmp_path / 'draft.broken').exists()


class TestReload:
    def test_the_draft_is_built_again_on_a_new_base_from_the_file(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        store = DraftStore(model, path)
        record = store.add(custom(model, n))
        house, _ = home()
        house.sends(n.button, 'O-9', 9)
        other = house.model()

        store.reload(other)

        assert store.plans() == [record]
        assert store.model is not model and 'O-9' not in store.model.group_addresses

    def test_without_a_file_the_draft_is_empty_after_a_reload(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))

        store.reload(model)

        assert store.plans() == [] and store.model is model

    def test_the_new_base_is_the_one_the_next_plans_are_checked_against(self, world):
        model, n = world
        store = DraftStore(model)
        house, _ = home()
        house.group('7/1/20', 'vorhanden')
        taken = house.model()

        store.reload(taken)

        with pytest.raises(ValueError):
            store.add(custom(model, n))


def structure(model):
    return {a: sorted(g.participants and [p.object_id for p in g.participants] or []) for a, g in
            model.group_addresses.items()}


class TestRebase:
    @staticmethod
    def arrived(model, plan, *, keep=None):
        """The project after the device reading brought (a part of) a plan to the devices."""
        changes = list(plan.changes) if keep is None else [plan.changes[i] for i in keep]
        return model.with_changes(changes)

    def test_a_draft_that_still_fits_is_kept_as_it_is(self, world):
        model, n = world
        store = DraftStore(model)
        record = store.add(custom(model, n))
        house, _ = home()
        house.sends(n.button, 'O-9', 9)

        dropped = store.rebase(house.model())

        assert dropped == [] and store.plans() == [record]
        assert store.take_notes() == []

    def test_a_plan_that_the_devices_hold_completely_leaves_the_draft_with_a_note(self, world):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)
        store.add(plan)

        dropped = store.rebase(self.arrived(model, plan))

        assert dropped == [] and store.plans() == []
        assert len(store.take_notes()) == 1

    def test_the_note_of_a_fulfilled_plan_names_the_link(self, world, german):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)
        store.add(plan)

        store.rebase(self.arrived(model, plan))

        note, = store.take_notes()
        assert says(note, '{plan}: arrived in the device, the draft is dropped.')
        assert 'Taster Kueche' in note and 'Aktor' in note

    def test_a_plan_that_the_devices_hold_in_part_keeps_its_open_changes(self, world, german):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)
        store.add(plan)

        dropped = store.rebase(self.arrived(model, plan, keep=[0, 1]))

        assert dropped == []
        kept, = store.plans()
        assert kept['changes'] == [change_to_dict(plan.changes[2])]
        note, = store.take_notes()
        assert says(note, '{plan}: parts arrived in the device, {count} change stays open.')
        assert note.values['count'] == 1
        assert says(note.values['plan'], 'Link draft {sender} → {receiver}')
        assert 'Taster Kueche' in note and 'Aktor' in note

    def test_two_open_changes_are_counted_in_the_plural(self, world, german):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)
        store.add(plan)

        store.rebase(self.arrived(model, plan, keep=[0]))

        kept, = store.plans()
        assert len(kept['changes']) == 2
        note, = store.take_notes()
        assert says(note, '{plan}: parts arrived in the device, {count} changes stay open.')
        assert note.values['count'] == 2 and 'Taster Kueche' in note

    def test_the_note_of_a_discarded_plan_names_the_object_as_the_new_project_knows_it(self, world, german):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))
        house, _ = home()
        house.devices[n.button]['name'] = 'Taster Neu'
        del house.objects[n.channels[0]]
        house.devices[n.actuator]['communication_object_ids'].remove(n.channels[0])

        store.rebase(house.model())

        note, = store.take_notes()
        assert 'Taster Neu' in note and 'Taster Kueche' not in note and 'Aktor' in note

    def test_a_plan_of_a_file_whose_sender_is_unknown_is_named_with_the_words_for_an_object_that_is_gone(
            self, world, german, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        plan = custom(model, n)
        DraftStore(model, path).add(plan)
        data = json.loads(path.read_text())
        data['plans'][0]['sender'] = 'ghost'
        path.write_text(json.dumps(data))
        store = DraftStore(model, path)

        store.rebase(self.arrived(model, plan, keep=[0, 1]))

        note, = store.take_notes()
        assert says(note.values['plan'], 'Link draft {sender} → {receiver}')
        assert says(note.values['plan'].values['sender'], 'an object that no longer exists')

    def test_an_address_that_the_devices_hold_under_another_name_is_not_created_again(self, world):
        model, n = world
        store = DraftStore(model)
        store.add(custom(model, n))
        house, _ = home()
        house.group('7/1/20', 'Name aus dem Geraet')

        dropped = store.rebase(house.model())

        assert dropped == []
        kept, = store.plans()
        assert [c['kind'] for c in kept['changes']] == ['link_object', 'link_object']

    def test_a_plan_whose_objects_are_gone_is_dropped_and_named_by_its_objects(self, world, german):
        model, n = world
        store = DraftStore(model)
        record = store.add(custom(model, n))
        house, _ = home()
        del house.objects[n.channels[0]]
        house.devices[n.actuator]['communication_object_ids'].remove(n.channels[0])

        dropped = store.rebase(house.model())

        assert dropped == [record['id']] and store.plans() == []
        note, = store.take_notes()
        assert says(note, '{plan} discarded: no longer fits the state of the devices.')
        assert 'Taster Kueche' in note and 'Aktor' in note

    def test_the_kept_plans_stay_in_order_and_only_the_failing_ones_leave(self, world):
        model, n = world
        store = DraftStore(model)
        first = store.add(custom(model, n, '7/1/20', 'Eins'))
        second = store.add(custom(store.model, n, '7/1/21', 'Zwei', n.key_living, n.channels[1]))
        third = store.add(custom(store.model, n, '7/1/22', 'Drei', n.key, n.channels[2]))
        house, _ = home()
        del house.objects[n.channels[1]]
        house.devices[n.actuator]['communication_object_ids'].remove(n.channels[1])

        dropped = store.rebase(house.model())

        assert dropped == [second['id']]
        assert [p['id'] for p in store.plans()] == [first['id'], third['id']]

    def test_the_new_base_is_the_base_of_the_draft(self, world):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)
        store.add(plan)
        house, _ = home()
        house.sends(n.button, 'O-9', 9)

        store.rebase(house.model())

        assert f'{n.button}/O-9' in store.model.objects
        assert '7/1/20' in store.model.group_addresses

    def test_the_draft_file_follows_the_rebase(self, world, tmp_path):
        model, n = world
        path = tmp_path / 'draft.json'
        store = DraftStore(model, path)
        plan = custom(model, n)
        store.add(plan)

        store.rebase(self.arrived(model, plan))

        assert json.loads(path.read_text())['plans'] == []

    def test_a_function_that_one_device_already_holds_keeps_its_unit_and_its_open_links(self, world):
        model, n = world
        store = DraftStore(model)
        plan = plan_function(model, template_id='switch', name='Licht', room_id=n.kitchen,
                             bindings={'switch': [n.channels[0], n.channels[1]]})
        store.add(plan)
        arrived = model.with_changes([plan.changes[0], plan.changes[1]])

        dropped = store.rebase(arrived)

        assert dropped == []
        kept, = store.plans()
        kinds = [c['kind'] for c in kept['changes']]
        assert kinds == ['link_object', 'add_function_unit']

    def test_a_placeholder_address_of_the_device_is_not_held_by_the_draft(self, world):
        model, n = world
        store = DraftStore(model)
        plan = custom(model, n)
        store.add(plan)
        house, _ = home()
        placeholder = placeholder_group_name('7/1/20')
        house.group('7/1/20', str(placeholder))
        house.objects[n.key]['group_address_links'] = ['7/1/20']
        base = house.model()

        dropped = store.rebase(base)

        assert dropped == []
        kept, = store.plans()
        assert [c['kind'] for c in kept['changes']][0] == 'create_group_address'
        assert base.group_addresses['7/1/20'].name == str(placeholder)
        assert store.model.group_addresses['7/1/20'].name == 'Licht'


class TestHolds:
    @staticmethod
    def raw():
        house, n = home()
        house.group('7/1/20', 'Licht')
        house.objects[n.key]['group_address_links'] = ['7/1/20']
        return house.raw(), n

    def test_a_group_address_that_exists_is_held(self):
        raw, n = self.raw()

        assert DraftStore._holds(raw, change_to_dict(CreateGroupAddress('7/1/20', 'x', None))) is True

    def test_a_group_address_that_does_not_exist_is_not_held(self):
        raw, n = self.raw()

        assert DraftStore._holds(raw, change_to_dict(CreateGroupAddress('7/1/21', 'x', None))) is False

    def test_a_placeholder_address_is_not_held(self):
        raw, n = self.raw()
        raw['group_addresses']['7/1/20']['name'] = str(placeholder_group_name('7/1/20'))

        assert DraftStore._holds(raw, change_to_dict(CreateGroupAddress('7/1/20', 'x', None))) is False

    def test_a_link_that_exists_is_held(self):
        raw, n = self.raw()

        assert DraftStore._holds(raw, change_to_dict(LinkObject(n.key, '7/1/20'))) is True

    @pytest.mark.parametrize('object_id,address', [('missing', '7/1/20'), ('KEY', '7/1/21')])
    def test_a_link_that_does_not_exist_is_not_held(self, object_id, address):
        raw, n = self.raw()

        link = LinkObject(n.key if object_id == 'KEY' else object_id, address)

        assert DraftStore._holds(raw, change_to_dict(link)) is False

    def test_a_link_of_an_object_that_exists_but_has_no_links_is_not_held(self):
        raw, n = self.raw()

        assert DraftStore._holds(raw, change_to_dict(LinkObject(n.channels[0], '7/1/20'))) is False

    @pytest.mark.parametrize('kind', ['add_function_unit', 'remove_function_unit', 'restore_object_link_order', 'x'])
    def test_every_other_kind_is_not_held(self, kind):
        raw, n = self.raw()

        assert DraftStore._holds(raw, {'kind': kind, 'address': '7/1/20', 'object_id': n.key}) is False


class TestPlanLabel:
    def test_a_function_draft_is_named_by_its_function(self, german):
        label = DraftStore._plan_label({'kind': 'function', 'function': {'name': 'Licht'}})

        assert says(label, 'Function draft {name}') and 'Licht' in label

    def test_a_function_without_a_name_has_no_trailing_blank(self):
        label = DraftStore._plan_label({'kind': 'function', 'function': {}})

        assert label == str(t('Function draft {name}', name='')).rstrip()
        assert label == label.rstrip() and 'None' not in label

    def test_a_link_draft_is_named_by_device_and_object_of_both_objects(self, world, german):
        model, n = world
        plan = {'sender': n.key, 'receiver': n.channels[0]}

        label = DraftStore._plan_label(plan, model)

        assert says(label, 'Link draft {sender} → {receiver}')
        assert f"Taster Kueche › {model.objects[n.key].label}" in label
        assert f"Aktor › {model.objects[n.channels[0]].label}" in label

    def test_the_first_model_that_knows_the_object_names_it(self, world, german):
        model, n = world
        house, _ = home()
        house.devices[n.button]['name'] = 'Umbenannt'
        other = house.model()

        label = DraftStore._plan_label({'sender': n.key, 'receiver': n.channels[0]}, other, model)

        assert 'Umbenannt' in label and 'Taster Kueche' not in label

    def test_a_later_model_names_an_object_that_the_first_does_not_know(self, world, german):
        model, n = world
        house, _ = home()
        del house.objects[n.key]
        house.devices[n.button]['communication_object_ids'].remove(n.key)

        label = DraftStore._plan_label({'sender': n.key, 'receiver': n.channels[0]}, house.model(), model)

        assert 'Taster Kueche' in label

    def test_an_object_that_no_model_knows_is_named_as_gone(self, world, german):
        model, n = world

        label = DraftStore._plan_label({'sender': 'x', 'receiver': 'y'}, model)

        assert says(label.values['sender'], 'an object that no longer exists')
        assert says(label.values['receiver'], 'an object that no longer exists')

    def test_without_a_model_every_object_is_gone(self, german):
        label = DraftStore._plan_label({'sender': 'x', 'receiver': 'y'})

        assert says(label.values['sender'], 'an object that no longer exists')
        assert says(label.values['receiver'], 'an object that no longer exists')


class TestThreadSafety:
    def test_plans_can_be_read_while_another_thread_adds(self, world):
        model, n = world
        store = DraftStore(model)
        pairs = [(n.key, n.channels[0]), (n.key_living, n.channels[1]), (n.key, n.channels[2]),
                 (n.key_living, n.channels[3])]
        failures = []

        def add(index, pair):
            try:
                store.add(custom(model, n, f'7/1/{20 + index}', f'Licht {index}', *pair))
            except ValueError:
                failures.append(index)

        threads = [threading.Thread(target=add, args=(i, p)) for i, p in enumerate(pairs)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(store.plans()) + len(failures) == 4
        assert len(store.plans()) >= 1
