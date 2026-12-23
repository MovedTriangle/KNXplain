"""Tests of `projects.linking_batch`: related connection entries planned one after the other."""
import copy

from knxplain.projects.custom_addresses import digest
from knxplain.projects.functions import function_plan_to_dict
from knxplain.projects.linking import plan_to_dict
from knxplain.projects.linking_batch import plan_connections
from projects.linking_data import fresh_caches, home  # noqa: F401


def consumer(n, template='switch', name='Licht', channel=0, room=None):
    return {'kind': 'consumer', 'request': {'template_id': template, 'name': name, 'room_id': room or n.kitchen,
                                           'bindings': {'switch': [n.channels[channel]]}}}


def connection(sender, receiver, **extra):
    return {'kind': 'link', 'request': {'sender': sender, 'receiver': receiver, **extra}}


class TestPlanConnections:
    def test_without_entries_the_answer_is_ok_and_empty(self):
        house, n = home()
        model = house.model()

        plans, result = plan_connections(model, [])

        assert plans == []
        assert result == {'ok': True, 'entries': [], 'preview_token': digest({'project': model.project_data(),
                                                                              'entries': []})}

    def test_a_consumer_entry_is_planned_as_a_function(self):
        house, n = home()
        model = house.model()
        entry = consumer(n)

        plans, result = plan_connections(model, [entry])

        assert len(plans) == 1 and plans[0].ok
        assert result['ok'] is True
        assert result['entries'] == [{'kind': 'consumer', **function_plan_to_dict(plans[0])}]
        assert result['entries'][0]['address'] == '1/0/10'

    def test_every_other_entry_is_planned_as_a_link(self):
        house, n = home()
        house.group('1/1/1', 'Licht')
        house.objects[n.key]['group_address_links'] = ['1/1/1']
        model = house.model()

        plans, result = plan_connections(model, [connection(n.key, n.channels[0])])

        assert plans[0].ok and plans[0].address == '1/1/1'
        assert result['entries'] == [{'kind': 'link', **plan_to_dict(plans[0])}]

    def test_the_kind_of_an_entry_is_kept_in_its_preview(self):
        house, n = home()
        entry = {**connection(n.key, n.channels[0]), 'kind': 'anything'}

        _, result = plan_connections(house.model(), [entry])

        assert result['entries'][0]['kind'] == 'anything'

    def test_a_later_entry_sees_the_changes_of_an_earlier_one(self):
        house, n = home()
        model = house.model()
        entries = [consumer(n), connection(n.key, n.channels[0])]

        plans, result = plan_connections(model, entries)

        assert [p.ok for p in plans] == [True, True]
        assert plans[1].address == '1/0/10'
        assert result['ok'] is True

    def test_the_same_link_without_the_first_entry_is_not_possible(self):
        house, n = home()

        plans, result = plan_connections(house.model(), [connection(n.key, n.channels[0])])

        assert not plans[0].ok and result['ok'] is False

    def test_an_entry_that_is_not_ok_changes_nothing_for_the_next_one(self):
        house, n = home()
        broken = consumer(n, template='unknown')
        entries = [broken, consumer(n, name='Zweite', channel=1), connection(n.key, n.channels[0])]

        plans, result = plan_connections(house.model(), entries)

        assert [p.ok for p in plans] == [False, True, False]
        assert plans[1].address == '1/0/10'
        assert result['ok'] is False
        assert [e['ok'] for e in result['entries']] == [False, True, False]

    def test_the_answer_is_not_ok_if_any_entry_is_not_ok(self):
        house, n = home()
        entries = [consumer(n), consumer(n, template='unknown', name='Zweite', channel=1)]

        plans, result = plan_connections(house.model(), entries)

        assert [p.ok for p in plans] == [True, False]
        assert result['ok'] is False

    def test_the_answer_is_ok_only_if_every_entry_is_ok(self):
        house, n = home()
        entries = [consumer(n), consumer(n, name='Zweite', channel=1)]

        plans, result = plan_connections(house.model(), entries)

        assert [p.ok for p in plans] == [True, True]
        assert plans[1].address == '1/0/20'
        assert result['ok'] is True

    def test_the_optional_parts_of_a_link_request_reach_the_planner(self):
        house, n = home()
        entry = connection(n.key, n.channels[0], name='Eigene Adresse', custom_address='7/1/20', dpt='1.001')

        plans, _ = plan_connections(house.model(), [entry])

        assert plans[0].ok and plans[0].address == '7/1/20'
        assert plans[0].changes[0].name == 'Eigene Adresse'
        assert plans[0].changes[0].dpt == {'main': 1, 'sub': 1}

    def test_the_type_of_a_custom_address_comes_from_the_request(self):
        house, n = home()
        house.objects[n.key]['dpts'] = []
        house.objects[n.channels[0]]['dpts'] = []
        entry = connection(n.key, n.channels[0], name='Eigene Adresse', custom_address='7/1/20', dpt='1.002')

        plans, _ = plan_connections(house.model(), [entry])

        assert plans[0].changes[0].dpt == {'main': 1, 'sub': 2}

    def test_a_link_request_without_the_optional_parts_asks_for_a_function(self):
        house, n = home()

        plans, _ = plan_connections(house.model(), [connection(n.key, n.channels[0])])

        assert plans[0].address is None and plans[0].changes == ()

    def test_the_token_covers_the_project_and_the_entries(self):
        house, n = home()
        model = house.model()
        entries = [consumer(n)]

        _, result = plan_connections(model, entries)
        _, again = plan_connections(model, entries)
        _, other = plan_connections(model, [consumer(n, name='Andere')])

        assert result['preview_token'] == digest({'project': model.project_data(), 'entries': entries})
        assert again['preview_token'] == result['preview_token']
        assert other['preview_token'] != result['preview_token']

    def test_the_token_is_taken_from_the_project_before_the_first_entry(self):
        house, n = home()
        model = house.model()

        _, result = plan_connections(model, [consumer(n), consumer(n, name='Zwei', channel=1)])

        assert result['preview_token'] == digest({'project': model.project_data(), 'entries': [
            consumer(n), consumer(n, name='Zwei', channel=1)]})

    def test_the_project_and_the_entries_stay_as_they_are(self):
        house, n = home()
        model = house.model()
        before = model.project_data()
        entries = [consumer(n), connection(n.key, n.channels[0])]
        kept = copy.deepcopy(entries)

        plan_connections(model, entries)

        assert model.project_data() == before
        assert entries == kept
