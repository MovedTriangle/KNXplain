"""Tests of `projects.focus`: the focus graph of one function unit with its direct neighbours."""
import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.projects.focus import (
    MAX_CANDIDATES, MAX_FILTER, MAX_NEIGHBOUR_TOTAL, MAX_NEIGHBOURS, _also, _anchor, _center, _checked_filter, _fold,
    _free, _hidden, _is_sender, _matches, _members, _node, _others_on, _roles, _Scope, _split, focus_graph)
from projects.linking_data import TEMPERATURE_DPT, House, fresh_caches, german, home, info, planned, says  # noqa: F401

ROLES = {'1/0/10': ('Switching', 'command'), '1/0/11': ('Switch status', 'status')}


def scene(extra_group=True):
    """The function `Licht` (switch) in the kitchen: the button and channel 1 on the command address, the status
    object of the actuator on the feedback address. The button, channel 3 and the living room button also sit on
    5/5/5."""
    house, n = home()
    if extra_group:
        house.group('5/5/5', 'Szene')
        for oid in (n.key, n.key_living, n.channels[2]):
            house.objects[oid]['group_address_links'] = ['5/5/5']
    model, plan = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                          bindings={'switch': [n.channels[0], n.key], 'switch_status': [n.status]})
    return model, plan.function['id'], n, house


class TestFold:
    @pytest.mark.parametrize('text,folded', [
        ('Küche', 'kuche'), ('Straße', 'strasse'), ('STRASSE', 'strasse'), ('Ärger', 'arger'), ('Ōl', 'ol'),
        ('', ''), ('Abc', 'abc'), ('ẞ', 'ss'), ('Größe', 'grosse'),
    ], ids=safe_id)
    def test_a_text_loses_case_and_accents(self, text, folded):
        assert _fold(text) == folded

    def test_a_capital_sharp_s_becomes_two_letters(self):
        assert _fold('GROẞ') == 'gross'


class TestCheckedFilter:
    def test_a_filter_is_folded(self):
        assert _checked_filter('Küche') == 'kuche'

    def test_blanks_are_collapsed_and_trimmed(self):
        assert _checked_filter('  eins \t zwei\n ') == 'eins zwei'

    @pytest.mark.parametrize('value', [None, 5, 1.5, ('a',), b'abc'], ids=safe_id)
    def test_a_value_that_is_no_text_is_an_empty_filter(self, value):
        assert _checked_filter(value) == ''

    def test_a_filter_of_the_maximum_length_is_allowed(self):
        assert _checked_filter('a' * MAX_FILTER) == 'a' * MAX_FILTER

    def test_a_longer_filter_is_refused(self):
        with refused():
            _checked_filter('a' * (MAX_FILTER + 1))

    def test_the_length_counts_after_the_blanks_are_collapsed(self):
        assert _checked_filter('a' * 40 + '     ' + 'b' * 39) == 'a' * 40 + ' ' + 'b' * 39

    def test_the_limits_are_the_documented_ones(self):
        assert (MAX_CANDIDATES, MAX_FILTER, MAX_NEIGHBOURS, MAX_NEIGHBOUR_TOTAL) == (50, 80, 5, 50)


class TestRoles:
    def test_every_role_gives_its_address_label_and_direction(self):
        unit = {'template_id': 'switch', 'roles': {'switch': {'address': '1/0/10'},
                                                   'switch_status': {'address': '1/0/11'}}}

        assert list(_roles(unit)) == ['1/0/10', '1/0/11']
        assert [direction for _, direction in _roles(unit).values()] == ['command', 'status']
        assert [label for label, _ in _roles(unit).values()] == [_label('switch', 'switch'),
                                                                _label('switch', 'switch_status')]

    def test_the_labels_are_those_of_the_template(self):
        unit = {'template_id': 'switch', 'roles': {'switch': {'address': '1/0/10'}}}

        assert _roles(unit) == {'1/0/10': (_label('switch', 'switch'), 'command')}

    def test_an_unknown_template_leaves_the_role_id_and_a_command_direction(self):
        unit = {'template_id': 'unknown', 'roles': {'switch_status': {'address': '1/0/11'}}}

        assert _roles(unit) == {'1/0/11': ('switch_status', 'command')}

    def test_an_unknown_role_of_a_known_template_leaves_the_role_id_and_a_command_direction(self):
        unit = {'template_id': 'switch', 'roles': {'mystery': {'address': '1/0/11'}}}

        assert _roles(unit) == {'1/0/11': ('mystery', 'command')}


def _label(template, role):
    from knxplain.projects.function_templates import templates
    return next(r.label for r in templates()[template].roles if r.id == role)


class TestMembers:
    def test_every_object_on_an_address_of_the_function_is_listed_with_its_addresses_in_role_order(self):
        model, fid, n, _ = scene()

        found = _members(model, ROLES)

        assert found == {n.channels[0]: ['1/0/10'], n.key: ['1/0/10'], n.status: ['1/0/11']}

    def test_an_object_on_two_addresses_lists_both_in_the_order_of_the_roles(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, dpts={'switch_status': '1.011'},
                              bindings={'switch': [n.channels[0]], 'switch_status': [n.status]})
        raw = model.project_data()
        raw['communication_objects'][n.channels[0]]['group_address_links'].append('1/0/11')
        raw['group_addresses']['1/0/11']['communication_object_ids'].append(n.channels[0])
        from knxplain.projects.model import ProjectModel
        model = ProjectModel(raw)

        assert _members(model, ROLES)[n.channels[0]] == ['1/0/10', '1/0/11']
        assert _members(model, dict(reversed(ROLES.items())))[n.channels[0]] == ['1/0/11', '1/0/10']

    def test_an_address_that_the_project_lacks_is_skipped(self):
        model, fid, n, _ = scene()

        assert _members(model, {'9/9/9': ('x', 'command')}) == {}


class TestIsSender:
    @staticmethod
    def model_with(*, sends, receives, actuator):
        house, n = home()
        device = n.actuator if actuator else n.button
        house.object(device, 'O-9', 9, 'Objekt', 'Test', write=receives, transmit=sends)
        model = house.model()
        return model, model.objects[f'{device}/O-9']

    @pytest.mark.parametrize('actuator', [True, False])
    def test_an_object_that_only_sends_is_a_sender(self, actuator):
        model, obj = self.model_with(sends=True, receives=False, actuator=actuator)

        assert _is_sender(model, obj, set()) is True
        assert _is_sender(model, obj, {'status'}) is True

    @pytest.mark.parametrize('actuator', [True, False])
    def test_an_object_that_only_receives_is_a_receiver_whatever_the_role(self, actuator):
        model, obj = self.model_with(sends=False, receives=True, actuator=actuator)

        assert _is_sender(model, obj, set()) is False
        assert _is_sender(model, obj, {'status'}) is False

    def test_an_object_of_an_actuator_that_does_both_receives_unless_the_role_is_a_status(self):
        model, obj = self.model_with(sends=True, receives=True, actuator=True)

        assert _is_sender(model, obj, {'command'}) is False
        assert _is_sender(model, obj, {'status'}) is True
        assert _is_sender(model, obj, {'command', 'status'}) is True

    def test_an_object_of_a_sensor_that_does_both_sends(self):
        model, obj = self.model_with(sends=True, receives=True, actuator=False)

        assert _is_sender(model, obj, {'command'}) is True
        assert _is_sender(model, obj, set()) is True

    def test_an_object_that_does_neither_follows_the_device_kind(self):
        sensor_model, sensor = self.model_with(sends=False, receives=False, actuator=False)
        actuator_model, actuator = self.model_with(sends=False, receives=False, actuator=True)

        assert _is_sender(sensor_model, sensor, {'command'}) is True
        assert _is_sender(actuator_model, actuator, {'command'}) is False
        assert _is_sender(actuator_model, actuator, {'status'}) is True


class TestSplit:
    def test_the_members_go_to_the_side_of_their_flags_and_are_sorted(self):
        model, fid, n, _ = scene()
        members = _members(model, ROLES)

        senders, receivers = _split(model, members, ROLES)

        assert [o.id for o in senders] == [n.status, n.key]
        assert [o.id for o in receivers] == [n.channels[0]]

    def test_an_object_that_does_both_on_a_status_address_stands_on_the_sender_side(self):
        house, n = home()
        house.object(n.actuator, 'O-9', 9, 'Beides', 'Test', write=True, transmit=True)
        model = house.model()
        oid = f'{n.actuator}/O-9'

        senders, receivers = _split(model, {oid: ['1/0/11']}, ROLES)
        other_senders, other_receivers = _split(model, {oid: ['1/0/10']}, ROLES)

        assert [o.id for o in senders] == [oid] and receivers == []
        assert other_senders == [] and [o.id for o in other_receivers] == [oid]


class TestOthersOn:
    @staticmethod
    def crowd(count):
        """A function member and `count` other objects, all on the address 5/5/5."""
        house, n = home()
        house.group('5/5/5', 'Szene')
        house.objects[n.key]['group_address_links'] = ['5/5/5']
        others = []
        for number in range(count):
            device = house.sensor(20 + number, f'Geraet {number:02d}')
            others.append(house.sends(device, 'O-1', 1, links=['5/5/5']))
        return house.model(), n, others

    @staticmethod
    def scope(model, members, budget):
        return _Scope(model, members, {}, {}, 2, [budget])

    def test_the_other_objects_on_the_address_are_listed_sorted_by_device(self):
        model, n, others = self.crowd(3)
        scope = self.scope(model, {n.key: []}, 50)

        names, left = _others_on(scope, model.objects[n.key], '5/5/5')

        assert [entry['name'] for entry in names] == ['Geraet 00', 'Geraet 01', 'Geraet 02']
        assert left == 0
        assert set(names[0]) == {'id', 'name', 'sub'}
        assert names[0]['id'] == others[0]
        assert names[0]['sub'] == model.objects[others[0]].label

    def test_at_most_five_are_listed_and_the_rest_is_counted(self):
        model, n, _ = self.crowd(8)
        scope = self.scope(model, {n.key: []}, 50)

        names, left = _others_on(scope, model.objects[n.key], '5/5/5')

        assert len(names) == MAX_NEIGHBOURS == 5
        assert left == 3

    def test_exactly_five_leave_nothing_over(self):
        model, n, _ = self.crowd(5)

        names, left = _others_on(self.scope(model, {n.key: []}, 50), model.objects[n.key], '5/5/5')

        assert (len(names), left) == (5, 0)

    def test_the_budget_is_used_up_by_what_is_listed(self):
        model, n, _ = self.crowd(3)
        scope = self.scope(model, {n.key: []}, 50)

        _others_on(scope, model.objects[n.key], '5/5/5')

        assert scope.budget == [47]

    def test_a_small_budget_cuts_the_list_and_the_rest_is_counted(self):
        model, n, _ = self.crowd(4)
        scope = self.scope(model, {n.key: []}, 2)

        names, left = _others_on(scope, model.objects[n.key], '5/5/5')

        assert (len(names), left) == (2, 2)
        assert scope.budget == [0]

    @pytest.mark.parametrize('budget', [0, -3])
    def test_an_empty_or_negative_budget_lists_nobody(self, budget):
        model, n, _ = self.crowd(2)
        scope = self.scope(model, {n.key: []}, budget)

        names, left = _others_on(scope, model.objects[n.key], '5/5/5')

        assert (names, left) == ([], 2)
        assert scope.budget == [budget]

    def test_the_object_itself_and_the_objects_of_the_graph_are_left_out(self):
        model, n, others = self.crowd(3)
        scope = self.scope(model, {n.key: [], others[0]: []}, 50)

        names, left = _others_on(scope, model.objects[n.key], '5/5/5')

        assert [entry['id'] for entry in names] == others[1:]
        assert left == 0

    def test_the_budget_is_not_touched_when_nobody_is_listed(self):
        model, n, _ = self.crowd(0)
        scope = self.scope(model, {n.key: []}, 7)

        assert _others_on(scope, model.objects[n.key], '5/5/5') == ([], 0)
        assert scope.budget == [7]


class TestAlso:
    def test_the_other_addresses_of_an_object_are_listed_with_their_name_and_owner(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        owners = {'5/5/5': {'id': 'f' * 32, 'name': 'Szene Licht'}}
        scope = _Scope(model, {n.key: ['1/0/10']}, ROLES, owners, 2, [50])

        found = _also(scope, model.objects[n.key])

        assert [entry['address'] for entry in found] == ['5/5/5']
        entry = found[0]
        assert entry['name'] == 'Szene'
        assert (entry['function_id'], entry['function_name']) == ('f' * 32, 'Szene Licht')
        assert [x['id'] for x in entry['neighbours']] == [n.channels[2], n.key_living]
        assert entry['others'] == 0

    def test_an_address_without_an_owner_has_empty_owner_fields(self):
        model, fid, n, _ = scene()
        scope = _Scope(model, {n.key: ['1/0/10']}, ROLES, {}, 2, [50])

        entry = _also(scope, model.objects[n.key])[0]

        assert (entry['function_id'], entry['function_name']) == ('', '')

    def test_the_addresses_of_the_function_are_not_listed(self):
        model, fid, n, _ = scene()
        scope = _Scope(model, {n.key: ['1/0/10']}, ROLES, {}, 2, [50])

        assert '1/0/10' not in [entry['address'] for entry in _also(scope, model.objects[n.key])]

    def test_an_object_without_other_addresses_has_none(self):
        model, fid, n, _ = scene()
        scope = _Scope(model, {n.status: ['1/0/11']}, ROLES, {}, 2, [50])

        assert _also(scope, model.objects[n.status]) == []

    def test_every_address_is_asked_for_its_neighbours_in_turn(self):
        house, n = home()
        for address in ('5/5/5', '6/6/6'):
            house.group(address, address)
            house.objects[n.key]['group_address_links'].append(address)
            other = house.sensor(30 + int(address[0]), f'Nachbar {address}')
            house.sends(other, 'O-1', 1, links=[address])
        model = house.model()
        scope = _Scope(model, {n.key: []}, ROLES, {}, 2, [50])

        found = _also(scope, model.objects[n.key])

        assert [(e['address'], [x['name'] for x in e['neighbours']]) for e in found] == [
            ('5/5/5', ['Nachbar 5/5/5']), ('6/6/6', ['Nachbar 6/6/6'])]
        assert scope.budget == [48]


class TestNode:
    def test_a_node_names_object_device_addresses_roles_and_kind(self):
        model, fid, n, _ = scene()
        members = _members(model, ROLES)
        scope = _Scope(model, members, ROLES, {}, 1, [50])

        node = _node(scope, model.objects[n.key])

        assert node == {'id': n.key, 'name': 'Taster Kueche', 'sub': model.objects[n.key].label,
                        'address': '1/0/10', 'role': 'Switching', 'kind': 'sensor', 'also': []}

    def test_a_node_of_an_actuator_is_an_actuator(self):
        model, fid, n, _ = scene()
        scope = _Scope(model, _members(model, ROLES), ROLES, {}, 1, [50])

        assert _node(scope, model.objects[n.channels[0]])['kind'] == 'actuator'

    def test_an_object_on_two_addresses_lists_both_with_each_role_once(self):
        model, fid, n, _ = scene()
        roles = {'1/0/10': ('Switching', 'command'), '1/0/11': ('Switching', 'command'),
                 '1/0/12': ('Feedback', 'status')}
        members = {n.key: ['1/0/10', '1/0/11', '1/0/12']}
        scope = _Scope(model, members, roles, {}, 1, [50])

        node = _node(scope, model.objects[n.key])

        assert node['address'] == '1/0/10, 1/0/11, 1/0/12'
        assert node['role'] == 'Switching, Feedback'

    def test_the_other_addresses_are_listed_only_at_depth_two(self):
        model, fid, n, _ = scene()
        members = _members(model, ROLES)

        flat = _node(_Scope(model, members, ROLES, {}, 1, [50]), model.objects[n.key])
        deep = _node(_Scope(model, members, ROLES, {}, 2, [50]), model.objects[n.key])

        assert flat['also'] == []
        assert [entry['address'] for entry in deep['also']] == ['5/5/5']


class TestCenter:
    def test_the_center_names_the_function_the_room_the_trade_and_the_roles(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        unit = raw['function_units'][fid]

        center = _center(raw, unit, ROLES)

        assert center['id'] == fid and center['name'] == 'Licht' and center['kind'] == 'function'
        assert center['room'] == 'Haus › EG › Kueche'
        assert center['sub'] == 'Switch light · Haus › EG › Kueche'
        assert center['trade'] == 'Lighting'
        assert center['addresses'] == [{'address': '1/0/10', 'label': 'Switching', 'direction': 'command'},
                                       {'address': '1/0/11', 'label': 'Switch status', 'direction': 'status'}]

    def test_a_function_without_a_room_is_cross_area(self, german):
        house, n = home()
        model, plan = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})
        raw = model.project_data()

        center = _center(raw, raw['function_units'][plan.function['id']], {})

        assert center['room'] == ''
        assert says(center['sub'].split(' · ')[1], 'Cross-area')

    def test_a_trade_that_the_project_names_is_taken_from_its_function_groups(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        raw['function_groups'] = {'a' * 32: {'id': 'a' * 32, 'name': 'Meine Beleuchtung', 'main_group': 1,
                                             'entries': []}}

        assert _center(raw, raw['function_units'][fid], ROLES)['trade'] == 'Meine Beleuchtung'

    def test_a_trade_without_a_group_takes_the_name_of_the_built_in_trade(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        raw['function_groups'] = {'b' * 32: {'id': 'b' * 32, 'name': 'Wetter', 'main_group': 6, 'entries': []}}

        assert _center(raw, raw['function_units'][fid], ROLES)['trade'] == 'Lighting'

    def test_a_trade_that_nobody_names_is_empty(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        raw['function_groups'] = {'b' * 32: {'id': 'b' * 32, 'name': 'Wetter', 'main_group': 6, 'entries': []}}
        unit = {**raw['function_units'][fid], 'trade': 25}

        assert _center(raw, unit, ROLES)['trade'] == ''

    def test_an_unknown_template_leaves_its_id_in_the_subtitle(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        unit = {**raw['function_units'][fid], 'template_id': 'unknown'}

        assert _center(raw, unit, ROLES)['sub'].startswith('unknown · ')

    def test_a_room_that_is_gone_is_cross_area_too(self, german):
        model, fid, n, _ = scene()
        raw = model.project_data()
        unit = {**raw['function_units'][fid], 'room_id': 'missing'}

        assert _center(raw, unit, ROLES)['room'] == ''

    def test_a_unit_without_a_trade_has_an_empty_trade(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        unit = {k: v for k, v in raw['function_units'][fid].items() if k != 'trade'}

        assert _center(raw, unit, ROLES)['trade'] == ''

    def test_a_function_without_a_room_is_not_placed_in_a_space_with_an_odd_identifier(self, german):
        house, n = home()
        model, made = planned(house.model(), 'central', 'Alles aus', scope='central',
                              bindings={'command': [n.channels[0]]})
        raw = model.project_data()
        raw['locations']['Haus']['identifier'] = 'XXXX'

        center = _center(raw, raw['function_units'][made.function['id']], {})

        assert center['room'] == '' and says(center['sub'].split(' · ')[1], 'Cross-area')


class TestHidden:
    def test_the_links_of_the_project_that_the_nodes_do_not_show_are_counted(self):
        model, fid, n, _ = scene()
        members = _members(model, ROLES)
        scope = _Scope(model, members, ROLES, {}, 1, [50])
        nodes = [_node(scope, model.objects[oid]) for oid in members]

        assert _hidden(model, nodes, members) == 3

    def test_the_shown_links_of_depth_two_are_not_hidden(self):
        model, fid, n, _ = scene()
        members = _members(model, ROLES)
        scope = _Scope(model, members, ROLES, {}, 2, [50])
        nodes = [_node(scope, model.objects[oid]) for oid in members]

        assert _hidden(model, nodes, members) == 0

    def test_a_link_that_is_shown_twice_counts_once(self):
        model, fid, n, _ = scene()
        members = {n.key: ['1/0/10']}
        node = {'id': n.key, 'also': [{'address': '1/0/10', 'neighbours': [{'id': n.key}]}]}

        assert _hidden(model, [node], members) == 6 - 1

    def test_the_count_is_never_negative(self):
        model, fid, n, _ = scene()
        members = {n.key: ['1/0/10', 'x', 'y', 'z', 'a', 'b', 'c', 'd']}

        assert _hidden(model, [{'id': n.key, 'also': []}], members) == 0

    def test_a_neighbour_on_the_other_address_is_shown(self):
        model, fid, n, _ = scene()
        members = {n.key: ['1/0/10']}
        node = {'id': n.key, 'also': [{'address': '5/5/5', 'neighbours': [{'id': n.key_living}]}]}

        # 6 links in all: shown are (key, 1/0/10), (key, 5/5/5) and (living, 5/5/5)
        assert _hidden(model, [node], members) == 3


class TestAnchor:
    def test_the_first_neighbour_whose_first_address_is_one_of_the_function_is_the_anchor(self):
        model, fid, n, _ = scene(extra_group=False)
        objects = [model.objects[n.channels[0]], model.objects[n.status]]

        assert _anchor(objects, ROLES).id == n.channels[0]

    def test_a_neighbour_with_a_command_address_comes_before_one_with_a_status_address(self):
        model, fid, n, _ = scene(extra_group=False)
        objects = [model.objects[n.status], model.objects[n.channels[0]]]

        assert _anchor(objects, ROLES).id == n.channels[0]

    def test_a_status_address_is_the_fallback(self):
        model, fid, n, _ = scene(extra_group=False)

        assert _anchor([model.objects[n.status]], ROLES).id == n.status

    def test_a_neighbour_whose_first_address_is_not_of_the_function_does_not_count(self):
        model, fid, n, _ = scene()

        assert _anchor([model.objects[n.key]], ROLES) is None

    def test_an_object_without_an_address_does_not_count(self):
        model, fid, n, _ = scene()

        assert _anchor([model.objects[n.channels[1]]], ROLES) is None

    def test_without_neighbours_there_is_no_anchor(self):
        assert _anchor([], ROLES) is None

    def test_of_several_status_neighbours_the_first_is_the_fallback(self):
        house, n = home()
        house.sends(n.actuator, 'O-6', 6, links=['1/0/11'])
        model, fid, _, _ = scene(extra_group=False)
        objects = [model.objects[n.status]]
        other = info('x/O-1', addresses=('1/0/11',))

        assert _anchor([other, *objects], ROLES) is other


class TestMatches:
    @pytest.mark.parametrize('needle,fits', [
        ('', True), ('taster', True), ('kuche', True), ('taste', True), ('objekt 1', True), ('schalten', True),
        ('eg › kuche', True), ('wohnen', False), ('TASTER', False), ('xyz', False),
    ], ids=safe_id)
    def test_the_needle_is_looked_for_in_device_object_text_and_room(self, needle, fits):
        obj = info(name='Taster Küche', text='Taste', function='Schalten', number=1, location=('EG', 'Küche'))

        assert _matches(obj, needle) is fits

    def test_the_room_path_is_joined_with_the_arrow(self):
        obj = info(name='A', location=('EG', 'Bad'))

        assert _matches(obj, 'eg › bad') and not _matches(obj, 'eg bad')


class TestFree:
    def test_free_objects_of_sensors_and_of_actuators_are_listed_apart(self):
        house, n = home()
        model = house.model()

        assert [o.id for o in _free(model, False, '')] == [n.key, n.key_living]
        assert [o.id for o in _free(model, True, '')] == [*n.channels, n.status]

    def test_an_object_with_an_address_is_not_free(self):
        model, fid, n, _ = scene()

        assert n.channels[0] not in [o.id for o in _free(model, True, '')]
        assert n.key not in [o.id for o in _free(model, False, '')]

    def test_the_needle_filters(self):
        house, n = home()

        assert [o.id for o in _free(house.model(), False, 'wohnen')] == [n.key_living]
        assert [o.id for o in _free(house.model(), True, 'kanal 3')] == [n.channels[2]]

    def test_the_result_is_sorted_like_the_axes(self):
        house, n = home()
        loose = house.sensor(9, 'Aaa', n.living)
        house.sends(loose, 'O-1', 1)

        assert [o.id for o in _free(house.model(), False, '')] == [n.key, f'{loose}/O-1', n.key_living]


class TestFocusGraph:
    def test_a_depth_other_than_one_or_two_is_refused(self):
        model, fid, n, _ = scene()

        for depth in (0, 3, -1, True, 1.0, '1', None):
            with refused():
                focus_graph(model, fid, depth)

    @pytest.mark.parametrize('depth', [1, 2])
    def test_depth_one_and_two_are_allowed(self, depth):
        model, fid, n, _ = scene()

        assert focus_graph(model, fid, depth)['depth'] == depth

    def test_a_filter_that_is_too_long_is_refused(self):
        model, fid, n, _ = scene()

        with refused() as caught:
            focus_graph(model, fid, 1, 'a' * (MAX_FILTER + 1))

        assert caught.value.args[0].values == {'count': 80}

    def test_a_function_that_does_not_exist_is_refused(self):
        model, fid, n, _ = scene()

        with refused(LookupError):
            focus_graph(model, 'missing', 1)

    def test_a_project_without_function_units_has_no_function_either(self):
        house, n = home()

        with refused(LookupError):
            focus_graph(house.model(), 'missing', 1)

    def test_a_free_sender_whose_data_type_does_not_fit_is_left_out(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})

        answer = focus_graph(model, plan.function['id'], 1)

        assert [c['id'] for c in answer['candidates']['senders']] == [n.key, n.key_living]
        assert answer['candidates_total']['senders'] == 2

    def test_the_depth_is_checked_before_the_filter_and_the_filter_before_the_function(self):
        model, fid, n, _ = scene()

        with refused(ValueError) as caught:
            focus_graph(model, 'missing', 3, 'a' * 100)
        assert caught.value.args[0].source == 'The depth must be 1 or 2.'
        with refused(ValueError) as caught:
            focus_graph(model, 'missing', 1, 'a' * 100)
        assert caught.value.args[0].source == 'The filter may be at most {count} characters long.'

    def test_the_answer_has_the_documented_parts(self):
        model, fid, n, _ = scene()

        answer = focus_graph(model, fid, 1)

        assert set(answer) == {'center', 'senders', 'receivers', 'hidden', 'depth', 'candidates', 'candidates_total'}
        assert set(answer['candidates']) == {'senders', 'receivers', 'partner_of_senders', 'partner_of_receivers'}
        assert set(answer['candidates_total']) == {'senders', 'receivers'}

    def test_senders_stand_left_and_receivers_right_each_sorted(self):
        model, fid, n, _ = scene()

        answer = focus_graph(model, fid, 1)

        assert [node['id'] for node in answer['senders']] == [n.status, n.key]
        assert [node['id'] for node in answer['receivers']] == [n.channels[0]]
        assert answer['center']['id'] == fid

    def test_at_depth_one_no_node_has_other_addresses_and_the_rest_is_hidden(self):
        model, fid, n, _ = scene()

        answer = focus_graph(model, fid, 1)

        assert all(node['also'] == [] for node in answer['senders'] + answer['receivers'])
        assert answer['hidden'] == 3

    def test_at_depth_two_the_other_addresses_are_shown_and_not_hidden(self):
        model, fid, n, _ = scene()

        answer = focus_graph(model, fid, 2)

        button = next(node for node in answer['senders'] if node['id'] == n.key)
        assert [entry['address'] for entry in button['also']] == ['5/5/5']
        assert [x['id'] for x in button['also'][0]['neighbours']] == [n.channels[2], n.key_living]
        assert answer['hidden'] == 0

    def test_the_owner_of_another_address_is_named(self):
        house, n = home()
        model, first = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.key]})
        model, second = planned(model, name='Zweite', room=n.kitchen,
                                bindings={'switch': [n.channels[1], n.key_living]})
        raw = model.project_data()
        raw['communication_objects'][n.key]['group_address_links'].append('1/0/20')
        raw['group_addresses']['1/0/20']['communication_object_ids'].append(n.key)
        from knxplain.projects.model import ProjectModel
        model = ProjectModel(raw)

        answer = focus_graph(model, first.function['id'], 2)

        button = next(node for node in answer['senders'] if node['id'] == n.key)
        assert (button['also'][0]['function_id'], button['also'][0]['function_name']) == (
            second.function['id'], 'Zweite')

    def test_the_candidates_are_the_free_objects_that_can_be_linked_with_the_partner(self):
        model, fid, n, _ = scene()

        answer = focus_graph(model, fid, 1)

        assert [c['id'] for c in answer['candidates']['receivers']] == [n.channels[1], n.channels[3]]
        assert answer['candidates']['senders'] == []
        assert answer['candidates_total'] == {'senders': 0, 'receivers': 2}
        assert answer['candidates']['partner_of_senders'] == n.channels[0]
        assert answer['candidates']['partner_of_receivers'] == n.status
        assert set(answer['candidates']['receivers'][0]) == {'id', 'name', 'sub', 'room', 'tag'}

    def test_a_free_sensor_object_is_a_candidate_sender(self):
        model, fid, n, house = scene(extra_group=False)
        model = house.model()
        model, plan = planned(model, room=n.kitchen, bindings={'switch': [n.channels[0]]})

        answer = focus_graph(model, plan.function['id'], 1)

        assert [c['id'] for c in answer['candidates']['senders']] == [n.key, n.key_living]
        assert answer['candidates']['partner_of_senders'] == n.channels[0]
        assert answer['candidates']['partner_of_receivers'] is None
        assert answer['candidates']['receivers'] == []

    def test_the_filter_cuts_the_candidates_and_their_totals(self):
        model, fid, n, _ = scene()

        answer = focus_graph(model, fid, 1, 'kanal 2')

        assert [c['id'] for c in answer['candidates']['receivers']] == [n.channels[1]]
        assert answer['candidates_total']['receivers'] == 1

    def test_the_filter_ignores_case_accents_and_extra_blanks(self):
        house, n = home()
        house.devices[n.actuator]['name'] = 'Aktor Küche'
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.key]})

        answer = focus_graph(model, plan.function['id'], 1, '  AKTOR   kuche ')

        assert [c['id'] for c in answer['candidates']['receivers']] == n.channels[1:4]

    def test_a_candidate_whose_data_type_does_not_fit_is_left_out(self):
        house, n = home()
        house.objects[n.channels[1]]['dpts'] = [TEMPERATURE_DPT]
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.key]})

        answer = focus_graph(model, plan.function['id'], 1)

        assert n.channels[1] not in [c['id'] for c in answer['candidates']['receivers']]
        assert n.channels[2] in [c['id'] for c in answer['candidates']['receivers']]

    def test_without_an_anchor_there_are_no_candidates_on_that_side(self):
        model, fid, n, _ = scene()
        raw = model.project_data()
        for oid in (n.channels[0], n.key, n.status):
            raw['communication_objects'][oid]['group_address_links'].insert(0, '5/5/5')
        raw['group_addresses']['5/5/5']['communication_object_ids'] += [n.channels[0], n.status]
        from knxplain.projects.model import ProjectModel
        answer = focus_graph(ProjectModel(raw), fid, 1)

        assert answer['candidates']['partner_of_senders'] is None
        assert answer['candidates']['partner_of_receivers'] is None
        assert answer['candidates']['senders'] == [] and answer['candidates']['receivers'] == []

    def test_at_most_fifty_candidates_are_listed_but_all_are_counted(self):
        house, n = home()
        for number in range(60):
            house.receives(n.actuator, f'X-{number}', 100 + number, text=f'Zusatz {number:02d}')
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.key]})

        answer = focus_graph(model, plan.function['id'], 1)

        assert len(answer['candidates']['receivers']) == 50
        assert answer['candidates_total']['receivers'] == 63

    def test_a_function_without_neighbours_gives_empty_sides(self):
        house, n = home()
        model, plan = planned(house.model(), room=n.kitchen, unbound=True)

        answer = focus_graph(model, plan.function['id'], 2)

        assert answer['senders'] == [] and answer['receivers'] == []
        assert answer['hidden'] == 0
        assert answer['candidates']['partner_of_senders'] is None

    def test_the_budget_for_names_is_shared_by_the_whole_answer(self):
        house, n = home()
        for index in range(12):
            address = f'6/0/{index + 1}'
            house.group(address, f'Gruppe {index}')
            house.objects[n.key]['group_address_links'].append(address)
            for other in range(6):
                device = house.sensor(100 + index * 10 + other, f'Nachbar {index:02d}-{other}')
                house.sends(device, 'O-1', 1, links=[address])
        model, plan = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0], n.key]})

        answer = focus_graph(model, plan.function['id'], 2)

        button = next(node for node in answer['senders'] if node['id'] == n.key)
        listed = [len(entry['neighbours']) for entry in button['also']]
        assert sum(listed) == MAX_NEIGHBOUR_TOTAL == 50
        assert listed[:10] == [5] * 10 and listed[10:] == [0, 0]
        assert [entry['others'] for entry in button['also']] == [1] * 10 + [6, 6]
