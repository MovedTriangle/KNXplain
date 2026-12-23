"""Tests of `projects.linking`: the plan that connects a sender object with a receiver object."""
import pytest

from devices.profile_data import SWITCH_DPT
from downloads.ids import safe_id
from knxplain.projects.changes import CreateGroupAddress, LinkObject, change_to_dict
from knxplain.projects.custom_addresses import digest
from knxplain.projects.linking import LinkPlan, _check_objects, _common_dpt, _parse_dpt, plan_link, plan_to_dict
from projects.linking_data import (  # noqa: F401
    LEVEL_DPT, fresh_caches, TEMPERATURE_DPT, House, german, home, info, planned, refusal_of, says)

SOURCE = 's/O-1'


def link(model, sender, receiver, *args, **kwargs):
    return plan_link(model, sender, receiver, *args, **kwargs)


def source_of(plan):
    """The English source of the only error of a plan whose errors still are translated texts."""
    assert len(plan.errors) == 1
    return plan.errors[0].source


class TestLinkPlan:
    def test_a_plan_is_ok_with_changes_and_without_errors(self):
        assert LinkPlan('a', 'b', changes=(LinkObject('a', '1/1/1'),)).ok

    def test_a_plan_without_changes_is_not_ok(self):
        assert not LinkPlan('a', 'b').ok

    def test_a_plan_with_an_error_is_not_ok_even_with_changes(self):
        assert not LinkPlan('a', 'b', errors=('x',), changes=(LinkObject('a', '1/1/1'),)).ok

    def test_a_plan_is_a_frozen_value(self):
        with pytest.raises(AttributeError):
            LinkPlan('a', 'b').sender = 'c'

    def test_the_dictionary_of_a_plan_holds_every_field(self):
        change = LinkObject('o', '1/1/1')
        plan = LinkPlan('a', 'b', '1/1/1', ('e',), ('w',), (change,), ('d',), 'token', ({'id': 'r'},))

        assert plan_to_dict(plan) == {
            'ok': False, 'sender': 'a', 'receiver': 'b', 'address': '1/1/1', 'errors': ['e'], 'warnings': ['w'],
            'descriptions': ['d'], 'changes': [change_to_dict(change)], 'preview_token': 'token',
            'reservation_warnings': [{'id': 'r'}]}

    def test_the_dictionary_of_an_empty_plan_has_empty_lists_and_no_address(self):
        assert plan_to_dict(LinkPlan('a', 'b')) == {
            'ok': False, 'sender': 'a', 'receiver': 'b', 'address': None, 'errors': [], 'warnings': [],
            'descriptions': [], 'changes': [], 'preview_token': '', 'reservation_warnings': []}


class TestParseDpt:
    @pytest.mark.parametrize('label,parsed', [('1.001', (1, 1)), ('9', (9, None)), ('14.056', (14, 56)),
                                              ('1.000', (1, 0)), ('10.5', (10, 5))])
    def test_main_and_sub_type_are_numbers(self, label, parsed):
        assert _parse_dpt(label) == parsed


class TestCheckObjects:
    def test_two_fitting_objects_have_no_error(self):
        assert _check_objects(info('a/O-1', sends=True), info('b/O-1', receives=True)) == []

    @pytest.mark.parametrize('sender,receiver', [(None, info()), (info(), None), (None, None)], ids=safe_id)
    def test_an_unknown_object_is_refused_alone(self, sender, receiver):
        errors = _check_objects(sender, receiver)

        assert [e.source for e in errors] == ['Unknown object chosen.']

    def test_the_same_object_cannot_connect_to_itself(self):
        both = info('a/O-1', sends=True, receives=True)

        errors = _check_objects(both, both)

        assert [e.source for e in errors] == ['Sender and receiver are the same object.']

    def test_a_sender_without_the_send_flag_is_refused(self, german):
        errors = _check_objects(info('a/O-1', name='Taster'), info('b/O-1', receives=True))

        assert len(errors) == 1 and errors[0].source == '{device}: {object} cannot send (flag “Send” missing).'
        assert 'Taster' in errors[0] and info().label in errors[0]

    def test_a_receiver_without_the_write_flag_is_refused(self, german):
        errors = _check_objects(info('a/O-1', sends=True), info('b/O-1', name='Aktor'))

        assert len(errors) == 1 and errors[0].source == '{device}: {object} cannot receive (flag “Write” missing).'
        assert 'Aktor' in errors[0] and info().label in errors[0]

    def test_every_problem_is_listed(self):
        same = info('a/O-1')

        assert [e.source for e in _check_objects(same, same)] == [
            'Sender and receiver are the same object.', '{device}: {object} cannot send (flag “Send” missing).',
            '{device}: {object} cannot receive (flag “Write” missing).']


class TestCommonDpt:
    def test_without_any_declared_type_there_is_none_and_a_warning(self):
        dpt, warnings, errors = _common_dpt(info(), info())

        assert dpt is None and errors == []
        assert [w.source for w in warnings] == ['The data type is not clearly known.']

    @pytest.mark.parametrize('sender,receiver', [(('1.001',), ()), ((), ('1.001',))], ids=safe_id)
    def test_one_declared_type_is_taken_with_a_warning(self, sender, receiver):
        dpt, warnings, errors = _common_dpt(info(dpts=sender), info(dpts=receiver))

        assert (dpt, errors) == ('1.001', [])
        assert [w.source for w in warnings] == ['The data type is not clearly known.']

    def test_the_first_declared_type_of_the_sender_counts_when_the_receiver_declares_none(self):
        assert _common_dpt(info(dpts=('1.002', '1.001')), info())[0] == '1.002'

    def test_the_first_declared_type_of_the_receiver_counts_when_the_sender_declares_none(self):
        assert _common_dpt(info(), info(dpts=('1.003', '1.001')))[0] == '1.003'

    def test_the_first_type_of_the_sender_that_the_receiver_knows_is_exact(self):
        sender = info(dpts=('9.001', '1.002', '1.001'))
        receiver = info(dpts=('1.001', '1.002'))

        assert _common_dpt(sender, receiver) == ('1.002', [], [])

    def test_the_same_main_type_with_another_subtype_gives_the_type_of_the_sender_and_a_warning(self):
        dpt, warnings, errors = _common_dpt(info(dpts=('9.001', '1.002')), info(dpts=('1.001', '3.007')))

        assert (dpt, errors) == ('1.002', [])
        assert [w.source for w in warnings] == ['Data types differ: {sender} and {receiver}.']
        assert warnings[0].values == {'sender': '9.001', 'receiver': '1.001'}

    def test_a_main_type_is_not_a_prefix_match(self):
        dpt, warnings, errors = _common_dpt(info(dpts=('1.001',)), info(dpts=('10.001',)))

        assert dpt is None and warnings == []
        assert [e.source for e in errors] == ['Data types do not fit together: {sender} and {receiver}.']
        assert errors[0].values == {'sender': '1.001', 'receiver': '10.001'}

    def test_a_main_type_without_subtype_has_that_main_type(self):
        assert _common_dpt(info(dpts=('1.001',)), info(dpts=('1',)))[0] == '1.001'


class TestPlanLinkRefusals:
    def test_an_unknown_sender_is_refused_with_the_ids_kept(self, german):
        house, n = home()

        plan = link(house.model(), 'missing', n.channels[0])

        assert (plan.sender, plan.receiver, plan.changes) == ('missing', n.channels[0], ())
        assert source_of(plan) == 'Unknown object chosen.'

    def test_an_unknown_receiver_is_refused(self, german):
        house, n = home()

        assert source_of(link(house.model(), n.key, 'missing')) == 'Unknown object chosen.'

    def test_a_sensor_cannot_be_a_receiver(self):
        house, n = home()

        plan = link(house.model(), n.key, n.key_living)

        assert not plan.ok
        assert [e.source for e in plan.errors] == ['{device}: {object} cannot receive (flag “Write” missing).']

    def test_the_refusal_of_the_objects_comes_before_a_custom_address(self):
        house, n = home()

        plan = link(house.model(), n.key, n.key, custom_address='1/1/1', name='x')

        assert plan.errors and all(hasattr(e, 'source') for e in plan.errors)
        assert plan.changes == ()

    def test_a_pair_that_already_shares_an_address_is_refused_with_that_address(self):
        house, n = home()
        house.group('1/1/1', 'Kueche Licht')
        house.object(n.button, 'O-2', 2, 'Taste', 'Schalten', transmit=True, links=['1/1/1'])
        house.object(n.actuator, 'O-6', 6, 'Kanal 6', 'Schalten', write=True, links=['2/2/2', '1/1/1'])

        plan = link(house.model(), f'{n.button}/O-2', f'{n.actuator}/O-6')

        assert (plan.sender, plan.receiver) == (f'{n.button}/O-2', f'{n.actuator}/O-6')
        assert (plan.address, plan.changes) == ('1/1/1', ())
        assert source_of(plan) == 'Already connected via {address} “{name}”.'
        assert plan.errors[0].values == {'address': '1/1/1', 'name': 'Kueche Licht'}

    def test_two_new_objects_are_pointed_to_the_functions(self):
        house, n = home()

        plan = link(house.model(), n.key, n.channels[0])

        assert (plan.sender, plan.receiver) == (n.key, n.channels[0])
        assert (plan.address, plan.changes) == (None, ())
        assert source_of(plan).startswith('New group addresses are created through a function')

    def test_two_new_objects_with_types_that_do_not_fit_are_refused_for_the_types(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt=TEMPERATURE_DPT)

        plan = link(house.model(), f'{n.button}/O-9', n.channels[0])

        assert (plan.sender, plan.receiver) == (f'{n.button}/O-9', n.channels[0])
        assert source_of(plan) == 'Data types do not fit together: {sender} and {receiver}.'

    def test_two_new_objects_with_types_that_differ_only_in_the_subtype_are_not_refused_for_the_types(self):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt={'main': 1, 'sub': 2})

        plan = link(house.model(), f'{n.button}/O-9', n.channels[0])

        assert source_of(plan).startswith('New group addresses are created through a function')


class TestReusedAddress:
    @staticmethod
    def house_with_address(*, sender_links=(), receiver_links=(), dpt=SWITCH_DPT, sender_dpt=SWITCH_DPT,
                           receiver_dpt=SWITCH_DPT):
        house, n = home()
        house.group('1/1/1', 'Licht Kueche', dpt)
        house.sends(n.button, 'O-9', 9, dpt=sender_dpt, links=sender_links)
        house.receives(n.actuator, 'O-9', 9, dpt=receiver_dpt, links=receiver_links)
        return house, f'{n.button}/O-9', f'{n.actuator}/O-9', n

    def test_a_receiver_joins_the_address_of_the_sender(self):
        house, sender, receiver, _ = self.house_with_address(sender_links=['1/1/1'])

        plan = link(house.model(), sender, receiver)

        assert plan.ok and plan.address == '1/1/1'
        assert (plan.sender, plan.receiver) == (sender, receiver)
        assert plan.changes == (LinkObject(receiver, '1/1/1'),)
        assert [w.source for w in plan.warnings] == [
            '{address} is already used by {devices}, they react too afterwards.']
        assert plan.errors == ()
        assert len(plan.descriptions) == 1 and plan.preview_token == ''

    def test_a_sender_joins_the_address_of_the_receiver(self):
        house, sender, receiver, _ = self.house_with_address(receiver_links=['1/1/1'])

        plan = link(house.model(), sender, receiver)

        assert plan.ok and plan.address == '1/1/1'
        assert plan.changes == (LinkObject(sender, '1/1/1'),)

    def test_the_first_address_of_the_sender_is_the_one_that_is_used(self):
        house, sender, receiver, _ = self.house_with_address(sender_links=['1/1/1', '2/2/2'],
                                                             receiver_links=['3/3/3'])

        plan = link(house.model(), sender, receiver)

        assert plan.changes == (LinkObject(receiver, '1/1/1'),)

    def test_the_first_address_of_the_receiver_is_used_if_the_sender_has_none(self):
        house, sender, receiver, _ = self.house_with_address(receiver_links=['3/3/3', '1/1/1'])

        plan = link(house.model(), sender, receiver)

        assert plan.address == '3/3/3'

    def test_the_description_names_device_object_address_and_name(self, german):
        house, sender, receiver, n = self.house_with_address(sender_links=['1/1/1'])
        model = house.model()

        plan = link(model, sender, receiver)

        text = plan.descriptions[0]
        assert says(text, 'Link {device} – {object} with {address} “{name}”')
        assert 'Aktor' in text and model.objects[receiver].label in text
        assert '1/1/1' in text and 'Licht Kueche' in text

    def test_an_address_of_another_main_type_is_refused(self):
        house, sender, receiver, _ = self.house_with_address(sender_links=['1/1/1'], dpt=TEMPERATURE_DPT)

        plan = link(house.model(), sender, receiver)

        assert (plan.sender, plan.receiver) == (sender, receiver)
        assert (plan.address, plan.changes) == ('1/1/1', ())
        assert source_of(plan) == '{address} has data type {declared}, the object {own}.'
        assert plan.errors[0].values == {'address': '1/1/1', 'declared': '9.001', 'own': '1.001'}

    def test_an_address_of_the_same_main_type_with_another_subtype_warns(self):
        house, sender, receiver, _ = self.house_with_address(sender_links=['1/1/1'], dpt={'main': 1, 'sub': 2})

        plan = link(house.model(), sender, receiver)

        assert plan.ok
        differs = [w for w in plan.warnings if w.source == 'Data type of {address} ({declared}) differs from {own}.']
        assert [w.values for w in differs] == [{'address': '1/1/1', 'declared': '1.002', 'own': '1.001'}]

    def test_the_declared_type_of_the_address_may_be_one_of_several_types_of_the_object(self):
        house, sender, receiver, n = self.house_with_address(sender_links=['1/1/1'])
        house.objects[receiver]['dpts'] = [{'main': 9, 'sub': 1}, SWITCH_DPT]

        plan = link(house.model(), sender, receiver)

        assert plan.ok
        assert not [w for w in plan.warnings if w.source.startswith('Data type of')]

    def test_an_object_without_a_declared_type_fits_any_address(self):
        house, sender, receiver, _ = self.house_with_address(sender_links=['1/1/1'], dpt=TEMPERATURE_DPT,
                                                             receiver_dpt=None)

        assert link(house.model(), sender, receiver).ok

    def test_an_address_without_a_declared_type_fits_any_object(self):
        house, sender, receiver, _ = self.house_with_address(sender_links=['1/1/1'], dpt=None)

        assert link(house.model(), sender, receiver).ok

    def test_the_other_devices_on_the_address_are_named_once_and_sorted(self):
        house, sender, receiver, n = self.house_with_address(sender_links=['1/1/1'])
        for number, name in ((20, 'Zeta'), (21, 'Alpha'), (22, 'Alpha')):
            other = house.actuator(number, name)
            house.receives(other, 'O-1', 1, links=['1/1/1'])

        plan = link(house.model(), sender, receiver)

        warning = next(w for w in plan.warnings if w.source.startswith('{address} is already used by'))
        assert warning.values == {'address': '1/1/1', 'devices': 'Alpha, Taster Kueche, Zeta'}

    def test_an_address_that_the_joining_object_does_not_hold_yet_is_named_with_its_other_addresses(self):
        house, sender, receiver, n = self.house_with_address(sender_links=['1/1/1'], receiver_links=['4/4/4', '5/5/5'])
        # the sender has an address, so the receiver joins it and listens on its own addresses afterwards, too

        plan = link(house.model(), sender, receiver)

        warning = next(w for w in plan.warnings if w.source.startswith('{device} afterwards also'))
        assert warning.values == {'device': 'Aktor', 'addresses': '4/4/4, 5/5/5'}

    def test_a_join_that_breaks_the_project_is_refused_with_the_reason(self, german):
        house, n = home()
        house.sends(n.button, 'O-9', 9, dpt={'main': 1, 'sub': 2})
        model, _ = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[0]]})

        refused_join = link(model, f'{n.button}/O-9', n.channels[0])

        assert not refused_join.ok and refused_join.changes == ()
        assert (refused_join.sender, refused_join.receiver) == (f'{n.button}/O-9', n.channels[0])
        assert refused_join.address == '1/0/10'
        assert says(refused_join.errors[0], 'The object data type does not fit the function role.')


class TestCustomAddress:
    @staticmethod
    def request(model, ids, address='7/1/20', name='Licht Kueche', **kwargs):
        return link(model, ids[0], ids[1], name, custom_address=address, **kwargs)

    @pytest.fixture
    def pair(self):
        house, n = home()
        return house, n, (n.key, n.channels[0])

    def test_a_new_address_with_its_own_name_links_both_objects(self, pair):
        house, n, ids = pair

        plan = self.request(house.model(), ids)

        assert plan.ok and plan.address == '7/1/20'
        assert (plan.sender, plan.receiver) == ids
        assert plan.changes == (CreateGroupAddress('7/1/20', 'Licht Kueche', {'main': 1, 'sub': 1}, None),
                                LinkObject(ids[0], '7/1/20'), LinkObject(ids[1], '7/1/20'))
        assert plan.warnings == () and plan.errors == () and plan.reservation_warnings == ()

    def test_the_description_names_the_address_and_both_objects(self, pair, german):
        house, n, ids = pair

        plan = self.request(house.model(), ids)

        assert len(plan.descriptions) == 2
        assert says(plan.descriptions[0], 'New group address {address} “{name}” ({dpt})')
        assert '7/1/20' in plan.descriptions[0] and 'Licht Kueche' in plan.descriptions[0]
        assert '1.001' in plan.descriptions[0]
        assert plan.descriptions[1].startswith('Taster Kueche')
        assert ' → ' in plan.descriptions[1] and 'Aktor' in plan.descriptions[1]

    def test_the_preview_token_depends_on_project_address_name_type_and_objects(self, pair):
        house, n, ids = pair
        model = house.model()
        token = self.request(model, ids).preview_token

        assert token == self.request(model, ids).preview_token
        assert len(token) == 64
        assert token == digest({'raw': model.project_data(), 'address': '7/1/20', 'name': 'Licht Kueche',
                                'dpt': '1.001', 'sender': ids[0], 'receiver': ids[1]})
        assert token != self.request(model, ids, address='7/1/21').preview_token
        assert token != self.request(model, ids, name='Anderer Name').preview_token
        assert token != self.request(model, ids, dpt='1.002').preview_token
        assert token != self.request(model, (ids[0], n_other(n))).preview_token

    def test_the_name_is_trimmed_and_blanks_inside_are_collapsed(self, pair):
        house, n, ids = pair

        plan = self.request(house.model(), ids, name='  Licht   Kueche \n')

        assert plan.changes[0].name == 'Licht Kueche'

    @pytest.mark.parametrize('length,ok', [(1, True), (120, True), (121, False)])
    def test_the_name_has_one_to_120_characters(self, length, ok, pair, german):
        house, n, ids = pair

        plan = self.request(house.model(), ids, name='x' * length)

        assert plan.ok is ok
        if not ok:
            refusal_of(plan, 'Please give a name of at most 120 characters for the own group address.')

    @pytest.mark.parametrize('name', [None, '', '   '], ids=safe_id)
    def test_a_name_is_required(self, name, pair, german):
        house, n, ids = pair

        refusal_of(self.request(house.model(), ids, name=name),
                   'Please give a name of at most 120 characters for the own group address.')

    @pytest.mark.parametrize('address', ['1/1', '1/1/1/1', 'a/b/c', '01/1/1', '32/0/0', '0/8/0', '0/0/256', '0/0/0', '',
                                         ' 1/1/1'], ids=safe_id)
    def test_an_address_that_is_no_three_level_group_address_is_refused(self, address, pair, german):
        house, n, ids = pair

        plan = self.request(house.model(), ids, address=address)

        assert not plan.ok and plan.changes == ()
        assert plan.errors and plan.errors[0]
        assert (plan.sender, plan.receiver) == ids

    def test_an_address_of_the_project_is_taken(self, pair, german):
        house, n, ids = pair
        house.group('7/1/20', 'vorhanden')

        plan = self.request(house.model(), ids)

        refusal_of(plan, 'The group address {address} is already taken.')
        assert '7/1/20' in plan.errors[0]

    def test_the_selected_type_wins_over_the_common_type(self, pair):
        house, n, ids = pair
        for oid in ids:
            house.objects[oid]['dpts'] = [SWITCH_DPT, {'main': 1, 'sub': 2}]

        plan = self.request(house.model(), ids, dpt='1.002')

        assert plan.changes[0].dpt == {'main': 1, 'sub': 2}

    def test_the_type_is_written_in_its_canonical_form(self, pair):
        house, n, ids = pair
        for oid in ids:
            house.objects[oid]['dpts'] = []

        plan = self.request(house.model(), ids, dpt='1.1')

        assert plan.changes[0].dpt == {'main': 1, 'sub': 1}

    def test_objects_without_a_declared_type_need_a_type_from_the_user(self, pair, german):
        house, n, ids = pair
        for oid in ids:
            house.objects[oid]['dpts'] = []

        plan = self.request(house.model(), ids)

        refusal_of(plan, 'Please choose a known datapoint type with main and sub type.')

    def test_a_type_that_the_objects_do_not_fit_is_refused_naming_the_object(self, pair, german):
        house, n, ids = pair

        plan = self.request(house.model(), ids, dpt='9.001')

        refusal_of(plan, '{object}: data type does not fit the group address ({dpt}).')
        assert '9.001' in plan.errors[0]

    def test_the_receiver_is_checked_against_the_type_too(self, pair, german):
        house, n, ids = pair
        house.objects[ids[1]]['dpts'] = [{'main': 9, 'sub': 1}]

        plan = self.request(house.model(), ids, dpt='1.001')

        refusal_of(plan, '{object}: data type does not fit the group address ({dpt}).')
        assert 'Kanal' in plan.errors[0]

    def test_an_object_with_a_generic_main_type_may_be_narrowed(self, pair):
        house, n, ids = pair
        house.objects[ids[0]]['dpts'] = [{'main': 1}]

        plan = self.request(house.model(), ids, dpt='1.001')

        assert plan.ok

    def test_an_unknown_type_is_refused(self, pair, german):
        house, n, ids = pair

        refusal_of(self.request(house.model(), ids, dpt='99.999'),
                   'Please choose a known datapoint type with main and sub type.')

    @pytest.mark.parametrize('side', [0, 1])
    def test_an_object_blocked_for_communication_is_refused(self, side, pair, german):
        house, n, ids = pair
        house.objects[ids[side]]['flags']['communication'] = False

        refusal_of(self.request(house.model(), ids), 'The communication object is blocked for communication.')

    def test_a_common_type_that_is_not_clearly_known_is_a_warning(self, pair):
        house, n, ids = pair
        house.objects[ids[1]]['dpts'] = []

        plan = self.request(house.model(), ids)

        assert plan.ok
        assert [w.source for w in plan.warnings] == ['The data type is not clearly known.']

    def test_an_address_in_a_reserved_block_asks_for_a_confirmation(self, pair):
        house, n, ids = pair
        model, function = planned(house.model(), room=n.kitchen, bindings={'switch': [n.channels[1]]})

        plan = self.request(model, ids, address='1/0/15')

        assert plan.ok
        warning, = plan.reservation_warnings
        assert warning['owner_id'] == function.function['id']
        assert plan.changes[0].reservation_override == function.function['id']

    def test_an_address_in_the_central_block_asks_for_a_confirmation(self, pair):
        house, n, ids = pair

        plan = self.request(house.model(), ids, address='3/2/9')

        warning, = plan.reservation_warnings
        assert warning['owner_id'] == 'central:3/2'
        assert plan.changes[0].reservation_override == 'central:3/2'

    def test_an_address_outside_every_reserved_block_needs_no_confirmation(self, pair):
        house, n, ids = pair

        plan = self.request(house.model(), ids, address='3/2/10')

        assert plan.reservation_warnings == ()
        assert plan.changes[0].reservation_override is None

    def test_a_custom_address_ignores_an_address_that_both_objects_share(self, pair, german):
        house, n, ids = pair
        house.group('1/1/1', 'gemeinsam')
        for oid in ids:
            house.objects[oid]['group_address_links'] = ['1/1/1']

        plan = self.request(house.model(), ids)

        assert plan.ok


def n_other(n):
    return n.channels[1]
