"""The room book and the project documents: pure views of the model, as data, CSV and ZIP."""
import copy
import io
import zipfile

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.i18n import catalog, using_language
from knxplain.projects import documents as module
from knxplain.projects.documents import (
    MAX_SPACE_ID, SEPARATOR, _address_key, _cell, _chosen_rooms, _clean, _device_rooms, _devices_by_room, _entry,
    _function_row, _object_label, _role_label, _units_by_address, address_list, bill_of_materials, build_document,
    button_list, document_csv, document_rows, documents, documents_archive, function_list, handover, room_book,
    room_book_rows, terminal_plan, to_csv)
from knxplain.projects.function_templates import templates
from knxplain.projects.model import ProjectModel
from projects.storage_data import (
    ACTOR, ACTOR_STATUS, ACTOR_SWITCH, BUTTON, BUTTON_SEND, FUNCTION, GROUND, HOUSE, KITCHEN, LONELY,  # noqa: F401
    fresh_caches, house, space)

pytestmark = pytest.mark.usefixtures('fresh_caches')

AS_OF = '2026-11-18T10:00:02+00:00'
ORDER = ['room-book', 'function-list', 'button-list', 'terminal-plan', 'address-list', 'bill-of-materials', 'handover']
SWITCH_NAME = templates()['switch'].name


def project(**options):
    """The house with a bathroom (holding the device without objects), an upper floor and a bedroom."""
    raw = house(lonely=True, **options)
    ground = raw['locations']['House']['spaces']['Ground']
    ground['spaces']['Bathroom'] = space('R-2', 'Room', [LONELY])
    raw['locations']['House']['spaces']['Upper'] = space('F-2', 'Floor', Bedroom=space('R-3', 'Room'))
    return raw


def model(raw=None):
    return ProjectModel(raw if raw is not None else project())


def book(raw=None, space_id=None):
    return room_book(model(raw), space_id)


def room_named(result, name):
    return next(room for room in result['rooms'] if room['name'] == name)


class TestHelpers:
    @pytest.mark.parametrize(('text', 'cleaned'), [
        ('Channel {{ChNo}}:', 'Channel'), ('  A  ', 'A'), ('A: ', 'A'), ('A {{x}} B', 'A  B'), ('', ''),
        (None, ''), (5, ''), (('A',), ''), ('{{x}}{{y}}', '')], ids=safe_id)
    def test_a_text_loses_placeholders_trailing_colons_and_blanks(self, text, cleaned):
        assert _clean(text) == cleaned

    @pytest.mark.parametrize(('device', 'text', 'label'), [
        ('Actor', 'Channel A', 'Actor, Channel A'), ('Actor', '', 'Actor'), ('', 'Channel A', 'Channel A'),
        ('', '', ''), ('Actor {{x}}:', 'Channel {{ChNo}}: ', 'Actor, Channel'), ('Actor', '{{x}}', 'Actor'),
        (None, 'Channel', 'Channel'), ('Actor', None, 'Actor')], ids=safe_id)
    def test_an_object_label_joins_device_and_text_with_a_comma(self, device, text, label):
        assert _object_label(device, text) == label

    @pytest.mark.parametrize(('address', 'key'), [
        ('1/1/10', (1, 1, 10)), ('0/0/1', (0, 0, 1)), ('1/x/10', (1, 0, 10)), ('1/-1/3', (1, 0, 3)),
        ('31/7/255', (31, 7, 255)), ('', (0,)), ('2/3', (2, 3))], ids=safe_id)
    def test_a_group_address_sorts_by_its_numbers(self, address, key):
        assert _address_key(address) == key

    def test_the_addresses_sort_by_number_and_not_by_text(self):
        addresses = ['1/1/10', '1/1/9', '1/10/1', '1/2/1', '10/0/0', '2/0/0']

        assert sorted(addresses, key=_address_key) == ['1/1/9', '1/1/10', '1/2/1', '1/10/1', '2/0/0', '10/0/0']

    def test_the_first_function_with_an_address_owns_it(self):
        raw = {'function_units': {'a': {'name': 'A', 'roles': {'r': {'address': '1/1/1'}, 's': {'address': '1/1/2'}}},
                                  'b': {'name': 'B', 'roles': {'r': {'address': '1/1/1'}}}, 'c': {'name': 'C'}}}

        found = _units_by_address(raw)

        assert {address: unit['name'] for address, unit in found.items()} == {'1/1/1': 'A', '1/1/2': 'A'}

    def test_a_project_without_functions_owns_no_address(self):
        assert _units_by_address({}) == {}

    def test_the_devices_of_a_room_are_collected_by_the_room_identifier(self):
        assert _devices_by_room(project()['locations']) == {
            HOUSE: [], GROUND: [], KITCHEN: [ACTOR, BUTTON], 'R-2': [LONELY], 'F-2': [], 'R-3': []}

    def test_a_space_without_an_identifier_is_skipped_but_its_children_are_not(self):
        spaces = {'X': {'devices': [ACTOR], 'spaces': {'Y': space('r', 'Room', [BUTTON])}}}

        assert _devices_by_room(spaces) == {'r': [BUTTON]}

    def test_a_space_with_an_empty_identifier_is_skipped(self):
        assert _devices_by_room({'X': {'identifier': '', 'devices': [ACTOR], 'spaces': {}}}) == {}

    def test_a_space_without_devices_or_children_is_fine(self):
        assert _devices_by_room({'X': {'identifier': 'x'}}) == {'x': []}

    def test_the_same_identifier_twice_collects_all_devices(self):
        spaces = {'A': space('r', 'Room', [ACTOR]), 'B': space('r', 'Room', [BUTTON])}

        assert _devices_by_room(spaces) == {'r': [ACTOR, BUTTON]}

    def test_two_collections_do_not_share_their_result(self):
        first = _devices_by_room({'A': space('a', 'Room')})
        second = _devices_by_room({'B': space('b', 'Room')})

        assert first == {'a': []} and second == {'b': []}


class TestChosenRooms:
    ROOMS = {
        'a': {'id': 'a', 'type': 'Room', 'path': ['H', 'G', 'A'], 'ancestors': ('h', 'g')},
        'b': {'id': 'b', 'type': 'Room', 'path': ['H', 'G', 'B'], 'ancestors': ('h', 'g')},
        'c': {'id': 'c', 'type': 'Corridor', 'path': ['H', 'G', 'C'], 'ancestors': ('h', 'g')},
        'd': {'id': 'd', 'type': 'Room', 'path': ['H', 'U', 'D'], 'ancestors': ('h', 'u')},
        'g': {'id': 'g', 'type': 'Floor', 'path': ['H', 'G'], 'ancestors': ('h',)}}

    @staticmethod
    def ids(space_id):
        return [room['id'] for room in _chosen_rooms(copy.deepcopy(TestChosenRooms.ROOMS), space_id)]

    def test_without_a_space_every_room_is_chosen(self):
        assert self.ids(None) == ['a', 'b', 'd']

    def test_a_floor_chooses_the_rooms_below_it(self):
        assert self.ids('g') == ['a', 'b']

    def test_a_room_chooses_only_itself(self):
        assert self.ids('d') == ['d']

    def test_a_space_that_is_no_room_and_holds_none_chooses_nothing(self):
        assert self.ids('c') == []

    def test_the_rooms_are_sorted_by_path_and_then_identifier(self):
        rooms = {'z': {'id': 'z', 'type': 'Room', 'path': ['H', 'A'], 'ancestors': ()},
                 'y': {'id': 'y', 'type': 'Room', 'path': ['H', 'A'], 'ancestors': ()},
                 'x': {'id': 'x', 'type': 'Room', 'path': ['H', 'B'], 'ancestors': ()}}

        assert [room['id'] for room in _chosen_rooms(rooms, None)] == ['y', 'z', 'x']

    def test_an_unknown_space_is_refused(self):
        with refused(ValueError):
            _chosen_rooms(copy.deepcopy(self.ROOMS), 'nowhere')


class TestRoomBook:
    def test_every_room_is_listed_by_its_path(self):
        result = book()

        assert [room['name'] for room in result['rooms']] == ['Bathroom', 'Kitchen', 'Bedroom']
        assert [room['path'] for room in result['rooms']] == [
            ['House', 'Ground', 'Bathroom'], ['House', 'Ground', 'Kitchen'], ['House', 'Upper', 'Bedroom']]
        assert [room['id'] for room in result['rooms']] == ['R-2', KITCHEN, 'R-3']

    def test_the_book_can_be_limited_to_a_floor_a_room_or_the_building(self):
        assert [r['name'] for r in book(space_id=GROUND)['rooms']] == ['Bathroom', 'Kitchen']
        assert [r['name'] for r in book(space_id=KITCHEN)['rooms']] == ['Kitchen']
        assert [r['name'] for r in book(space_id='F-2')['rooms']] == ['Bedroom']
        assert len(book(space_id=HOUSE)['rooms']) == 3

    def test_an_unknown_space_is_refused(self):
        with refused(ValueError):
            book(space_id='R-99')

    def test_the_devices_of_a_room_are_listed_by_name_with_hardware_and_address(self):
        kitchen = room_named(book(), 'Kitchen')

        assert kitchen['devices'] == [
            {'id': ACTOR, 'name': 'Actor', 'hardware': 'Switch Actuator', 'address': '1.1.1'},
            {'id': BUTTON, 'name': 'Button', 'hardware': 'Push Button', 'address': '1.1.2'}]

    def test_the_devices_are_sorted_by_name_and_not_by_their_order_in_the_room(self):
        raw = project()
        raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'] = [ACTOR, BUTTON]
        raw['devices'][ACTOR]['name'], raw['devices'][BUTTON]['name'] = 'Zeta', 'Alpha'

        assert [d['name'] for d in room_named(book(raw), 'Kitchen')['devices']] == ['Alpha', 'Zeta']

    def test_a_device_without_hardware_has_an_empty_hardware(self):
        raw = project()
        del raw['devices'][ACTOR]['hardware_name']

        assert room_named(book(raw), 'Kitchen')['devices'][0]['hardware'] == ''

    def test_a_device_that_is_not_in_the_project_is_left_out(self):
        raw = project()
        raw['locations']['House']['spaces']['Upper']['spaces']['Bedroom']['devices'] = ['f' * 32]

        assert room_named(book(raw), 'Bedroom')['devices'] == []

    def test_a_room_without_devices_has_empty_lists(self):
        bedroom = room_named(book(), 'Bedroom')

        assert bedroom['devices'] == [] and bedroom['functions'] == [] and bedroom['rockers'] == []

    def test_the_functions_of_a_room_name_their_template_and_sorted_addresses(self):
        kitchen = room_named(book(), 'Kitchen')

        assert kitchen['functions'] == [{'id': FUNCTION, 'name': 'Ceiling light', 'template': SWITCH_NAME,
                                         'addresses': ['1/1/10', '1/1/11']}]

    def test_the_functions_of_another_room_are_not_listed(self):
        assert room_named(book(), 'Bathroom')['functions'] == []

    def test_the_functions_of_a_room_are_sorted_by_name(self):
        raw = project()
        second = copy.deepcopy(raw['function_units'][FUNCTION])
        second.update(id='a' * 32, name='Accent light', base=20)
        second['roles'] = {'switch': {'address': '1/1/20', 'objects': [], 'dpt': None, 'custom_address': False}}
        raw['function_units']['a' * 32] = second
        raw['group_addresses']['1/1/20'] = {'name': 'Accent', 'dpt': {'main': 1, 'sub': 1},
                                            'communication_object_ids': []}

        names = [f['name'] for f in room_named(book(raw), 'Kitchen')['functions']]

        assert names == ['Accent light', 'Ceiling light']

    def test_a_function_whose_template_is_unknown_is_named_by_its_template_id(self, monkeypatch):
        monkeypatch.setattr(module, 'templates', lambda: {})

        function = room_named(book(), 'Kitchen')['functions'][0]

        assert function['template'] == 'switch'

    def test_the_rockers_list_every_sending_object_with_its_address_function_and_receivers(self):
        rockers = room_named(book(), 'Kitchen')['rockers']

        assert rockers == [
            {'device': 'Actor', 'object': 'Channel A', 'address': '1/1/11', 'function': 'Ceiling light', 'targets': []},
            {'device': 'Button', 'object': 'Rocker 1', 'address': '1/1/10', 'function': 'Ceiling light',
             'targets': ['Actor, Channel A']}]

    def test_the_rockers_are_sorted_by_device_name_and_object_number(self):
        raw = project()
        extra = copy.deepcopy(raw['communication_objects'][BUTTON_SEND])
        extra.update(number=0, text='Rocker 0')
        raw['communication_objects'][f'{BUTTON}/O-0_R-1'] = extra
        raw['devices'][BUTTON]['communication_object_ids'].append(f'{BUTTON}/O-0_R-1')
        raw['group_addresses']['1/1/10']['communication_object_ids'].append(f'{BUTTON}/O-0_R-1')

        rockers = room_named(book(raw), 'Kitchen')['rockers']

        assert [(r['device'], r['object']) for r in rockers] == [
            ('Actor', 'Channel A'), ('Button', 'Rocker 0'), ('Button', 'Rocker 1')]

    def test_the_targets_are_the_receivers_without_the_sending_object_itself(self):
        raw = project()
        raw['communication_objects'][BUTTON_SEND]['flags']['write'] = True

        button = room_named(book(raw), 'Kitchen')['rockers'][1]

        assert button['targets'] == ['Actor, Channel A']

    def test_the_targets_are_sorted_and_free_of_duplicates(self):
        raw = project()
        for oid, device, text in ((f'{LONELY}/O-1_R-1', LONELY, 'Zed'), (f'{LONELY}/O-2_R-1', LONELY, 'Zed')):
            raw['communication_objects'][oid] = {**copy.deepcopy(raw['communication_objects'][ACTOR_SWITCH]),
                                                 'device_id': device, 'text': text, 'group_address_links': ['1/1/10']}
            raw['devices'][device]['communication_object_ids'].append(oid)
            raw['group_addresses']['1/1/10']['communication_object_ids'].append(oid)

        button = room_named(book(raw), 'Kitchen')['rockers'][1]

        assert button['targets'] == ['Actor, Channel A', 'Lonely, Zed']

    def test_a_rocker_on_an_address_the_project_does_not_define_has_no_targets(self):
        raw = project(function=False)
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = ['9/9/9']
        raw['group_addresses']['1/1/10']['communication_object_ids'].remove(BUTTON_SEND)

        button = room_named(book(raw), 'Kitchen')['rockers'][1]

        assert button['address'] == '9/9/9' and button['targets'] == []

    def test_a_project_without_a_function_table_has_a_room_book_and_a_function_list(self):
        raw = project(function=False)
        del raw['function_units']

        assert [room['functions'] for room in book(raw)['rooms']] == [[], [], []]
        assert function_list(model(raw)) == []

    def test_an_object_without_a_group_address_is_no_rocker(self):
        raw = project()
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = []
        raw['group_addresses']['1/1/10']['communication_object_ids'].remove(BUTTON_SEND)
        raw['function_units'][FUNCTION]['roles']['switch']['objects'].remove(BUTTON_SEND)

        assert [r['device'] for r in room_named(book(raw), 'Kitchen')['rockers']] == ['Actor']

    def test_an_object_that_only_receives_is_no_rocker(self):
        assert ACTOR_SWITCH not in [r.get('id') for r in room_named(book(), 'Kitchen')['rockers']]
        assert len(room_named(book(), 'Kitchen')['rockers']) == 2

    def test_the_function_of_a_rocker_follows_the_first_of_its_addresses_that_a_function_owns(self):
        raw = project()
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = ['9/9/9', '1/1/10']
        raw['group_addresses']['9/9/9'] = {'name': 'x', 'dpt': None, 'communication_object_ids': [BUTTON_SEND]}

        button = room_named(book(raw), 'Kitchen')['rockers'][1]

        assert button['address'] == '9/9/9' and button['function'] == 'Ceiling light'
        assert button['targets'] == []

    def test_a_rocker_without_a_function_has_an_empty_function(self):
        raw = project(function=False)

        assert [r['function'] for r in room_named(book(raw), 'Kitchen')['rockers']] == ['', '']

    def test_the_text_of_a_rocker_is_cleaned(self):
        raw = project()
        raw['communication_objects'][BUTTON_SEND]['text'] = 'Rocker {{ChNo}}:'

        assert room_named(book(raw), 'Kitchen')['rockers'][1]['object'] == 'Rocker'

    def test_only_the_devices_of_the_room_make_rockers(self):
        raw = project()
        raw['locations']['House']['spaces']['Ground']['spaces']['Kitchen']['devices'] = [ACTOR]

        assert [r['device'] for r in room_named(book(raw), 'Kitchen')['rockers']] == ['Actor']

    def test_a_room_book_changes_nothing_in_the_project(self):
        m = model()
        before = m.project_data()

        room_book(m, None)

        assert m.project_data() == before

    def test_the_longest_space_identifier_is_two_hundred_characters(self):
        assert MAX_SPACE_ID == 200 and SEPARATOR == ' \u203a '


class TestRoomBookRows:
    def test_a_room_gives_one_row_per_device_function_and_rocker(self):
        rows = room_book_rows(book(space_id=KITCHEN))

        assert [row['kind'] for row in rows] == [rows[0]['kind']] * 2 + [rows[2]['kind']] + [rows[3]['kind']] * 2
        assert len({row['kind'] for row in rows}) == 3
        assert all(translated(row['kind']) for row in rows)
        assert {row['room'] for row in rows} == {'House \u203a Ground \u203a Kitchen'}

    def test_a_device_row_names_the_device_with_hardware_and_address(self):
        rows = room_book_rows(book(space_id=KITCHEN))

        assert rows[0]['name'] == 'Actor' and rows[0]['detail'] == 'Switch Actuator \u00b7 1.1.1'
        assert set(rows[0]) == {'room', 'kind', 'name', 'detail'}

    def test_a_device_without_hardware_shows_only_its_address(self):
        raw = project()
        raw['devices'][ACTOR]['hardware_name'] = ''

        rows = room_book_rows(book(raw, KITCHEN))

        assert rows[0]['detail'] == '1.1.1'

    def test_a_function_row_names_the_template_and_all_addresses(self):
        rows = room_book_rows(book(space_id=KITCHEN))

        assert rows[2]['name'] == 'Ceiling light' and rows[2]['detail'] == f'{SWITCH_NAME} \u00b7 1/1/10, 1/1/11'

    def test_a_rocker_row_names_device_and_object_and_what_it_does(self):
        rows = room_book_rows(book(space_id=KITCHEN))

        actor, button = rows[3], rows[4]
        assert actor['name'] == 'Actor, Channel A' and button['name'] == 'Button, Rocker 1'
        sends, function, targets = button['detail'].split(' \u00b7 ')
        assert '1/1/10' in sends and function == 'Ceiling light' and targets == 'Actor, Channel A'
        sends, function = actor['detail'].split(' \u00b7 ')
        assert '1/1/11' in sends and function == 'Ceiling light'

    def test_the_receivers_of_a_rocker_are_joined_with_commas(self):
        raw = project()
        oid = f'{LONELY}/O-1_R-1'
        raw['communication_objects'][oid] = {**copy.deepcopy(raw['communication_objects'][ACTOR_SWITCH]),
                                             'device_id': LONELY, 'text': 'Zed', 'group_address_links': ['1/1/10']}
        raw['devices'][LONELY]['communication_object_ids'].append(oid)
        raw['group_addresses']['1/1/10']['communication_object_ids'].append(oid)

        rows = room_book_rows(book(raw, KITCHEN))

        button = next(row for row in rows if row['name'] == 'Button, Rocker 1')
        assert button['detail'].split(' \u00b7 ')[2] == 'Actor, Channel A, Lonely, Zed'

    def test_what_a_rocker_sends_on_has_a_german_text(self):
        with using_language('de'):
            rows = room_book_rows(book(space_id=KITCHEN))

        sends = rows[4]['detail'].split(' \u00b7 ')[0]
        assert sends == catalog('de')['sends on {address}'].format(address='1/1/10')

    def test_the_names_of_a_device_and_a_rocker_are_not_cut_at_their_letters(self):
        raw = project()
        raw['devices'][ACTOR]['hardware_name'] = 'XY'
        raw['devices'][BUTTON].update(name='Xbox')
        raw['communication_objects'][BUTTON_SEND]['text'] = 'Remote X'

        rows = room_book_rows(book(raw, KITCHEN))

        assert rows[0]['detail'] == 'XY \u00b7 1.1.1'
        assert 'Xbox, Remote X' in [row['name'] for row in rows]

    def test_a_rocker_without_function_and_targets_has_only_its_address(self):
        raw = project(function=False)
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = []
        raw['group_addresses']['1/1/10']['communication_object_ids'].remove(BUTTON_SEND)
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = ['1/1/11']
        raw['group_addresses']['1/1/11']['communication_object_ids'].append(BUTTON_SEND)
        raw['communication_objects'][ACTOR_STATUS]['flags']['transmit'] = False
        raw['communication_objects'][ACTOR_STATUS]['flags']['write'] = False

        rows = room_book_rows(book(raw, KITCHEN))
        button = next(row for row in rows if row['name'] == 'Button, Rocker 1')

        assert button['detail'].count(' \u00b7 ') == 0 and '1/1/11' in button['detail']

    def test_a_rocker_without_a_device_name_is_named_by_its_object(self):
        rows = room_book_rows({'rooms': [{'path': ['H'], 'devices': [], 'functions': [], 'rockers': [
            {'device': '', 'object': 'Rocker', 'address': '1/1/1', 'function': '', 'targets': []}]}]})

        assert rows[0]['name'] == 'Rocker'

    def test_a_rocker_without_an_object_is_named_by_its_device(self):
        rows = room_book_rows({'rooms': [{'path': ['H'], 'devices': [], 'functions': [], 'rockers': [
            {'device': 'Dev', 'object': '', 'address': '1/1/1', 'function': '', 'targets': []}]}]})

        assert rows[0]['name'] == 'Dev'

    def test_the_rows_of_all_rooms_follow_each_other_in_the_order_of_the_book(self):
        rows = room_book_rows(book())

        assert [row['room'].rsplit(' \u203a ', 1)[1] for row in rows if row['name'] == 'Lonely'] == ['Bathroom']
        assert rows[0]['room'].endswith('Bathroom')

    def test_a_book_without_rooms_gives_no_rows(self):
        assert room_book_rows({'rooms': []}) == []


class TestBillOfMaterials:
    def test_the_devices_are_counted_per_product(self):
        raw = project()
        raw['devices'][BUTTON].update(hardware_name='Switch Actuator')
        raw['devices'][LONELY].update(hardware_name='Weather Station', manufacturer_name='Acme', order_number='W1')

        rows = bill_of_materials(model(raw))

        assert rows == [
            {'manufacturer': 'Acme', 'hardware': 'Switch Actuator', 'order_number': 'A', 'count': 2,
             'devices': 'Actor, Button'},
            {'manufacturer': 'Acme', 'hardware': 'Weather Station', 'order_number': 'W1', 'count': 1,
             'devices': 'Lonely'}]

    def test_the_products_differ_by_manufacturer_hardware_and_order_number(self):
        raw = project()
        raw['devices'][BUTTON].update(hardware_name='Switch Actuator', order_number='B')
        raw['devices'][LONELY].update(hardware_name='Switch Actuator', manufacturer_name='Other')

        assert [row['count'] for row in bill_of_materials(model(raw))] == [1, 1, 1]

    def test_the_rows_are_sorted_without_regard_to_case_by_manufacturer_hardware_and_order_number(self):
        raw = project()
        raw['devices'][ACTOR].update(manufacturer_name='B corp', hardware_name='x', order_number='2')
        raw['devices'][BUTTON].update(manufacturer_name='a Corp', hardware_name='z', order_number='1')
        raw['devices'][LONELY].update(manufacturer_name='B corp', hardware_name='X', order_number='1')

        rows = bill_of_materials(model(raw))

        assert [(r['manufacturer'], r['hardware'], r['order_number']) for r in rows] == [
            ('a Corp', 'z', '1'), ('B corp', 'X', '1'), ('B corp', 'x', '2')]

    def test_the_device_names_of_a_row_are_sorted(self):
        raw = project()
        raw['devices'][ACTOR]['name'] = 'Zeta'
        raw['devices'][BUTTON].update(hardware_name='Switch Actuator', name='Alpha')

        assert bill_of_materials(model(raw))[0]['devices'] == 'Alpha, Zeta'

    def test_a_device_without_product_data_is_counted_under_empty_values(self):
        raw = project()
        for key in ('manufacturer_name', 'hardware_name', 'order_number'):
            del raw['devices'][LONELY][key]

        rows = bill_of_materials(model(raw))

        assert rows[0] == {'manufacturer': '', 'hardware': '', 'order_number': '', 'count': 1, 'devices': 'Lonely'}

    def test_a_project_without_devices_has_an_empty_bill(self):
        raw = house(function=False)
        raw['devices'], raw['communication_objects'], raw['group_addresses'] = {}, {}, {}
        raw['locations'] = {}

        assert bill_of_materials(model(raw)) == []


class TestTerminalPlan:
    def test_only_the_objects_of_actuators_are_listed(self):
        rows = terminal_plan(model())

        assert [(r['device'], r['object_number']) for r in rows] == [('Actor', 1), ('Actor', 2)]

    def test_a_row_has_device_address_room_object_texts_and_group_addresses(self):
        row = terminal_plan(model())[0]

        assert row == {'device': 'Actor', 'address': '1.1.1', 'room': 'Ground \u203a Kitchen', 'object_number': 1,
                       'channel': 'Channel A', 'function_text': 'Switch', 'group_addresses': '1/1/10'}

    def test_the_texts_are_cleaned_and_the_addresses_joined(self):
        raw = project()
        raw['communication_objects'][ACTOR_SWITCH].update(text='Channel {{ChNo}}:', function_text='Switch {{0}}: ',
                                                          group_address_links=['1/1/10', '1/1/11'])
        raw['group_addresses']['1/1/11']['communication_object_ids'].append(ACTOR_SWITCH)
        raw['function_units'] = {}

        row = terminal_plan(model(raw))[0]

        assert row['channel'] == 'Channel' and row['function_text'] == 'Switch'
        assert row['group_addresses'] == '1/1/10, 1/1/11'

    def test_an_actuator_outside_every_room_has_an_empty_room(self):
        raw = project(function=False)
        raw['locations'] = {}

        assert {row['room'] for row in terminal_plan(model(raw))} == {''}

    def test_the_rows_are_sorted_by_device_name_without_case_then_device_and_number(self):
        raw = project(function=False)
        raw['devices'][BUTTON]['hardware_name'] = 'Dimmer'
        raw['devices'][BUTTON]['name'] = 'actor'
        raw['devices'][ACTOR]['name'] = 'Zoo'
        raw['communication_objects'][ACTOR_STATUS]['number'] = 0

        rows = terminal_plan(model(raw))

        assert [(r['device'], r['object_number']) for r in rows] == [('actor', 1), ('Zoo', 0), ('Zoo', 1)]

    def test_two_devices_with_the_same_name_are_sorted_by_their_identifier(self):
        raw = project(function=False)
        raw['devices'][BUTTON].update(hardware_name='Dimmer', name='Actor')

        rows = terminal_plan(model(raw))

        assert [r['address'] for r in rows] == ['1.1.1', '1.1.1', '1.1.2']


class TestButtonList:
    def test_only_the_sending_objects_of_other_devices_with_an_address_are_listed(self):
        rows = button_list(model())

        assert rows == [{'device': 'Button', 'address': '1.1.2', 'room': 'Ground \u203a Kitchen', 'object_number': 1,
                         'button': 'Rocker 1', 'function': 'Ceiling light', 'group_addresses': '1/1/10'}]

    def test_an_actuator_is_left_out_even_when_its_object_sends(self):
        assert 'Actor' not in {row['device'] for row in button_list(model())}

    def test_an_object_that_does_not_send_is_left_out(self):
        raw = project(function=False)
        raw['communication_objects'][BUTTON_SEND]['flags']['transmit'] = False

        assert button_list(model(raw)) == []

    def test_an_object_without_a_group_address_is_left_out(self):
        raw = project(function=False)
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = []
        raw['group_addresses']['1/1/10']['communication_object_ids'].remove(BUTTON_SEND)

        assert button_list(model(raw)) == []

    def test_the_text_is_cleaned_and_a_button_without_a_function_has_an_empty_one(self):
        raw = project(function=False)
        raw['communication_objects'][BUTTON_SEND]['text'] = 'Rocker {{ChNo}}: '

        row = button_list(model(raw))[0]

        assert row['button'] == 'Rocker' and row['function'] == ''

    def test_the_function_follows_the_first_address_that_a_function_owns(self):
        raw = project()
        raw['communication_objects'][BUTTON_SEND]['group_address_links'] = ['9/9/9', '1/1/10']
        raw['group_addresses']['9/9/9'] = {'name': 'x', 'dpt': None, 'communication_object_ids': [BUTTON_SEND]}

        row = button_list(model(raw))[0]

        assert row['function'] == 'Ceiling light' and row['group_addresses'] == '9/9/9, 1/1/10'

    def test_the_rows_are_sorted_by_device_name_without_case_and_number(self):
        raw = project(function=False)
        for number, name in ((2, 'b'), (3, 'A')):
            oid = f'{LONELY}/O-{number}_R-1'
            raw['communication_objects'][oid] = {**copy.deepcopy(raw['communication_objects'][BUTTON_SEND]),
                                                 'device_id': LONELY, 'number': number, 'text': name,
                                                 'group_address_links': ['1/1/10']}
            raw['devices'][LONELY]['communication_object_ids'].append(oid)
            raw['group_addresses']['1/1/10']['communication_object_ids'].append(oid)
        raw['devices'][LONELY]['name'] = 'a-first'

        rows = button_list(model(raw))

        assert [(r['device'], r['object_number']) for r in rows] == [('a-first', 2), ('a-first', 3), ('Button', 1)]


class TestFunctionList:
    def test_a_function_has_kind_room_trade_addresses_and_devices(self):
        rows = function_list(model())

        assert rows == [{'function': 'Ceiling light', 'kind': SWITCH_NAME, 'room': 'House \u203a Ground \u203a Kitchen',
                         'trade': '1 \u00b7 Lighting',
                         'addresses': f'{templates()["switch"].roles[0].label}: 1/1/10; '
                                      f'{templates()["switch"].roles[1].label}: 1/1/11',
                         'devices': 'Actor; Button'}]

    def test_the_devices_are_sorted_and_free_of_duplicates(self):
        raw = project()
        raw['devices'][ACTOR]['name'] = 'Zeta'
        raw['devices'][BUTTON]['name'] = 'Alpha'

        assert function_list(model(raw))[0]['devices'] == 'Alpha; Zeta'

    def test_a_function_without_devices_says_so(self):
        raw = project()
        unit = raw['function_units'][FUNCTION]
        unit['roles'] = {'switch': {'address': '1/1/10', 'objects': [], 'dpt': None, 'custom_address': False}}
        for oid in (ACTOR_SWITCH, BUTTON_SEND):
            raw['communication_objects'][oid]['group_address_links'] = []
        raw['group_addresses'] = {'1/1/10': {'name': 'x', 'dpt': {'main': 1, 'sub': 1}, 'communication_object_ids': []}}
        raw['communication_objects'][ACTOR_STATUS]['group_address_links'] = []

        row = function_list(model(raw))[0]

        assert translated(row['devices']) and ';' not in row['devices']
        assert row['devices'] != 'Actor'

    def test_a_cross_area_function_has_no_room(self):
        raw = project()
        raw['function_units'][FUNCTION].update(scope='central', area_id=None, room_id=None)
        for role, address in (('switch', '1/7/10'), ('switch_status', '1/7/11')):
            raw['function_units'][FUNCTION]['roles'][role]['address'] = address
        for old, new in (('1/1/10', '1/7/10'), ('1/1/11', '1/7/11')):
            raw['group_addresses'][new] = raw['group_addresses'].pop(old)
        for obj in raw['communication_objects'].values():
            obj['group_address_links'] = [a.replace('1/1/', '1/7/') for a in obj['group_address_links']]
        raw['addressing']['areas'] = {}

        row = function_list(model(raw))[0]

        assert translated(row['room']) and row['room'].source == 'Cross-area'

    def test_the_name_of_a_trade_is_not_cut_at_its_letters(self):
        from knxplain.projects.function_groups import default_function_groups
        raw = project()
        groups = default_function_groups()
        next(g for g in groups.values() if g['main_group'] == 1)['name'] = 'Lamps X'
        raw['function_groups'] = groups

        assert function_list(model(raw))[0]['trade'] == '1 \u00b7 Lamps X'

    def test_a_trade_without_a_name_shows_only_its_number(self):
        raw = project()
        raw['function_groups'] = {}

        assert function_list(model(raw))[0]['trade'] == '1'

    def test_the_trade_takes_the_name_of_its_function_group(self):
        from knxplain.projects.function_groups import default_function_groups
        raw = project()
        groups = default_function_groups()
        next(g for g in groups.values() if g['main_group'] == 1)['name'] = 'Lamps'
        raw['function_groups'] = groups

        assert function_list(model(raw))[0]['trade'] == '1 \u00b7 Lamps'

    def test_a_role_is_named_by_its_label_or_else_by_its_identifier(self, monkeypatch):
        monkeypatch.setattr(module, 'templates', lambda: {})

        row = function_list(model())[0]

        assert row['kind'] == 'switch'
        assert row['addresses'] == 'switch: 1/1/10; switch_status: 1/1/11'

    def test_the_rows_are_sorted_by_name_without_case_and_then_by_identifier(self):
        raw = project()
        for identifier, name, base in (('b' * 32, 'ceiling light', 20), ('a' * 32, 'Ceiling Light', 30),
                                       ('c' * 32, 'Accent', 40)):
            unit = copy.deepcopy(raw['function_units'][FUNCTION])
            unit.update(id=identifier, name=name, base=base)
            unit['roles'] = {'switch': {'address': f'1/1/{base}', 'objects': [], 'dpt': None, 'custom_address': False}}
            raw['function_units'][identifier] = unit
            raw['group_addresses'][f'1/1/{base}'] = {'name': name, 'dpt': {'main': 1, 'sub': 1},
                                                      'communication_object_ids': []}

        rows = function_list(model(raw))

        assert [r['function'] for r in rows] == ['Accent', 'Ceiling light', 'Ceiling Light', 'ceiling light']

    def test_a_project_without_functions_has_no_rows(self):
        assert function_list(model(project(function=False))) == []


class TestRowHelpers:
    def test_a_function_row_without_a_template_is_named_by_its_template_id_or_by_nothing(self):
        unit = {'id': 'u', 'name': 'N', 'template_id': 'ghost', 'roles': {'a': {'address': '1/1/2'},
                                                                          'b': {'address': '1/1/1'}}}

        assert _function_row(unit) == {'id': 'u', 'name': 'N', 'template': 'ghost', 'addresses': ['1/1/1', '1/1/2']}
        assert _function_row({'id': 'u', 'name': 'N'}) == {'id': 'u', 'name': 'N', 'template': '', 'addresses': []}

    def test_a_role_is_named_by_its_label_and_an_unknown_role_by_its_identifier(self):
        unit = {'template_id': 'switch'}

        assert _role_label(unit, 'switch') == templates()['switch'].roles[0].label
        assert _role_label(unit, 'ghost') == 'ghost'
        assert _role_label({'template_id': 'nothing'}, 'switch') == 'switch'
        assert _role_label({}, 'switch') == 'switch'

    def test_a_project_without_rooms_has_no_device_rooms(self):
        assert _device_rooms({}) == {}


class TestDeviceRooms:
    def test_every_device_gets_the_path_of_its_room(self):
        spaces = model().project_data()

        assert _device_rooms(spaces) == {ACTOR: 'House \u203a Ground \u203a Kitchen',
                                         BUTTON: 'House \u203a Ground \u203a Kitchen',
                                         LONELY: 'House \u203a Ground \u203a Bathroom'}

    def test_a_device_in_a_building_gets_the_path_of_the_building(self):
        raw = project()
        raw['locations']['House']['devices'] = [LONELY]
        raw['locations']['House']['spaces']['Ground']['spaces']['Bathroom']['devices'] = []

        assert _device_rooms(raw)[LONELY] == 'House'

    def test_a_space_without_an_identifier_gives_its_devices_no_room(self):
        raw = {'locations': {'X': {'devices': [ACTOR], 'spaces': {}}}}

        assert _device_rooms(raw) == {}


class TestHandover:
    FACTS = {ACTOR: {'reading': '2026-05-04T10:20:30+00:00', 'plans': 2, 'configuration_draft': True},
             BUTTON: {'reading': None, 'plans': 0, 'configuration_draft': False}}

    def facts(self):
        return copy.deepcopy(self.FACTS)

    def test_a_device_has_address_room_serial_reading_plans_and_draft(self):
        raw = project()
        raw['devices'][ACTOR]['knx_serial_number'] = '0083:0000AB12'

        row = handover(model(raw), self.facts())[0]

        assert row['device'] == 'Actor' and row['address'] == '1.1.1'
        assert row['room'] == 'House \u203a Ground \u203a Kitchen'
        assert row['reading'] == '2026-05-04' and row['plans'] == 2
        assert set(row) == {'device', 'address', 'room', 'serial', 'reading', 'plans', 'configuration_draft'}

    def test_the_words_of_the_report_are_translated_and_told_apart(self):
        raw = project()
        raw['devices'][ACTOR]['knx_serial_number'] = '0083:0000AB12'

        actor, button, lonely = handover(model(raw), self.facts())

        assert lonely['serial'].source == button['serial'].source
        words = {actor['serial'].source, button['serial'].source, button['reading'].source,
                 actor['configuration_draft'].source, button['configuration_draft'].source}
        assert len(words) == 5
        assert all(translated(text) for text in (actor['serial'], button['serial'], button['reading'],
                                                 actor['configuration_draft'], button['configuration_draft']))

    def test_without_facts_everything_about_the_readings_is_unknown(self):
        rows = handover(model())

        assert all(translated(row['reading']) and translated(row['configuration_draft']) for row in rows)
        assert {row['reading'].source for row in rows} == {rows[0]['reading'].source}
        assert rows[0]['reading'].source == rows[0]['configuration_draft'].source
        assert {row['plans'] for row in rows} == {0}

    def test_no_facts_differ_from_empty_facts(self):
        none, empty = handover(model()), handover(model(), {})

        assert none[0]['reading'].source != empty[0]['reading'].source
        assert empty[0]['configuration_draft'].source != none[0]['configuration_draft'].source
        assert empty[0]['configuration_draft'].source != 'unknown'

    def test_a_device_without_facts_among_others_has_no_reading_and_no_draft(self):
        known = {'reading': '2026-05-04T10:20:30+00:00', 'plans': 1, 'configuration_draft': True}
        rows = handover(model(), {ACTOR: known})
        actor, button, lonely = rows

        assert actor['reading'] == '2026-05-04'
        assert button['reading'].source == lonely['reading'].source == 'none'
        assert button['plans'] == 0 and button['configuration_draft'].source == 'no'

    def test_the_reading_is_the_date_part_of_the_time(self):
        facts = {ACTOR: {'reading': '2026-05-04T10:20:30+00:00'}}

        assert handover(model(), facts)[0]['reading'] == '2026-05-04'

    def test_an_empty_reading_counts_as_none(self):
        facts = {ACTOR: {'reading': ''}}

        assert handover(model(), facts)[0]['reading'].source == 'none'

    def test_the_plans_are_a_whole_number(self):
        facts = {ACTOR: {'plans': '3'}, BUTTON: {'plans': 2.0}}

        rows = handover(model(), facts)

        assert [row['plans'] for row in rows] == [3, 2, 0]
        assert all(type(row['plans']) is int for row in rows)

    def test_the_serial_number_is_known_when_the_device_has_one(self):
        raw = project()
        raw['devices'][ACTOR]['knx_serial_number'] = '0083:0000AB12'
        raw['devices'][BUTTON]['knx_serial_number'] = ''

        actor, button, lonely = handover(model(raw))

        assert actor['serial'].source == 'known'
        assert button['serial'].source == 'missing' and lonely['serial'].source == 'missing'

    def test_the_rows_are_sorted_by_device_name_without_case_and_then_by_identifier(self):
        raw = project()
        raw['devices'][ACTOR]['name'] = 'zeta'
        raw['devices'][BUTTON]['name'] = 'Alpha'
        raw['devices'][LONELY]['name'] = 'ALPHA'

        assert [row['device'] for row in handover(model(raw))] == ['Alpha', 'ALPHA', 'zeta']
        assert [row['address'] for row in handover(model(raw))] == ['1.1.2', '1.1.3', '1.1.1']

    def test_a_device_outside_every_room_has_an_empty_room(self):
        rows = handover(model(project()))

        assert [row['room'] for row in rows if row['device'] == 'Lonely'] == ['House \u203a Ground \u203a Bathroom']
        raw = project(function=False)
        raw['locations'] = {}
        assert {row['room'] for row in handover(model(raw))} == {''}

    def test_the_draft_is_told_by_a_yes_or_a_no(self):
        facts = {ACTOR: {'configuration_draft': True}, BUTTON: {'configuration_draft': 0}}

        actor, button, _ = handover(model(), facts)

        assert actor['configuration_draft'].source == 'yes' and button['configuration_draft'].source == 'no'


class TestAddressList:
    def test_every_address_has_name_type_groups_function_senders_and_receivers(self):
        rows = address_list(model())

        assert rows[0] == {'address': '1/1/10', 'name': 'Ceiling light on/off', 'dpt': '1.001',
                           'main_group': 'Lighting', 'middle_group': 'Ground floor', 'function': 'Ceiling light',
                           'senders': 'Button, Rocker 1', 'receivers': 'Actor, Channel A'}
        assert rows[1]['senders'] == 'Actor, Channel A' and rows[1]['receivers'] == ''

    def test_the_addresses_sort_by_number(self):
        raw = project(function=False)
        for address in ('1/1/9', '1/10/1', '1/2/1'):
            raw['group_addresses'][address] = {'name': address, 'dpt': None, 'communication_object_ids': []}

        assert [row['address'] for row in address_list(model(raw))] == ['1/1/9', '1/1/10', '1/1/11', '1/2/1', '1/10/1']

    def test_an_address_without_a_type_or_a_function_has_empty_cells(self):
        raw = project(function=False)
        raw['group_addresses']['9/9/9'] = {'name': 'x', 'communication_object_ids': []}

        row = address_list(model(raw))[-1]

        assert row['dpt'] == '' and row['function'] == '' and row['senders'] == '' and row['receivers'] == ''
        assert (row['main_group'], row['middle_group']) == ('9', '9/9')

    def test_the_senders_and_receivers_are_sorted_and_joined_with_semicolons(self):
        raw = project(function=False)
        for oid, device, text in ((f'{LONELY}/O-1_R-1', LONELY, 'Zed'), (f'{LONELY}/O-2_R-1', LONELY, 'Yak')):
            raw['communication_objects'][oid] = {**copy.deepcopy(raw['communication_objects'][ACTOR_SWITCH]),
                                                 'device_id': device, 'text': text, 'group_address_links': ['1/1/10']}
            raw['devices'][device]['communication_object_ids'].append(oid)
            raw['group_addresses']['1/1/10']['communication_object_ids'].append(oid)

        assert address_list(model(raw))[0]['receivers'] == 'Actor, Channel A; Lonely, Yak; Lonely, Zed'

    def test_several_senders_are_joined_with_semicolons_too(self):
        raw = project(function=False)
        for oid, text in ((f'{LONELY}/O-1_R-1', 'Zed'), (f'{LONELY}/O-2_R-1', 'Yak')):
            raw['communication_objects'][oid] = {**copy.deepcopy(raw['communication_objects'][BUTTON_SEND]),
                                                 'device_id': LONELY, 'text': text, 'group_address_links': ['1/1/10']}
            raw['devices'][LONELY]['communication_object_ids'].append(oid)
            raw['group_addresses']['1/1/10']['communication_object_ids'].append(oid)

        assert address_list(model(raw))[0]['senders'] == 'Button, Rocker 1; Lonely, Yak; Lonely, Zed'


class TestDocuments:
    def test_the_documents_come_in_the_agreed_order(self):
        assert list(documents()) == ORDER

    @pytest.mark.parametrize(('name', 'file'), [
        ('room-book', 'raumbuch'), ('function-list', 'funktionsliste'), ('button-list', 'tasterliste'),
        ('terminal-plan', 'klemmenplan'), ('address-list', 'adressliste'), ('bill-of-materials', 'stueckliste'),
        ('handover', 'uebergabeprotokoll')])
    def test_every_document_has_its_download_file_name(self, name, file):
        assert documents()[name]['file'] == file

    @pytest.mark.parametrize('name', ORDER)
    def test_the_title_and_every_column_label_are_translated(self, name):
        entry = documents()[name]

        assert translated(entry['title'])
        assert entry['columns'] and all(translated(column['label']) for column in entry['columns'])

    @pytest.mark.parametrize(('name', 'keys'), [
        ('room-book', ['room', 'kind', 'name', 'detail']),
        ('function-list', ['function', 'kind', 'room', 'trade', 'addresses', 'devices']),
        ('button-list', ['device', 'address', 'room', 'object_number', 'button', 'function', 'group_addresses']),
        ('terminal-plan', ['device', 'address', 'room', 'object_number', 'channel', 'function_text',
                           'group_addresses']),
        ('address-list', ['address', 'name', 'dpt', 'main_group', 'middle_group', 'function', 'senders', 'receivers']),
        ('bill-of-materials', ['manufacturer', 'hardware', 'order_number', 'count', 'devices']),
        ('handover', ['device', 'address', 'room', 'serial', 'reading', 'plans', 'configuration_draft'])])
    def test_the_columns_are_the_keys_of_the_rows_in_their_order(self, name, keys):
        assert [column['key'] for column in documents()[name]['columns']] == keys

    def test_each_row_of_a_document_has_a_value_for_every_column(self):
        facts = {ACTOR: {'reading': None, 'plans': 0, 'configuration_draft': False}}
        for name in ORDER[1:]:
            document = build_document(name, model(), as_of=AS_OF, version='v', project_name='p', facts=facts)
            keys = {column['key'] for column in document['columns']}
            assert document['rows'] and all(set(row) == keys for row in document['rows']), name

    def test_only_the_handover_report_takes_facts(self):
        flagged = [name for name, entry in documents().items() if entry.get('facts')]

        assert flagged == ['handover']

    def test_every_document_but_the_room_book_has_a_builder(self):
        builders = {name: entry.get('build') for name, entry in documents().items()}

        assert builders['room-book'] is None and all(builders[name] for name in ORDER[1:])

    def test_two_calls_give_independent_dictionaries(self):
        documents()['room-book']['title'] = 'changed'

        assert documents()['room-book']['title'] != 'changed'


class TestBuildDocument:
    def test_a_document_carries_what_the_printed_page_shows(self):
        document = build_document('address-list', model(), as_of=AS_OF, version='Change 7', project_name='House')

        assert document['name'] == 'address-list' and document['project_name'] == 'House'
        assert document['project_version'] == 'Change 7' and document['as_of'] == AS_OF
        assert document['title'] == documents()['address-list']['title']
        assert document['columns'] == documents()['address-list']['columns']
        assert document['rows'] == address_list(model())

    def test_the_room_book_has_rooms_and_no_rows(self):
        document = build_document('room-book', model(), as_of=AS_OF, version='v', project_name='p')

        assert 'rooms' in document and 'rows' not in document and 'columns' not in document
        assert [room['name'] for room in document['rooms']] == ['Bathroom', 'Kitchen', 'Bedroom']

    def test_the_room_book_can_be_limited_to_a_space(self):
        document = build_document('room-book', model(), as_of=AS_OF, version='v', project_name='p', space_id=GROUND)

        assert [room['name'] for room in document['rooms']] == ['Bathroom', 'Kitchen']

    def test_an_unknown_space_is_refused(self):
        with refused(ValueError):
            build_document('room-book', model(), as_of=AS_OF, version='v', project_name='p', space_id='R-99')

    def test_the_other_documents_ignore_the_space(self):
        document = build_document('address-list', model(), as_of=AS_OF, version='v', project_name='p', space_id='R-99')

        assert len(document['rows']) == 2

    def test_an_unknown_document_is_a_key_error(self):
        with pytest.raises(KeyError):
            build_document('nothing', model(), as_of=AS_OF, version='v', project_name='p')

    def test_the_handover_report_gets_the_facts(self):
        facts = {ACTOR: {'reading': '2026-05-04T10:20:30+00:00', 'plans': 4}}

        document = build_document('handover', model(), as_of=AS_OF, version='v', project_name='p', facts=facts)

        assert document['rows'][0]['reading'] == '2026-05-04' and document['rows'][0]['plans'] == 4

    def test_the_other_documents_get_no_facts(self):
        for name in ('function-list', 'button-list', 'terminal-plan', 'address-list', 'bill-of-materials'):
            document = build_document(name, model(), as_of=AS_OF, version='v', project_name='p', facts={ACTOR: {}})

            assert 'rows' in document

    def test_the_handover_report_without_facts_does_not_know_them(self):
        document = build_document('handover', model(), as_of=AS_OF, version='v', project_name='p')

        assert document['rows'][0]['reading'].source == 'unknown'

    def test_the_options_can_only_be_given_by_name(self):
        with pytest.raises(TypeError):
            build_document('address-list', model(), AS_OF, 'v', 'p')


class TestDocumentRows:
    def test_the_rows_and_columns_of_a_table_are_those_of_the_document(self):
        document = build_document('bill-of-materials', model(), as_of=AS_OF, version='v', project_name='p')

        rows, columns = document_rows(document)

        assert rows is document['rows'] and columns is document['columns']

    def test_the_room_book_is_flattened_with_its_own_columns(self):
        document = build_document('room-book', model(), as_of=AS_OF, version='v', project_name='p', space_id=KITCHEN)

        rows, columns = document_rows(document)

        assert rows == room_book_rows(room_book(model(), KITCHEN))
        assert [column['key'] for column in columns] == ['room', 'kind', 'name', 'detail']


class TestCell:
    @pytest.mark.parametrize(('value', 'text'), [
        ('plain', 'plain'), (None, ''), (0, '0'), (5, '5'), (-5, '-5'), (-1.5, '-1.5'), (False, 'False'),
        ([], ''), (['a', 'b'], 'a, b'), (('a', 1), 'a, 1'), ([None], 'None'), ('', ''),
        ('1.2.3', '1.2.3'), ('a=b', 'a=b'), ('1/1/10', '1/1/10')], ids=safe_id)
    def test_a_value_becomes_plain_text(self, value, text):
        assert _cell(value) == text

    @pytest.mark.parametrize(('value', 'text'), [
        ('x;y', '"x;y"'), ('say "hi"', '"say ""hi"""'), ('two\nlines', '"two\nlines"'), ('a\rb', '"a\rb"'),
        ('"', '""""'), (';', '";"'), ('a;b;c', '"a;b;c"'), ('"a"', '"""a"""'), ('a,b', 'a,b')], ids=safe_id)
    def test_a_delimiter_a_quote_or_a_line_break_makes_the_cell_quoted(self, value, text):
        assert _cell(value) == text

    @pytest.mark.parametrize(('value', 'text'), [
        ('=1+1', "'=1+1"), ('+49 1', "'+49 1"), ('-abc', "'-abc"), ('@SUM(A1)', "'@SUM(A1)"), ('\tx', "'\tx"),
        ('-', "'-"), ('=', "'="), ('+', "'+"), ('@', "'@"), ('-5x', "'-5x"), ('--5', "'--5"), ('-5.', "'-5."),
        ('-.5', "'-.5"), ('5-', '5-'), (' =1', ' =1')], ids=safe_id)
    def test_a_formula_gets_an_apostrophe(self, value, text):
        assert _cell(value) == text

    @pytest.mark.parametrize('number', ['-5', '-12', '-5,5', '-5.25', '5', '5,5', '0', '-0'])
    def test_a_number_keeps_its_sign_and_gets_no_apostrophe(self, number):
        assert _cell(number) == number

    def test_a_capital_x_is_no_reason_for_quotes(self):
        assert _cell('XX') == 'XX' and _cell('MAX') == 'MAX'

    def test_a_formula_that_needs_quotes_gets_both(self):
        assert _cell('=a;b') == "\"'=a;b\""
        assert _cell('\r=x') == "\"'\r=x\""
        assert _cell('@a"b') == "\"'@a\"\"b\""

    def test_a_list_is_joined_before_it_is_checked(self):
        assert _cell(['=1', '2']) == "'=1, 2"
        assert _cell(['a;b']) == '"a;b"'
        assert _cell(['-5']) == '-5'


class TestToCsv:
    ROWS = (({'a': 'x;y', 'b': 'say "hi"', 'c': 'two\nlines'}), ({'a': '=1+1', 'b': '+49', 'c': '-5'}),
            ({'a': '12,5', 'b': 3, 'c': None}))

    def rows(self):
        return copy.deepcopy(list(self.ROWS))

    def test_the_header_holds_the_labels_and_the_rows_follow_with_crlf(self):
        text = to_csv(self.rows(), ['a', 'b', 'c'], {'a': 'Column A', 'b': 'B', 'c': 'C'})

        assert text == ('Column A;B;C\r\n"x;y";"say ""hi""";"two\nlines"\r\n'
                        "'=1+1;'+49;-5\r\n12,5;3;\r\n")

    def test_without_labels_the_header_holds_the_keys(self):
        assert to_csv([], ['a', 'b']) == 'a;b\r\n'
        assert to_csv([{'a': 1}], ['a', 'b']) == 'a;b\r\n1;\r\n'

    def test_a_label_that_is_missing_is_replaced_by_its_key(self):
        assert to_csv([], ['a', 'b'], {'a': 'Column A'}) == 'Column A;b\r\n'

    def test_the_labels_are_quoted_and_checked_like_cells(self):
        assert to_csv([], ['a', 'b'], {'a': 'x;y', 'b': '=sum'}) == "\"x;y\";'=sum\r\n"

    def test_only_the_listed_columns_are_written_in_their_order(self):
        assert to_csv([{'a': 1, 'b': 2, 'c': 3}], ['c', 'a']) == 'c;a\r\n3;1\r\n'

    def test_a_list_cell_is_joined_with_commas(self):
        assert to_csv([{'a': ['x', 'y']}], ['a']) == 'a\r\nx, y\r\n'

    def test_the_text_always_ends_with_a_line_break(self):
        assert to_csv([], []) == '\r\n'
        assert to_csv([{'a': 1}], ['a']).endswith('1\r\n')

    def test_the_rows_are_not_changed(self):
        rows = self.rows()

        to_csv(rows, ['a', 'b', 'c'])

        assert rows == self.rows()


class TestDocumentCsv:
    def test_the_download_is_utf_8_with_a_byte_order_mark(self):
        document = build_document('bill-of-materials', model(), as_of=AS_OF, version='v', project_name='p')

        data = document_csv(document)

        assert data.startswith(b'\xef\xbb\xbf') and data.count(b'\xef\xbb\xbf') == 1
        text = data.decode('utf-8-sig')
        assert text.endswith('\r\n') and 'Acme' in text

    def test_the_header_holds_the_labels_of_the_columns(self):
        document = build_document('bill-of-materials', model(), as_of=AS_OF, version='v', project_name='p')

        first = document_csv(document).decode('utf-8-sig').split('\r\n')[0]

        assert first.split(';') == [str(column['label']) for column in document['columns']]

    def test_the_room_book_is_written_as_flat_rows(self):
        document = build_document('room-book', model(), as_of=AS_OF, version='v', project_name='p', space_id=KITCHEN)

        lines = document_csv(document).decode('utf-8-sig').split('\r\n')

        assert len(lines) == 1 + len(room_book_rows(document)) + 1
        assert 'House \u203a Ground \u203a Kitchen;' in lines[1]

    def test_a_umlaut_is_encoded_in_utf_8(self):
        raw = project()
        raw['devices'][ACTOR]['name'] = 'K\u00fcche'

        data = document_csv(build_document('terminal-plan', model(raw), as_of=AS_OF, version='v', project_name='p'))

        assert 'K\u00fcche'.encode('utf-8') in data


class TestArchive:
    def archive(self, **options):
        data = documents_archive(model(), as_of=options.pop('as_of', AS_OF), version='Change 7', project_name='House',
                                 **options)
        return zipfile.ZipFile(io.BytesIO(data))

    def test_the_archive_holds_every_document_as_csv_and_the_state(self):
        names = self.archive().namelist()

        assert names == ['knxplain-raumbuch.csv', 'knxplain-funktionsliste.csv', 'knxplain-tasterliste.csv',
                         'knxplain-klemmenplan.csv', 'knxplain-adressliste.csv', 'knxplain-stueckliste.csv',
                         'knxplain-uebergabeprotokoll.csv', 'stand.txt']

    def test_each_csv_is_the_download_of_its_document(self):
        archive = self.archive()

        for name, entry in documents().items():
            document = build_document(name, model(), as_of=AS_OF, version='Change 7', project_name='House')
            assert archive.read(f'knxplain-{entry["file"]}.csv') == document_csv(document)

    def test_the_room_book_covers_the_whole_project(self):
        text = self.archive().read('knxplain-raumbuch.csv').decode('utf-8-sig')

        assert 'Bathroom' in text and 'Kitchen' in text
        assert 'Bedroom' not in text  # a room without devices, functions and rockers has no row

    def test_the_state_file_names_project_version_and_time(self):
        text = self.archive().read('stand.txt').decode('utf-8')

        assert text.split('\r\n') == ['Project: House', 'Project version: Change 7',
                                      f'Version of the project file: {AS_OF}', '']

    def test_the_state_file_has_german_texts_in_german(self):
        with using_language('de'):
            text = self.archive().read('stand.txt').decode('utf-8')

        german = catalog('de')
        assert text.split('\r\n') == [
            german['Project: {name}'].format(name='House'),
            german['Project version: {version}'].format(version='Change 7'),
            german['Version of the project file: {time}'].format(time=AS_OF), '']

    def test_the_facts_reach_the_handover_report(self):
        facts = {ACTOR: {'reading': '2026-05-04T10:20:30+00:00', 'plans': 9}}

        text = self.archive(facts=facts).read('knxplain-uebergabeprotokoll.csv').decode('utf-8-sig')

        assert '2026-05-04' in text and ';9;' in text

    def test_every_entry_carries_the_time_of_the_project_file_and_is_compressed(self):
        for info in self.archive().infolist():
            assert info.date_time == (2026, 11, 18, 10, 0, 2)
            assert info.compress_type == zipfile.ZIP_DEFLATED

    def test_the_same_project_gives_the_same_bytes(self):
        first = documents_archive(model(), as_of=AS_OF, version='v', project_name='p')
        second = documents_archive(model(), as_of=AS_OF, version='v', project_name='p')

        assert first == second

    def test_the_archive_is_a_valid_zip(self):
        assert self.archive().testzip() is None


class TestEntry:
    def test_the_entry_has_its_name_and_the_time_of_the_file(self):
        info = _entry('a.csv', '2026-11-18T10:00:02+00:00')

        assert info.filename == 'a.csv' and info.date_time == (2026, 11, 18, 10, 0, 2)
        assert info.compress_type == zipfile.ZIP_DEFLATED

    @pytest.mark.parametrize(('stamp', 'date_time'), [
        ('1979-05-06T07:08:10', (1980, 5, 6, 7, 8, 10)), ('1980-01-02T03:04:06', (1980, 1, 2, 3, 4, 6)),
        ('2099-12-31T23:59:58', (2099, 12, 31, 23, 59, 58)), ('2026-01-01T00:00:00', (2026, 1, 1, 0, 0, 0))],
        ids=safe_id)
    def test_a_year_before_1980_is_raised_to_1980(self, stamp, date_time):
        assert _entry('a', stamp).date_time == date_time

    def test_a_time_that_is_no_date_is_refused(self):
        with pytest.raises(ValueError):
            _entry('a', 'yesterday')
