"""Proposals for functions from the links found in the devices, and their adoption."""
import copy
import hashlib
import uuid

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.projects.adoption import (
    AdoptionProposal, ExistingLink, StaleAdoption, adopt, owned_addresses, project_digest, propose_adoptions)
from knxplain.projects.custom_addresses import digest
from knxplain.projects.editing import EditError
from knxplain.projects import function_templates
from knxplain.projects.function_templates import templates
from knxplain.projects.model import ProjectModel
from projects.parameter_data import DIMMER, SHUTTER_MOVE, SWITCH, Plant

TEMPERATURE = {'main': 9, 'sub': 1}


@pytest.fixture(autouse=True)
def fresh_templates():
    """`templates()` keeps one set per language in a `functools.cache`. A mutant must not see a filled cache."""
    function_templates._templates.cache_clear()


def basic(*, room='r-kitchen', hardware='Switch Actuator'):
    """One actuator `Actuator 1` with the switch channel `Channel A` on 1/1/1 (command) and 1/1/2 (status), and a
    push button in `room`."""
    plant = Plant()
    actuator = plant.actuator('Actuator 1', hardware)
    button = plant.button('Button', room)
    plant.channel(actuator, button, '1/1/1', '1/1/2')
    return plant, actuator, button


def propose(plant):
    return propose_adoptions(plant.model())


def adopted(plant, picks=None):
    """The project data after the proposals (or `picks`: [{key, ...}]) were adopted."""
    raw = plant.raw()
    chosen = picks if picks is not None else [{'key': p.key} for p in propose_adoptions(ProjectModel(raw))[0]]
    return adopt(raw, chosen, project_digest(raw))


def key_of(addresses):
    return hashlib.sha256('|'.join(sorted(addresses)).encode()).hexdigest()[:16]


def source_of(call):
    with refused(EditError) as caught:
        call()
    return caught.value.args[0].source


class TestDigestAndOwnedAddresses:
    def test_the_digest_of_a_project_is_the_general_state_digest(self):
        raw = basic()[0].raw()

        assert project_digest(raw) == digest(raw)

    def test_another_project_gives_another_digest(self):
        raw = basic()[0].raw()
        changed = copy.deepcopy(raw)
        changed['group_addresses']['1/1/1']['name'] = 'renamed'

        assert project_digest(raw) != project_digest(changed)

    def test_a_project_without_functions_owns_no_address(self):
        assert owned_addresses({}) == set()
        assert owned_addresses({'function_units': {}}) == set()

    def test_the_addresses_of_all_roles_of_all_functions_are_owned(self):
        raw = {'function_units': {
            'u1': {'roles': {'a': {'address': '1/1/1'}, 'b': {'address': '1/1/2'}}},
            'u2': {'roles': {'a': {'address': '2/1/1'}}}}}

        assert owned_addresses(raw) == {'1/1/1', '1/1/2', '2/1/1'}


class TestProposalOfAChannel:
    def test_a_switch_channel_becomes_one_proposal_with_its_two_roles(self):
        plant, actuator, button = basic()

        proposals, links = propose(plant)

        assert len(proposals) == 1 and links == []
        proposal = proposals[0]
        assert (proposal.template_id, proposal.trade, proposal.room_id, proposal.device) == (
            'switch', 1, 'r-kitchen', actuator)
        assert set(proposal.roles) == {'switch', 'switch_status'}
        assert proposal.roles['switch'].model_dump() == {
            'address': '1/1/1', 'objects': [f'{actuator}/O-1', f'{button}/O-1'], 'dpt': '1.001',
            'custom_address': True}
        assert proposal.roles['switch_status'].model_dump() == {
            'address': '1/1/2', 'objects': [f'{actuator}/O-2', f'{button}/O-2'], 'dpt': '1.001',
            'custom_address': True}

    def test_the_name_of_a_proposal_in_a_room_is_the_template_and_the_room(self):
        proposal = propose(basic()[0])[0][0]

        assert proposal.name == f"{templates()['switch'].name} Kitchen"

    def test_the_key_is_stable_and_made_of_the_addresses_of_the_roles(self):
        proposal = propose(basic()[0])[0][0]

        assert proposal.key == key_of(['1/1/1', '1/1/2']) and len(proposal.key) == 16

    def test_the_key_does_not_depend_on_the_order_of_the_roles(self):
        first = propose(basic()[0])[0][0].key
        plant = Plant()
        actuator, button = plant.actuator('Actuator 1'), plant.button('Button', 'r-kitchen')
        plant.channel(actuator, button, '1/1/2', '1/1/1')

        assert propose(plant)[0][0].key == first

    def test_the_proposal_is_a_frozen_value_and_converts_to_a_dictionary(self):
        proposal = propose(basic()[0])[0][0]

        assert proposal.to_dict() == {
            'key': proposal.key, 'name': proposal.name, 'template_id': 'switch', 'trade': 1, 'room_id': 'r-kitchen',
            'device': proposal.device,
            'roles': {role: binding.model_dump() for role, binding in proposal.roles.items()}}
        with pytest.raises(AttributeError):
            proposal.name = 'other'

    def test_the_proposals_do_not_change_the_project(self):
        plant = basic()[0]
        model = plant.model()
        before = model.project_data()

        propose_adoptions(model)

        assert model.project_data() == before

    def test_a_project_without_devices_has_nothing_to_propose(self):
        assert propose_adoptions(Plant().model()) == ([], [])

    def test_objects_whose_text_differs_only_by_placeholders_and_colons_are_one_channel(self):
        plant = Plant()
        actuator, button = plant.actuator('Actuator 1'), plant.button('Button', 'r-kitchen')
        command = plant.object(actuator, 1, 'Channel A {{0}}:', write=True)
        report = plant.object(actuator, 2, 'Channel A', transmit=True)
        press = plant.object(button, 1, 'Key', transmit=True)
        plant.group('1/1/1', [command, press])
        plant.group('1/1/2', [report])

        proposals, _ = propose(plant)

        assert len(proposals) == 1 and set(proposals[0].roles) == {'switch', 'switch_status'}

    def test_two_channels_of_one_actuator_are_two_proposals(self):
        plant, actuator, button = basic()
        plant.channel(actuator, button, '1/2/1', '1/2/2', number=2, text='Channel B')

        proposals, _ = propose(plant)

        assert len(proposals) == 2
        assert {p.key for p in proposals} == {key_of(['1/1/1', '1/1/2']), key_of(['1/2/1', '1/2/2'])}

    def test_the_same_channel_text_on_two_actuators_is_two_channels(self):
        plant, _, button = basic()
        second = plant.actuator('Actuator 2')
        plant.channel(second, button, '1/3/1', '1/3/2', number=2)

        assert len(propose(plant)[0]) == 2

    def test_the_first_actuator_of_an_address_decides_its_channel_and_the_others_join_the_role(self):
        plant = Plant()
        first, second = plant.actuator('Actuator 1'), plant.actuator('Actuator 2')
        button = plant.button('Button', 'r-kitchen')
        one, two = plant.object(first, 1, 'Channel A', write=True), plant.object(second, 1, 'Channel B', write=True)
        status = plant.object(first, 2, 'Channel A', transmit=True)
        press = plant.object(button, 1, 'Key', transmit=True)
        plant.group('1/1/1', [two, one, press])
        plant.group('1/1/2', [status])

        proposal = propose(plant)[0][0]

        assert proposal.device == first
        assert proposal.roles['switch'].objects == [one, two, press]


class TestRoleBindings:
    def build(self, *, command_dpt=SWITCH, status_dpt=SWITCH, group_dpt=SWITCH, command=None, status=None):
        """An actuator channel with the given object types/flags; `command` and `status` change the object flags."""
        plant = Plant()
        actuator = plant.actuator('Actuator 1')
        command_id = plant.object(actuator, 1, 'Channel A', write=True, dpt=command_dpt)
        status_id = plant.object(actuator, 2, 'Channel A', transmit=True, dpt=status_dpt)
        plant.group('1/1/1', [command_id], group_dpt)
        plant.group('1/1/2', [status_id], group_dpt)
        plant.objects[command_id]['flags'].update(command or {})
        plant.objects[status_id]['flags'].update(status or {})
        return plant

    def test_a_plain_command_and_status_channel_is_proposed(self):
        assert len(propose(self.build())[0]) == 1

    @pytest.mark.parametrize('make', [lambda: None, lambda: {'main': 1, 'sub': None}, lambda: {'main': 1, 'sub': 2},
                                      lambda: {'main': 9, 'sub': 1}],
                             ids=['none', 'main-only', 'other-sub', 'other-main'])
    def test_an_address_without_the_exact_type_of_the_role_does_not_bind(self, make):
        proposals, links = propose(self.build(group_dpt=make()))

        assert proposals == [] and {link.address for link in links} == {'1/1/1', '1/1/2'}

    def test_an_actuator_object_without_the_communication_flag_does_not_fit(self):
        proposals, _ = propose(self.build(command={'communication': False}))

        assert proposals == []

    def test_an_actuator_object_that_neither_writes_nor_transmits_does_not_fit(self):
        proposals, _ = propose(self.build(command={'write': False, 'transmit': False}))

        assert proposals == []

    def test_an_actuator_object_that_only_transmits_does_not_take_a_command(self):
        proposals, _ = propose(self.build(command={'write': False, 'transmit': True}))

        assert proposals == []

    def test_a_status_object_that_also_receives_is_no_status_sender(self):
        proposals, links = propose(self.build(status={'write': True, 'transmit': True}))

        assert len(proposals) == 1 and set(proposals[0].roles) == {'switch'}
        assert [link.address for link in links] == ['1/1/2']

    def test_a_status_object_that_only_receives_is_no_status_sender(self):
        proposals, _ = propose(self.build(status={'write': True, 'transmit': False}))

        assert set(proposals[0].roles) == {'switch'}

    def test_a_command_object_that_receives_and_transmits_still_takes_a_command(self):
        proposals, _ = propose(self.build(command={'write': True, 'transmit': True}))

        assert set(proposals[0].roles) == {'switch', 'switch_status'}

    def test_an_object_with_another_main_type_does_not_fit(self):
        proposals, _ = propose(self.build(command_dpt=TEMPERATURE))

        assert proposals == []

    def test_an_object_with_the_same_main_and_another_sub_type_fits_an_adopted_function(self):
        proposals, _ = propose(self.build(command_dpt={'main': 1, 'sub': 2}))

        assert len(proposals) == 1

    def test_an_object_without_a_declared_type_fits(self):
        proposals, _ = propose(self.build(command_dpt=None, status_dpt=None))

        assert len(proposals) == 1

    def test_an_object_with_a_main_type_only_fits_a_role_of_the_same_main_type(self):
        proposals, _ = propose(self.build(command_dpt={'main': 1, 'sub': None}))

        assert len(proposals) == 1
        assert propose(self.build(command_dpt={'main': 9, 'sub': None}))[0] == []

    def test_an_object_of_another_device_with_the_wrong_type_stays_out_of_the_role(self):
        plant = self.build()
        other = plant.button('Button', 'r-kitchen')
        stray = plant.object(other, 1, 'Key', transmit=True, dpt=TEMPERATURE)
        plant.link('1/1/1', stray)

        proposal = propose(plant)[0][0]

        assert stray not in proposal.roles['switch'].objects

    def test_an_object_of_another_device_without_communication_stays_out_of_the_role(self):
        plant = self.build()
        other = plant.button('Button', 'r-kitchen')
        stray = plant.object(other, 1, 'Key', transmit=True, communication=False)
        plant.link('1/1/1', stray)

        assert stray not in propose(plant)[0][0].roles['switch'].objects

    def test_a_second_command_address_of_the_channel_is_no_second_switch_role(self):
        plant = self.build()
        plant.group('1/1/3', ['%s/O-1' % next(iter(plant.devices))], SWITCH)

        proposals, links = propose(plant)

        assert set(proposals[0].roles) == {'switch', 'switch_status'}
        assert proposals[0].roles['switch'].address == '1/1/1'
        assert [link.address for link in links] == ['1/1/3']

    def test_a_status_sender_elsewhere_does_not_make_an_actuator_object_a_status_sender(self):
        plant = self.build(status={'write': True, 'transmit': False})
        other = plant.button('Button', 'r-kitchen')
        plant.link('1/1/2', plant.object(other, 1, 'Key', transmit=True))

        proposals, links = propose(plant)

        assert set(proposals[0].roles) == {'switch'} and [link.address for link in links] == ['1/1/2']

    def test_a_command_receiver_elsewhere_does_not_make_an_actuator_object_a_command_receiver(self):
        plant = self.build(command={'write': False, 'transmit': True})
        other = plant.button('Lamp', 'r-kitchen')
        plant.link('1/1/1', plant.object(other, 1, 'Lamp', write=True))

        assert propose(plant)[0] == []

    def test_the_addresses_of_a_channel_are_tried_in_the_order_of_their_numbers(self):
        plant = self.build()
        actuator = next(iter(plant.devices))
        plant.group('1/1/10', [plant.object(actuator, 5, 'Channel A', write=True)])
        plant.group('1/1/9', [plant.object(actuator, 6, 'Channel A', write=True)])

        proposal = propose(plant)[0][0]

        assert proposal.roles['switch'].address == '1/1/1'
        plant.groups.pop('1/1/1')
        plant.objects[f'{actuator}/O-1']['group_address_links'].clear()
        assert propose(plant)[0][0].roles['switch'].address == '1/1/9'

    def test_an_object_that_a_role_uses_is_not_given_to_a_second_role(self):
        plant, actuator, button = basic()
        shared = f'{button}/O-1'
        plant.link('1/1/2', shared)

        proposal = propose(plant)[0][0]

        assert shared in proposal.roles['switch'].objects
        assert shared not in proposal.roles['switch_status'].objects

    def test_an_address_whose_remaining_objects_do_not_fit_the_direction_does_not_bind(self):
        plant, actuator, button = basic()
        plant.groups['1/1/2']['communication_object_ids'] = []
        for object_id in (f'{actuator}/O-2', f'{button}/O-2'):
            plant.objects[object_id]['group_address_links'].remove('1/1/2')
        plant.group('1/1/2', [f'{button}/O-1'], SWITCH)

        proposal = propose(plant)[0][0]

        assert set(proposal.roles) == {'switch'}


class TestChoosingTheTemplate:
    def test_a_tie_between_templates_keeps_the_earlier_one(self):
        assert propose(basic()[0])[0][0].template_id == 'switch'

    def test_a_template_that_covers_more_addresses_wins(self):
        plant, actuator, button = basic()
        relative = plant.object(actuator, 20, 'Channel A', write=True, dpt={'main': 3, 'sub': 7})
        brightness = plant.object(actuator, 21, 'Channel A', write=True, dpt=DIMMER)
        plant.group('1/1/3', [relative], {'main': 3, 'sub': 7})
        plant.group('1/1/4', [brightness], DIMMER)

        proposal = propose(plant)[0][0]

        assert proposal.template_id == 'dimming'
        assert set(proposal.roles) == {'switch', 'switch_status', 'dim_relative', 'brightness'}
        assert proposal.name == f"{templates()['dimming'].name} Kitchen"

    def test_a_template_is_taken_only_when_its_required_roles_are_bound(self):
        plant = Plant()
        actuator = plant.actuator('Actuator 1')
        value = plant.object(actuator, 1, 'Channel A', write=True, dpt=DIMMER)
        plant.group('1/1/1', [value], DIMMER)

        assert propose(plant) == ([], [ExistingLink('1/1/1', None, (actuator,))])

    def test_a_measured_value_alone_has_no_free_template(self):
        plant = Plant()
        actuator = plant.actuator('Actuator 1')
        value = plant.object(actuator, 1, 'Channel A', transmit=True, dpt={'main': 14, 'sub': 56})
        plant.group('1/1/1', [value], {'main': 14, 'sub': 56})

        assert propose(plant)[0] == []

    def test_a_template_with_a_required_status_role_fits_a_sensor(self):
        plant = Plant()
        sensor = plant.actuator('Actuator 1')
        value = plant.object(sensor, 1, 'Channel A', transmit=True, dpt=TEMPERATURE)
        plant.group('1/1/1', [value], TEMPERATURE)

        proposal = propose(plant)[0][0]

        assert proposal.template_id == 'temperature' and proposal.trade == 3

    def test_the_trade_is_the_first_of_the_allowed_trades(self):
        proposal = propose(basic()[0])[0][0]

        assert templates()['switch'].allowed_trades[0] == proposal.trade

    @pytest.mark.parametrize('hardware', ['Shutter Actuator', 'Jalousie Aktor', 'Blind Actuator', 'SHUTTER Actuator'],
                             ids=safe_id)
    def test_a_shutter_actuator_gets_no_template_outside_shading(self, hardware):
        proposals, links = propose(basic(hardware=hardware)[0])

        assert proposals == [] and len(links) == 2

    @pytest.mark.parametrize('hardware', ['Switch Actuator', 'Dimmer', 'Heating Aktor'], ids=safe_id)
    def test_other_actuators_get_the_switch_template(self, hardware):
        assert propose(basic(hardware=hardware)[0])[0][0].template_id == 'switch'

    def test_a_shutter_actuator_gets_a_shading_template(self):
        plant = Plant()
        actuator = plant.actuator('Actuator 1', 'Shutter Actuator')
        move = plant.object(actuator, 1, 'Channel A', write=True, dpt=SHUTTER_MOVE)
        plant.group('1/1/1', [move], SHUTTER_MOVE)

        proposal = propose(plant)[0][0]

        assert proposal.template_id == 'roller_shutter' and proposal.trade == 2

    def test_a_shutter_function_works_for_any_actuator_too(self):
        plant = Plant()
        actuator = plant.actuator('Actuator 1', 'Switch Actuator')
        move = plant.object(actuator, 1, 'Channel A', write=True, dpt=SHUTTER_MOVE)
        plant.group('1/1/1', [move], SHUTTER_MOVE)

        assert propose(plant)[0][0].template_id == 'roller_shutter'

    def test_a_device_with_a_shutter_name_that_is_no_actuator_has_no_channel(self):
        plant = Plant()
        sender = plant.device('Wall', 'Beschattung Panel')
        press = plant.object(sender, 1, 'Key', transmit=True)
        plant.group('1/1/1', [press])

        proposals, links = propose(plant)

        assert proposals == [] and [link.address for link in links] == ['1/1/1']


class TestRoomAndName:
    def senders(self, *rooms):
        """A switch channel whose command address has one sending button per entry of `rooms`."""
        plant = Plant()
        actuator = plant.actuator('Actuator 1')
        command = plant.object(actuator, 1, 'Channel A', write=True)
        report = plant.object(actuator, 2, 'Channel A', transmit=True)
        pressed = [plant.object(plant.button(f'Button {n}', room), 1, 'Key', transmit=True)
                   for n, room in enumerate(rooms, start=1)]
        plant.group('1/1/1', [command, *pressed])
        plant.group('1/1/2', [report])
        return plant

    def test_the_room_is_the_one_room_in_which_all_senders_stand(self):
        assert propose(self.senders('r-kitchen', 'r-kitchen'))[0][0].room_id == 'r-kitchen'

    @pytest.mark.parametrize('room', ['r-kitchen', 'r-hall', 'r-stairs'], ids=safe_id)
    def test_a_room_a_corridor_and_a_stairway_are_rooms(self, room):
        proposal = propose(self.senders(room))[0][0]

        assert proposal.room_id == room

    @pytest.mark.parametrize('room', ['f-upper', 'f-ground', 'b-house', None], ids=safe_id)
    def test_a_sender_in_no_room_gives_no_room(self, room):
        assert propose(self.senders(room))[0][0].room_id is None

    def test_senders_in_two_rooms_give_no_room(self):
        assert propose(self.senders('r-kitchen', 'r-hall'))[0][0].room_id is None

    def test_a_sender_without_a_room_next_to_one_in_a_room_gives_no_room(self):
        assert propose(self.senders('r-kitchen', None))[0][0].room_id is None

    def test_an_address_without_a_sender_outside_the_actuators_gives_no_room(self):
        plant = Plant()
        actuator, lamp = plant.actuator('Actuator 1', room='r-kitchen'), plant.button('Lamp', 'r-kitchen')
        command = plant.object(actuator, 1, 'Channel A', write=True)
        receive = plant.object(lamp, 1, 'Lamp', write=True)
        plant.group('1/1/1', [command, receive])

        assert propose(plant)[0][0].room_id is None

    def test_an_actuator_that_sends_does_not_decide_the_room(self):
        plant = self.senders('r-kitchen')
        actuator = next(iter(plant.devices))
        plant.places[actuator] = 'r-hall'
        plant.objects[f'{actuator}/O-1']['flags']['transmit'] = True

        assert propose(plant)[0][0].room_id == 'r-kitchen'

    def test_a_receiver_in_another_room_does_not_decide_the_room(self):
        plant = self.senders('r-kitchen')
        lamp = plant.button('Lamp', 'r-hall')
        receive = plant.object(lamp, 1, 'Lamp', write=True)
        plant.link('1/1/1', receive)

        assert propose(plant)[0][0].room_id == 'r-kitchen'

    def test_the_room_comes_from_the_senders_of_the_required_role(self):
        plant = self.senders('r-kitchen')
        sensor = plant.button('Sensor', 'r-hall')
        beacon = plant.object(sensor, 1, 'Beacon', transmit=True)
        plant.group('1/1/2', [beacon])

        assert propose(plant)[0][0].room_id == 'r-kitchen'

    def test_without_a_room_the_name_holds_the_template_the_actuator_and_the_channel(self):
        proposal = propose(self.senders(None))[0][0]

        assert proposal.name == f"{templates()['switch'].name} Actuator 1 Channel A"

    def test_a_channel_without_a_text_leaves_it_out_of_the_name(self):
        plant = Plant()
        actuator = plant.actuator('Actuator 1')
        command = plant.object(actuator, 1, '', write=True)
        report = plant.object(actuator, 2, '', transmit=True)
        plant.group('1/1/1', [command])
        plant.group('1/1/2', [report])

        assert propose(plant)[0][0].name == f"{templates()['switch'].name} Actuator 1"

    def test_the_text_of_the_channel_is_cleaned_in_the_name(self):
        plant = Plant()
        actuator = plant.actuator('Actuator 1')
        command = plant.object(actuator, 1, 'Channel A {{ChNo}}:', write=True)
        report = plant.object(actuator, 2, 'Channel A {{ChNo}}:', transmit=True)
        plant.group('1/1/1', [command])
        plant.group('1/1/2', [report])

        assert propose(plant)[0][0].name == f"{templates()['switch'].name} Actuator 1 Channel A"

    def test_the_room_of_a_sender_appears_by_its_name_in_the_proposal(self):
        assert propose(self.senders('r-hall'))[0][0].name.endswith('Hall')


class TestOrderAndNames:
    def three_channels(self):
        """Channels of three actuators: one in the kitchen, one in the hall, one without a room (two rooms)."""
        plant = Plant()
        kitchen, hall = plant.button('Kitchen button', 'r-kitchen'), plant.button('Hall button', 'r-hall')
        stairs = plant.button('Stairs button', 'r-stairs')
        plant.channel(plant.actuator('Actuator K'), kitchen, '1/1/1', '1/1/2', number=1)
        plant.channel(plant.actuator('Actuator H'), hall, '1/2/1', '1/2/2', number=2)
        mixed = plant.actuator('Actuator X')
        plant.channel(mixed, kitchen, '1/3/1', '1/3/2', number=3)
        plant.link('1/3/1', plant.object(stairs, 100, 'Key', transmit=True))
        return plant

    def test_proposals_with_a_room_come_first_in_the_order_of_the_room_paths(self):
        proposals, _ = propose(self.three_channels())

        assert [p.room_id for p in proposals] == ['r-hall', 'r-kitchen', None]

    def test_proposals_of_one_room_are_ordered_by_name_and_then_by_key(self):
        plant = Plant()
        button = plant.button('Button', 'r-kitchen')
        plant.channel(plant.actuator('Actuator 1', 'Dimmer'), button, '1/1/1', '1/1/2', number=1)
        plant.channel(plant.actuator('Actuator 2'), button, '1/2/1', '1/2/2', number=2)
        dimming = plant.object(plant.actuator('Actuator 3', 'Dimmer'), 1, 'Channel A', write=True, dpt=DIMMER)
        plant.group('1/4/1', [dimming, f'{button}/O-1'], DIMMER)

        proposals, _ = propose(plant)

        assert [p.name for p in proposals] == sorted(p.name for p in proposals)

    def test_the_order_of_the_room_comes_before_the_order_of_the_names(self):
        plant = Plant()
        hall, kitchen = plant.button('Hall button', 'r-hall'), plant.button('Kitchen button', 'r-kitchen')
        plant.channel(plant.actuator('Actuator 1'), hall, '1/1/1', '1/1/2', number=1)
        dimmer = plant.actuator('Actuator 2', 'Dimmer')
        plant.channel(dimmer, kitchen, '1/2/1', '1/2/2', number=2)
        plant.link('1/2/1', plant.object(dimmer, 90, 'Channel A', write=True, dpt=DIMMER))
        plant.group('1/2/3', [f'{dimmer}/O-90'], DIMMER)

        proposals, _ = propose(plant)

        assert [p.room_id for p in proposals] == ['r-hall', 'r-kitchen']
        assert proposals[0].name > proposals[1].name

    def test_the_path_of_a_room_is_compared_with_the_separator_between_its_steps(self):
        plant = Plant()
        plant.places = {}
        first, second = plant.button('Button 1', 'r-a'), plant.button('Button 2', 'r-b')
        plant.channel(plant.actuator('Actuator 1'), first, '1/1/1', '1/1/2', number=1)
        plant.channel(plant.actuator('Actuator 2'), second, '1/2/1', '1/2/2', number=2)
        raw = plant.raw()
        raw['locations'] = {'House': {'identifier': 'b', 'type': 'Building', 'devices': [], 'spaces': {
            'Wing!': {'identifier': 'f-b', 'type': 'Floor', 'devices': [], 'spaces': {
                'Room B': {'identifier': 'r-b', 'type': 'Room', 'devices': [second], 'spaces': {}}}},
            'Wing': {'identifier': 'f-a', 'type': 'Floor', 'devices': [], 'spaces': {
                'Room A': {'identifier': 'r-a', 'type': 'Room', 'devices': [first], 'spaces': {}}}}}}}

        proposals, _ = propose_adoptions(ProjectModel(raw))

        assert [p.room_id for p in proposals] == ['r-a', 'r-b']

    def test_two_proposals_of_the_same_kind_in_one_room_get_a_number(self):
        plant = Plant()
        button = plant.button('Button', 'r-kitchen')
        plant.channel(plant.actuator('Actuator 1'), button, '1/1/1', '1/1/2', number=1)
        plant.channel(plant.actuator('Actuator 2'), button, '1/2/1', '1/2/2', number=2)
        plant.channel(plant.actuator('Actuator 3'), button, '1/3/1', '1/3/2', number=3)

        proposals, _ = propose(plant)

        base = f"{templates()['switch'].name} Kitchen"
        assert [p.name for p in proposals] == [base, base + ' 2', base + ' 3']
        assert [p.key for p in proposals] == sorted(p.key for p in proposals)

    def test_a_number_is_counted_per_name(self):
        plant = Plant()
        kitchen, hall = plant.button('Kitchen button', 'r-kitchen'), plant.button('Hall button', 'r-hall')
        plant.channel(plant.actuator('Actuator 1'), kitchen, '1/1/1', '1/1/2', number=1)
        plant.channel(plant.actuator('Actuator 2'), hall, '1/2/1', '1/2/2', number=2)
        plant.channel(plant.actuator('Actuator 3'), kitchen, '1/3/1', '1/3/2', number=3)

        names = [p.name for p in propose(plant)[0]]

        assert sorted(names) == sorted([f"{templates()['switch'].name} Kitchen",
                                        f"{templates()['switch'].name} Kitchen 2",
                                        f"{templates()['switch'].name} Hall"])

    def test_the_same_name_without_a_room_is_numbered_too(self):
        plant = Plant()
        plant.channel(plant.actuator('Actuator 1'), plant.button('Button'), '1/1/1', '1/1/2', number=1)
        plant.channel(plant.actuator('Actuator 1'), plant.button('Button'), '1/2/1', '1/2/2', number=2)

        names = [p.name for p in propose(plant)[0]]

        assert len(set(names)) == 2 and sum(n.endswith(' 2') for n in names) == 1


class TestExistingLinks:
    def test_an_address_that_no_proposal_takes_is_an_existing_link(self):
        plant, actuator, button = basic()
        press = plant.object(button, 9, 'Other key', transmit=True)
        plant.group('2/1/1', [press])

        proposals, links = propose(plant)

        assert len(proposals) == 1
        assert links == [ExistingLink(address='2/1/1', space_id='r-kitchen', participants=(button,))]

    def test_an_address_without_participants_is_no_link(self):
        plant, _, _ = basic()
        plant.group('2/1/1', [])

        assert propose(plant)[1] == []

    def test_the_addresses_of_a_proposal_are_no_links(self):
        assert propose(basic()[0])[1] == []

    def test_the_participants_are_the_distinct_devices_in_the_order_of_their_names(self):
        plant = Plant()
        zulu, alpha = plant.button('Zulu', 'r-hall'), plant.button('Alpha', 'r-kitchen')
        one, two, three = (plant.object(zulu, 1, 'a', transmit=True), plant.object(alpha, 1, 'b', transmit=True),
                           plant.object(alpha, 2, 'c', write=True))
        plant.group('2/1/1', [one, two, three])

        link = propose(plant)[1][0]

        assert link.participants == (alpha, zulu) and link.space_id == 'r-kitchen'

    def test_the_space_of_the_first_device_is_given_and_none_when_it_has_none(self):
        plant = Plant()
        loose = plant.button('Loose')
        plant.group('2/1/1', [plant.object(loose, 1, 'a', transmit=True)])

        assert propose(plant)[1][0].space_id is None

    def test_the_links_are_ordered_by_the_numbers_of_their_addresses(self):
        plant = Plant()
        button = plant.button('Button', 'r-kitchen')
        for address in ('1/1/10', '1/1/2', '2/0/1', '1/10/1', '1/2/0'):
            number = int(address.replace('/', '')) % 1000 + 1
            plant.group(address, [plant.object(button, number, address, transmit=True)])

        assert [link.address for link in propose(plant)[1]] == ['1/1/2', '1/1/10', '1/2/0', '1/10/1', '2/0/1']

    def test_an_address_that_is_no_number_sorts_before_the_numbered_ones(self):
        plant = Plant()
        button = plant.button('Button', 'r-kitchen')
        for number, address in enumerate(('1/1/1', 'x/1/1', '0/0/2'), start=1):
            plant.group(address, [plant.object(button, number, address, transmit=True)])

        assert [link.address for link in propose(plant)[1]] == ['0/0/2', 'x/1/1', '1/1/1']

    def test_addresses_with_the_same_numbers_are_ordered_by_their_text(self):
        plant = Plant()
        button = plant.button('Button', 'r-kitchen')
        for number, address in enumerate(('x/y/1', 'a/b/1'), start=1):
            plant.group(address, [plant.object(button, number, address, transmit=True)])

        assert [link.address for link in propose(plant)[1]] == ['a/b/1', 'x/y/1']

    def test_the_link_converts_to_a_dictionary_with_a_list_of_devices(self):
        plant = Plant()
        button = plant.button('Button', 'r-kitchen')
        plant.group('2/1/1', [plant.object(button, 1, 'a', transmit=True)])

        assert propose(plant)[1][0].to_dict() == {'address': '2/1/1', 'space_id': 'r-kitchen',
                                                  'participants': [button]}

    def test_the_link_is_a_frozen_value(self):
        link = ExistingLink('2/1/1', None, ())

        with pytest.raises(AttributeError):
            link.address = '2/1/2'


class TestAfterAdoption:
    def test_the_addresses_of_an_adopted_function_are_neither_proposed_nor_listed(self):
        plant, actuator, button = basic()
        new, _ = adopted(plant)

        proposals, links = propose_adoptions(ProjectModel(new))

        assert proposals == [] and links == []

    def test_another_address_of_an_adopted_channel_stays_an_existing_link(self):
        plant, actuator, button = basic()
        plant.group('1/1/3', [f'{actuator}/O-1'], SWITCH)
        new, _ = adopted(plant, [{'key': propose(plant)[0][0].key}])

        proposals, links = propose_adoptions(ProjectModel(new))

        assert proposals == [] and [link.address for link in links] == ['1/1/3']

    def test_a_second_channel_is_still_proposed_after_the_first_was_adopted(self):
        plant, actuator, button = basic()
        plant.channel(actuator, button, '1/2/1', '1/2/2', number=2, text='Channel B')
        first = [p for p in propose(plant)[0] if p.roles['switch'].address == '1/1/1']
        new, _ = adopted(plant, [{'key': first[0].key}])

        proposals, links = propose_adoptions(ProjectModel(new))

        assert [p.roles['switch'].address for p in proposals] == ['1/2/1'] and links == []

    def test_objects_of_a_function_on_a_device_that_is_no_actuator_do_not_serve_a_channel(self):
        plant = Plant()
        button, other = plant.button('Button 1', 'r-kitchen'), plant.button('Button 2', 'r-kitchen')
        actuator = plant.actuator('Actuator 1')
        plant.channel(actuator, button, '1/1/1', '1/1/2')
        plant.object(other, 1, 'Key', transmit=True)
        new, _ = adopted(plant)

        assert propose_adoptions(ProjectModel(new))[0] == []


class TestAdopt:
    def test_an_accepted_proposal_becomes_an_adopted_function_with_a_stable_id(self):
        plant, actuator, button = basic()
        proposal = propose(plant)[0][0]
        raw = plant.raw()

        new, messages = adopt(raw, [{'key': proposal.key}], project_digest(raw))

        unit_id = uuid.uuid5(uuid.NAMESPACE_URL, 'knxplain:adopted:' + proposal.key).hex
        assert new['function_units'] == {unit_id: {
            'id': unit_id, 'name': proposal.name, 'template_id': 'switch', 'template_version': 1, 'trade': 1,
            'room_id': 'r-kitchen', 'area_id': None, 'scope': 'area', 'origin': 'adopted', 'base': None,
            'size': None, 'roles': {role: binding.model_dump() for role, binding in proposal.roles.items()}}}
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'count': 1, 'names': proposal.name}

    def test_the_given_project_is_not_changed_and_nothing_else_in_it_changes(self):
        plant = basic()[0]
        raw = plant.raw()
        before = copy.deepcopy(raw)

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key}], project_digest(raw))

        assert raw == before
        assert {k: v for k, v in new.items() if k != 'function_units'} == before
        new['devices'].clear()
        assert raw == before

    def test_the_new_project_is_valid_and_owns_the_addresses(self):
        new, _ = adopted(basic()[0])

        assert owned_addresses(new) == {'1/1/1', '1/1/2'} and ProjectModel(new)

    def test_an_existing_function_stays_when_another_one_is_adopted(self):
        plant, actuator, button = basic()
        plant.channel(actuator, button, '1/2/1', '1/2/2', number=2, text='Channel B')
        first, second = sorted(propose(plant)[0], key=lambda p: p.roles['switch'].address)
        once, _ = adopted(plant, [{'key': first.key}])

        twice, _ = adopt(once, [{'key': second.key}], project_digest(once))

        assert len(once['function_units']) == 1 and len(twice['function_units']) == 2
        assert set(once['function_units']) <= set(twice['function_units'])

    def test_two_proposals_are_adopted_together_and_both_named_in_the_message(self):
        plant, actuator, button = basic()
        plant.channel(actuator, button, '1/2/1', '1/2/2', number=2, text='Channel B')
        proposals = propose(plant)[0]
        raw = plant.raw()

        new, messages = adopt(raw, [{'key': p.key} for p in proposals], project_digest(raw))

        assert len(new['function_units']) == 2
        assert messages[0].values == {'count': 2, 'names': ', '.join(p.name for p in proposals)}

    def test_the_same_proposal_picked_twice_is_adopted_once(self):
        plant = basic()[0]
        key = propose(plant)[0][0].key
        raw = plant.raw()

        new, messages = adopt(raw, [{'key': key}, {'key': key}], project_digest(raw))

        assert len(new['function_units']) == 1 and messages[0].values['count'] == 1

    def test_the_message_for_one_and_for_several_functions_differs(self):
        plant, actuator, button = basic()
        plant.channel(actuator, button, '1/2/1', '1/2/2', number=2, text='Channel B')
        proposals = propose(plant)[0]
        raw = plant.raw()

        one = adopt(raw, [{'key': proposals[0].key}], project_digest(raw))[1][0]
        both = adopt(raw, [{'key': p.key} for p in proposals], project_digest(raw))[1][0]

        assert one.source != both.source and translated(one) and translated(both)

    def test_a_project_that_changed_since_the_proposals_is_refused_as_stale(self):
        plant = basic()[0]
        key = propose(plant)[0][0].key
        raw = plant.raw()

        with refused(StaleAdoption):
            adopt(raw, [{'key': key}], project_digest({**raw, 'info': {'name': 'other'}}))

    def test_a_proposal_that_the_project_no_longer_offers_is_stale(self):
        plant = basic()[0]
        raw = plant.raw()

        with refused(StaleAdoption):
            adopt(raw, [{'key': 'unknown'}], project_digest(raw))
        with refused(StaleAdoption):
            adopt(raw, [{}], project_digest(raw))

    def test_nothing_chosen_is_refused_after_the_digest_check(self):
        raw = basic()[0].raw()

        with refused(EditError) as caught:
            adopt(raw, [], project_digest(raw))
        with refused(StaleAdoption):
            adopt(raw, [], 'not the digest')

        assert not isinstance(caught.value, StaleAdoption)

    def test_the_refusals_answer_with_their_own_texts(self):
        plant = basic()[0]
        raw = plant.raw()
        key = propose(plant)[0][0].key
        stale = source_of(lambda: adopt(raw, [{'key': key}], 'x'))
        unknown = source_of(lambda: adopt(raw, [{'key': 'x'}], project_digest(raw)))
        empty = source_of(lambda: adopt(raw, [], project_digest(raw)))
        name = source_of(lambda: adopt(raw, [{'key': key, 'name': ' ' * 3}], project_digest(raw)))
        room = source_of(lambda: adopt(raw, [{'key': key, 'room_id': 'f-upper'}], project_digest(raw)))

        assert stale == unknown and len({stale, empty, name, room}) == 4

    def test_the_stale_refusal_is_an_edit_error(self):
        assert issubclass(StaleAdoption, EditError)

    def test_a_chosen_name_replaces_the_name_and_blanks_are_collapsed(self):
        plant = basic()[0]
        key = propose(plant)[0][0].key
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': key, 'name': '  Kitchen \t light  '}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['name'] == 'Kitchen light'

    def test_an_empty_name_keeps_the_proposed_name(self):
        plant = basic()[0]
        proposal = propose(plant)[0][0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': proposal.key, 'name': ''}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['name'] == proposal.name

    def test_a_name_of_blanks_only_is_refused(self):
        plant = basic()[0]
        raw = plant.raw()

        with refused(EditError):
            adopt(raw, [{'key': propose(plant)[0][0].key, 'name': '   '}], project_digest(raw))

    def test_a_name_of_the_maximum_length_is_taken_and_a_longer_one_is_refused(self):
        plant = basic()[0]
        key = propose(plant)[0][0].key
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': key, 'name': 'n' * 120}], project_digest(raw))
        with refused(EditError) as caught:
            adopt(raw, [{'key': key, 'name': 'n' * 121}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['name'] == 'n' * 120
        assert not isinstance(caught.value, StaleAdoption)

    def test_a_name_that_is_no_text_is_taken_as_its_text(self):
        plant = basic()[0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key, 'name': 42}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['name'] == '42'

    def test_a_chosen_room_replaces_the_proposed_one(self):
        plant = basic()[0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key, 'room_id': 'r-hall'}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['room_id'] == 'r-hall'

    @pytest.mark.parametrize('room', ['r-stairs', 'r-kitchen'], ids=safe_id)
    def test_a_corridor_a_stairway_and_a_room_can_be_chosen(self, room):
        plant = basic()[0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key, 'room_id': room}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['room_id'] == room

    @pytest.mark.parametrize('room', [None, ''], ids=safe_id)
    def test_a_room_of_none_or_an_empty_text_takes_the_room_away(self, room):
        plant = basic()[0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key, 'room_id': room}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['room_id'] is None

    def test_without_a_chosen_room_the_proposed_one_stays(self):
        plant = basic()[0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['room_id'] == 'r-kitchen'

    @pytest.mark.parametrize('room', ['f-upper', 'f-ground', 'b-house', 'unknown'], ids=safe_id)
    def test_a_space_that_is_no_room_cannot_be_chosen(self, room):
        plant = basic()[0]
        raw = plant.raw()

        with refused(EditError) as caught:
            adopt(raw, [{'key': propose(plant)[0][0].key, 'room_id': room}], project_digest(raw))

        assert not isinstance(caught.value, StaleAdoption)

    def test_a_proposal_without_a_room_can_stay_without_one(self):
        plant = basic(room=None)[0]
        raw = plant.raw()

        new, _ = adopt(raw, [{'key': propose(plant)[0][0].key}], project_digest(raw))

        assert next(iter(new['function_units'].values()))['room_id'] is None

    def test_the_adopted_function_is_not_proposed_again(self):
        plant = basic()[0]
        new, _ = adopted(plant)

        assert propose_adoptions(ProjectModel(new)) == ([], [])


class TestProposalValues:
    def test_a_proposal_holds_its_seven_fields(self):
        proposal = AdoptionProposal('k', 'n', 't', 1, None, {}, 'd')

        assert (proposal.key, proposal.name, proposal.template_id, proposal.trade, proposal.room_id, proposal.roles,
                proposal.device) == ('k', 'n', 't', 1, None, {}, 'd')
        assert proposal.to_dict() == {'key': 'k', 'name': 'n', 'template_id': 't', 'trade': 1, 'room_id': None,
                                      'roles': {}, 'device': 'd'}
