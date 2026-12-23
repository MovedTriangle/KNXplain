"""Taking a device over into the project data: new devices, replaced devices, identity devices and link sync."""
import copy
from xml.etree import ElementTree

import pytest

from configuration.conftest import refused, translated
from devices.adoption_fakes import (
    ADDRESS, APP, KNOWN_ID, MASK, NEW_ID, OLD_ID, application_xml, entry, new_device_id, no_mask_store, project,
    selector_xml, two_reference_xml)
from downloads.ids import safe_id
from knxplain.devices.adoption import (
    adopt_device, adopt_identity_device, application_prefix, sync_links_from_device)
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.products.application import Application, ProductInfo

pytestmark = pytest.mark.usefixtures('new_device_id', 'no_mask_store')

PROGRAM = ProgramVersion(1, 311, 32)
PRODUCT = ProductInfo('Hw One', 'Product One', 'ORD1')
PARAMETER = APP + '_P-1_R-1'  # parameter reference: value 1 activates object 3


@pytest.fixture
def app():
    return Application(ElementTree.fromstring(application_xml()))


def tables(*links):
    return DeviceTables(None, (), frozenset(links))


def adopt(raw=None, links=(), *, address=ADDRESS, app=None, product=PRODUCT, **options):
    options.setdefault('manufacturer_name', 'Acme')
    return adopt_device(project() if raw is None else raw, address, mask=MASK, program=PROGRAM, tables=tables(*links),
                        app=app, product=product, **options)


def added(new, owner=NEW_ID):
    return {key: value for key, value in new['communication_objects'].items() if value['device_id'] == owner}


def new_group(group):
    """The values of the note that a group address was created."""
    return {'group': group, 'name': 'Unnamed ' + group}


def unknown_object(number, group):
    """The values of the note that an object is unknown to the application."""
    return {'number': number, 'group': group}


def note_values(messages):
    return [message.values for message in messages]


def all_translated(messages):
    return all(translated(message) for message in messages)


class TestApplicationPrefix:
    @pytest.mark.parametrize('program, prefix', [
        (ProgramVersion(1, 311, 32), 'M-0001_A-0137-20-'),
        (ProgramVersion(0x83, 0x1A, 0x0B), 'M-0083_A-001A-0B-'),
        (ProgramVersion(0xABCD, 0xFFFF, 0xFF), 'M-ABCD_A-FFFF-FF-'),
    ], ids=safe_id)
    def test_the_prefix_holds_the_three_numbers_in_hex_with_padding(self, program, prefix):
        assert application_prefix(program) == prefix


class TestNewDeviceWithProductData:
    def test_the_device_entry_is_described_by_the_application_and_the_product(self, app):
        new, _ = adopt(app=app, order_info='ORD1 x')

        assert new['devices'][NEW_ID] == {
            'name': 'Product One', 'hardware_name': 'Hw One', 'order_number': 'ORD1', 'manufacturer_name': 'Acme',
            'individual_address': ADDRESS, 'application': APP, 'product_source': 'product',
            'communication_object_ids': [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2'],
            'table_capacity': {'address_max': 16, 'association_max': 32},
            'adopted_from_device': {'mask': '0x07b0', 'application_number': 311, 'application_version': 32,
                                    'order_info': 'ORD1 x'},
            'device_id': NEW_ID, 'profile_name': 'acme_ord1_' + NEW_ID}

    def test_the_given_project_is_not_changed(self, app):
        raw = project()
        before = copy.deepcopy(raw)

        new, _ = adopt(raw, links=[(1, '1/1/9')], app=app)

        assert raw == before and new is not raw

    def test_the_objects_that_the_product_activates_by_default_are_created_with_the_flags_of_the_product(self, app):
        new, _ = adopt(app=app)

        assert added(new) == {
            NEW_ID + '/O-1_R-1': {'number': 1, 'text': 'Switch', 'function_text': 'On/Off',
                                  'dpts': [{'main': 1, 'sub': 1}], 'device_id': NEW_ID, 'group_address_links': [],
                                  'flags': {'read': False, 'write': True, 'communication': True, 'update': False,
                                            'read_on_init': False, 'transmit': False}},
            NEW_ID + '/O-2_R-2': {'number': 2, 'text': 'Status', 'function_text': 'State',
                                  'dpts': [{'main': 9, 'sub': 1}], 'device_id': NEW_ID,
                                  'group_address_links': [],
                                  'flags': {'read': False, 'write': False, 'communication': True, 'update': False,
                                            'read_on_init': False, 'transmit': True}}}

    def test_a_linked_object_gets_the_group_link_in_both_directions(self, app):
        new, _ = adopt(links=[(2, '2/2/2')], app=app)

        assert new['communication_objects'][NEW_ID + '/O-2_R-2']['group_address_links'] == ['2/2/2']
        assert new['group_addresses']['2/2/2']['communication_object_ids'] == [NEW_ID + '/O-2_R-2']

    def test_an_unknown_group_address_is_created_with_a_placeholder_name_and_the_datapoint_of_the_object(self, app):
        new, messages = adopt(links=[(2, '1/1/9')], app=app)

        assert new['group_addresses']['1/1/9'] == {
            'name': 'Unnamed 1/1/9', 'dpt': {'main': 9, 'sub': 1}, 'data_secure': False,
            'communication_object_ids': [NEW_ID + '/O-2_R-2']}
        assert new_group('1/1/9') in note_values(messages)

    def test_a_group_address_without_datapoint_type_stays_without_one(self):
        root = ElementTree.fromstring(application_xml().replace('DatapointType="DPST-1-1"', ''))

        new, _ = adopt(links=[(1, '1/1/9')], app=Application(root))

        assert new['group_addresses']['1/1/9']['dpt'] is None

    def test_a_known_group_address_keeps_its_name_and_collects_the_object(self, app):
        new, messages = adopt(links=[(1, '1/1/1')], app=app)

        group = new['group_addresses']['1/1/1']
        assert group['name'] == 'Kitchen light'
        assert group['communication_object_ids'] == [OLD_ID + '/O-1', OLD_ID + '/O-2', KNOWN_ID + '/O-1',
                                                     NEW_ID + '/O-1_R-1']
        assert new_group('1/1/1') not in note_values(messages)

    def test_two_links_to_one_new_group_create_it_once(self, app):
        new, messages = adopt(links=[(1, '1/1/9'), (2, '1/1/9')], app=app)

        assert new['group_addresses']['1/1/9']['communication_object_ids'] == [NEW_ID + '/O-1_R-1',
                                                                               NEW_ID + '/O-2_R-2']
        assert note_values(messages).count(new_group('1/1/9')) == 1

    def test_a_link_to_an_object_that_is_inactive_by_default_creates_that_object(self, app):
        new, _ = adopt(links=[(3, '1/1/9')], app=app)

        assert sorted(new['devices'][NEW_ID]['communication_object_ids']) == [
            NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-3_R-3']
        assert new['communication_objects'][NEW_ID + '/O-3_R-3']['group_address_links'] == ['1/1/9']
        assert new['communication_objects'][NEW_ID + '/O-3_R-3']['device_id'] == NEW_ID

    def test_an_object_is_created_once_for_several_links(self, app):
        new, _ = adopt(links=[(3, '1/1/9'), (3, '2/2/2')], app=app)

        assert new['devices'][NEW_ID]['communication_object_ids'].count(NEW_ID + '/O-3_R-3') == 1
        assert new['communication_objects'][NEW_ID + '/O-3_R-3']['group_address_links'] == ['1/1/9', '2/2/2']

    def test_an_object_that_the_application_does_not_know_is_skipped_and_reported(self, app):
        new, messages = adopt(links=[(1, '1/1/9'), (99, '1/1/8'), (98, '1/1/7')], app=app)

        assert unknown_object(99, '1/1/8') in note_values(messages)
        assert unknown_object(98, '1/1/7') in note_values(messages)
        assert '1/1/8' not in new['group_addresses'] and '1/1/7' not in new['group_addresses']
        assert '1/1/9' in new['group_addresses']  # the loop goes on after a skipped link

    def test_the_links_are_processed_in_sorted_order(self, app):
        new, _ = adopt(links=[(2, '1/1/9'), (1, '1/1/9')], app=app)

        assert list(new['group_addresses'])[-1] == '1/1/9'
        assert new['group_addresses']['1/1/9']['dpt'] == {'main': 1, 'sub': 1}  # object 1 comes first

    def test_parameter_values_decide_which_objects_are_active(self, app):
        new, _ = adopt(app=app, values={PARAMETER: '1'})

        assert sorted(new['devices'][NEW_ID]['communication_object_ids']) == [
            NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-3_R-3']

    def test_parameter_values_that_keep_an_object_inactive_leave_it_out(self, app):
        new, _ = adopt(app=app, values={PARAMETER: '0'})

        assert sorted(new['devices'][NEW_ID]['communication_object_ids']) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2']

    def test_the_last_message_reports_the_name_the_manufacturer_and_the_counts(self, app):
        new, messages = adopt(links=[(3, '1/1/9'), (1, '1/1/9'), (99, '1/1/8')], app=app)

        assert all_translated(messages)
        assert messages[-1].values == {'name': 'Product One', 'manufacturer': 'Acme', 'objects': 3, 'links': 3}
        assert len(new['devices'][NEW_ID]['communication_object_ids']) == 3

    def test_the_messages_come_in_the_order_of_the_work(self, app):
        _, messages = adopt(links=[(1, '1/1/9'), (99, '1/1/8')], app=app)

        assert note_values(messages)[:2] == [new_group('1/1/9'), unknown_object(99, '1/1/8')]
        assert len(messages) == 3


class TestNewDeviceWithoutProductData:
    def test_the_entry_holds_only_what_the_device_reports(self):
        new, messages = adopt(product=None, order_info='ORD-77', manufacturer_name=None)

        assert new['devices'][NEW_ID] == {
            'name': 'ORD-77', 'hardware_name': 'ORD-77', 'order_number': '', 'manufacturer_name': 'M-0001',
            'individual_address': ADDRESS, 'application': 'M-0001_A-0137-20-', 'product_source': 'device',
            'communication_object_ids': [],
            'adopted_from_device': {'mask': '0x07b0', 'application_number': 311, 'application_version': 32,
                                    'order_info': 'ORD-77'},
            'device_id': NEW_ID, 'profile_name': 'm_0001_ord_77_' + NEW_ID}
        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'name': 'ORD-77', 'manufacturer': 'M-0001'}

    def test_a_device_without_order_info_is_called_unknown(self):
        new, _ = adopt(product=None)

        assert new['devices'][NEW_ID]['name'] == new['devices'][NEW_ID]['hardware_name']
        assert translated(new['devices'][NEW_ID]['name'])

    def test_the_links_of_the_device_are_not_taken_over_without_an_application(self):
        new, _ = adopt(links=[(1, '1/1/9')])

        assert '1/1/9' not in new['group_addresses'] and added(new) == {}

    def test_a_product_without_an_application_still_names_the_device(self):
        new, _ = adopt(product=ProductInfo('Hw', 'Text', 'ORD9'))

        device = new['devices'][NEW_ID]
        assert (device['name'], device['hardware_name'], device['order_number']) == ('Text', 'Hw', 'ORD9')
        assert device['product_source'] == 'device' and 'table_capacity' not in device


class TestNamesOfTheDeviceEntry:
    @pytest.mark.parametrize('product, name, hardware', [
        (ProductInfo('Hw', 'Text', 'ORD'), 'Text', 'Hw'),
        (ProductInfo('', 'Text', 'ORD'), 'Text', 'Text'),
        (ProductInfo('Hw', '', 'ORD'), 'Test app', 'Hw'),
        (ProductInfo('', '', 'ORD'), 'Test app', ''),
        (None, 'Test app', 'Test app'),
    ], ids=safe_id)
    def test_the_product_names_the_device_and_the_application_fills_the_gaps(self, app, product, name, hardware):
        new, _ = adopt(app=app, product=product)

        assert (new['devices'][NEW_ID]['name'], new['devices'][NEW_ID]['hardware_name']) == (name, hardware)

    def test_without_a_product_the_order_number_stays_empty(self, app):
        new, _ = adopt(app=app, product=None)

        assert new['devices'][NEW_ID]['order_number'] == ''

    def test_the_profile_name_is_made_of_manufacturer_and_order_number_or_hardware(self, app):
        new, _ = adopt(app=app, product=ProductInfo('My Hardware', 'Text', ''), manufacturer_name='Müller & Co')

        assert new['devices'][NEW_ID]['profile_name'] == 'muller_co_my_hardware_' + NEW_ID


class TestReplacingADevice:
    def test_the_old_entry_is_replaced_and_the_user_is_told(self, app):
        new, messages = adopt(app=app, address='1.1.1', device_id=OLD_ID, links=[(1, '1/1/9')])

        assert messages[0].values == {'name': 'Actuator', 'manufacturer': 'Acme', 'hardware': 'ACT'}
        assert translated(messages[0])
        device = new['devices'][OLD_ID]
        assert device['product_source'] == 'product' and device['device_id'] == OLD_ID
        assert device['communication_object_ids'] == [OLD_ID + '/O-1_R-1', OLD_ID + '/O-2_R-2']

    def test_the_profile_name_of_the_old_entry_stays(self, app):
        raw = project()
        raw['devices'][OLD_ID]['profile_name'] = 'acme_old_name_' + OLD_ID

        new, _ = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert new['devices'][OLD_ID]['profile_name'] == 'acme_old_name_' + OLD_ID

    def test_the_old_objects_and_their_group_links_disappear(self, app):
        new, _ = adopt(app=app, address='1.1.1', device_id=OLD_ID)

        assert not {OLD_ID + '/O-1', OLD_ID + '/O-2'} & set(new['communication_objects'])
        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [KNOWN_ID + '/O-1']
        assert KNOWN_ID + '/O-1' in new['communication_objects']

    def test_a_group_address_that_does_not_list_the_old_object_is_not_a_problem(self, app):
        raw = project()
        raw['group_addresses']['1/1/1']['communication_object_ids'].remove(OLD_ID + '/O-2')

        new, _ = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [KNOWN_ID + '/O-1']

    def test_an_old_object_that_the_project_no_longer_holds_is_not_a_problem(self, app):
        raw = project()
        del raw['communication_objects'][OLD_ID + '/O-2']

        new, _ = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert OLD_ID + '/O-2' not in new['communication_objects']

    @pytest.mark.parametrize('name, kept', [('My name', True), ('ACT', False), ('', False)], ids=safe_id)
    def test_a_name_that_the_user_chose_is_kept(self, app, name, kept):
        raw = project()
        raw['devices'][OLD_ID]['name'] = name

        new, _ = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert new['devices'][OLD_ID]['name'] == (name if kept else 'Product One')

    def test_without_a_clear_product_the_hardware_of_the_same_application_is_kept(self, app):
        new, _ = adopt(app=app, product=None, address='1.1.1', device_id=OLD_ID)

        device = new['devices'][OLD_ID]
        assert (device['hardware_name'], device['order_number']) == ('ACT', 'A4')
        assert device['name'] == 'Actuator'  # the user's name stays too

    def test_a_kept_hardware_without_order_number_gets_an_empty_one(self, app):
        raw = project()
        del raw['devices'][OLD_ID]['order_number']

        new, _ = adopt(raw, app=app, product=None, address='1.1.1', device_id=OLD_ID)

        assert new['devices'][OLD_ID]['order_number'] == ''

    def test_another_application_does_not_keep_the_old_hardware(self, app):
        raw = project()
        raw['devices'][OLD_ID]['application'] = 'M-0001_A-0138-20-ABCD'

        new, _ = adopt(raw, app=app, product=None, address='1.1.1', device_id=OLD_ID)

        device = new['devices'][OLD_ID]
        assert (device['hardware_name'], device['order_number']) == ('Test app', '')

    def test_a_clear_product_replaces_the_old_hardware(self, app):
        new, _ = adopt(app=app, address='1.1.1', device_id=OLD_ID)

        device = new['devices'][OLD_ID]
        assert (device['hardware_name'], device['order_number']) == ('Hw One', 'ORD1')

    def test_without_an_application_the_old_hardware_is_not_kept(self):
        new, _ = adopt(product=None, address='1.1.1', device_id=OLD_ID, order_info='X-1')

        assert new['devices'][OLD_ID]['hardware_name'] == 'X-1'


class TestOpenFlagChanges:
    @staticmethod
    def with_changes(*object_ids):
        raw = project()
        raw['knxplain'] = {'settings': {'communication_flag_changes': {key: {'write': True} for key in object_ids}}}
        return raw

    def test_the_open_changes_of_the_old_objects_are_discarded_and_reported(self, app):
        raw = self.with_changes(OLD_ID + '/O-1')

        new, messages = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert 'communication_flag_changes' not in new['knxplain']['settings']
        assert len(messages) == 3 and all_translated(messages)  # replaced note, discard note, result
        assert messages[1].values == {}

    def test_the_changes_of_another_device_stay(self, app):
        raw = self.with_changes(OLD_ID + '/O-1', KNOWN_ID + '/O-1')

        new, _ = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert new['knxplain']['settings']['communication_flag_changes'] == {KNOWN_ID + '/O-1': {'write': True}}

    def test_a_replacement_without_open_changes_has_no_discard_note(self, app):
        raw = self.with_changes(KNOWN_ID + '/O-1')

        new, messages = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert len(messages) == 2  # replaced note, result
        assert new['knxplain']['settings']['communication_flag_changes'] == {KNOWN_ID + '/O-1': {'write': True}}

    def test_a_project_without_metadata_has_nothing_to_discard(self, app):
        new, messages = adopt(app=app, address='1.1.1', device_id=OLD_ID)

        assert 'knxplain' not in new and len(messages) == 2

    def test_metadata_without_settings_are_left_as_they_are(self, app):
        raw = project()
        raw['knxplain'] = {'schema_version': 1}

        new, _ = adopt(raw, app=app, address='1.1.1', device_id=OLD_ID)

        assert new['knxplain'] == {'schema_version': 1}

    def test_a_replacement_of_a_device_that_the_old_entry_did_not_exist_for_has_no_flag_cleanup(self, app):
        raw = self.with_changes(OLD_ID + '/O-1')

        new, messages = adopt(raw, app=app)  # a new device at a free address

        assert new['knxplain']['settings']['communication_flag_changes'] == {OLD_ID + '/O-1': {'write': True}}
        assert len(messages) == 1


class TestTargetOfTheAdoption:
    def test_a_device_at_a_known_address_needs_its_identifier(self, app):
        raw = project()
        before = copy.deepcopy(raw)

        with refused() as caught:
            adopt(raw, app=app, address='1.1.1')

        assert raw == before
        assert caught.value.args[0].source.startswith('The address is already in use')

    def test_the_identifier_must_belong_to_the_address(self, app):
        with refused() as caught:
            adopt(app=app, address='1.1.9', device_id=OLD_ID)

        assert caught.value.args[0].source.startswith('The bus address does not match')

    @pytest.mark.parametrize('identifier', ['1.1.1', OLD_ID.upper(), 'a' * 31, 'a' * 33, 12], ids=safe_id)
    def test_an_identifier_must_be_a_permanent_one(self, app, identifier):
        with refused() as caught:
            adopt(app=app, address='1.1.1', device_id=identifier)

        assert caught.value.args[0].source.startswith('A permanent device identifier is expected')

    def test_an_identifier_that_the_project_does_not_know_is_refused(self, app):
        with pytest.raises(KeyError):
            adopt(app=app, address='1.1.1', device_id='c' * 32)

    def test_a_new_device_at_a_free_address_gets_the_fresh_identifier(self, app):
        new, _ = adopt(app=app)

        assert NEW_ID in new['devices'] and set(new['devices']) == {OLD_ID, KNOWN_ID, NEW_ID}


class TestIdentityDevice:
    @staticmethod
    def identity(raw=None, address=ADDRESS, **options):
        return adopt_identity_device(project() if raw is None else raw, address, manufacturer_name='M-00C5',
                                     hardware_name='Coupler (mask 0x091A)', **options)

    def test_a_new_identity_device_has_no_application_and_no_objects(self):
        new, messages = self.identity()

        assert messages == []
        assert new['devices'][NEW_ID] == {
            'name': 'Coupler (mask 0x091A)', 'hardware_name': 'Coupler (mask 0x091A)', 'order_number': '',
            'manufacturer_name': 'M-00C5', 'individual_address': ADDRESS, 'product_source': 'identity',
            'communication_object_ids': [], 'device_id': NEW_ID,
            'profile_name': 'm_00c5_coupler_mask_0x091a_' + NEW_ID}

    def test_the_given_project_is_not_changed(self):
        raw = project()
        before = copy.deepcopy(raw)

        self.identity(raw)

        assert raw == before

    def test_an_identity_device_replaces_the_old_entry_and_removes_its_objects(self):
        new, messages = self.identity(address='1.1.1', device_id=OLD_ID)

        assert len(messages) == 1 and translated(messages[0])
        assert messages[0].values == {'name': 'Actuator', 'manufacturer': 'Acme', 'hardware': 'ACT'}
        assert new['devices'][OLD_ID]['product_source'] == 'identity'
        assert new['devices'][OLD_ID]['communication_object_ids'] == []
        assert OLD_ID + '/O-1' not in new['communication_objects']
        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [KNOWN_ID + '/O-1']

    def test_the_profile_name_of_the_old_entry_stays(self):
        raw = project()
        raw['devices'][OLD_ID]['profile_name'] = 'acme_old_name_' + OLD_ID

        new, _ = self.identity(raw, address='1.1.1', device_id=OLD_ID)

        assert new['devices'][OLD_ID]['profile_name'] == 'acme_old_name_' + OLD_ID

    @pytest.mark.parametrize('name, kept', [('My name', True), ('ACT', False), ('', False)], ids=safe_id)
    def test_a_name_that_the_user_chose_is_kept(self, name, kept):
        raw = project()
        raw['devices'][OLD_ID]['name'] = name

        new, _ = self.identity(raw, address='1.1.1', device_id=OLD_ID)

        assert new['devices'][OLD_ID]['name'] == (name if kept else 'Coupler (mask 0x091A)')

    def test_open_flag_changes_of_the_old_objects_are_dropped_silently(self):
        raw = project()
        raw['knxplain'] = {'settings': {'communication_flag_changes': {OLD_ID + '/O-1': {'write': True}}}}

        new, messages = self.identity(raw, address='1.1.1', device_id=OLD_ID)

        assert 'communication_flag_changes' not in new['knxplain']['settings'] and len(messages) == 1

    def test_the_target_checks_of_an_adoption_apply(self):
        with refused():
            self.identity(address='1.1.1')
        with refused():
            self.identity(address='1.1.9', device_id=OLD_ID)


class TestSyncLinksFromDevice:
    @staticmethod
    def sync(raw, links, app, values=None):
        return sync_links_from_device(raw, OLD_ID, app, values, set(links))

    def test_equal_links_change_nothing(self, app):
        raw = project()

        new, messages = self.sync(raw, [(1, '1/1/1'), (2, '1/1/1')], app)

        assert new is raw and messages == []

    def test_the_given_project_is_not_changed(self, app):
        raw = project()
        before = copy.deepcopy(raw)

        new, _ = self.sync(raw, [(1, '1/1/1')], app)

        assert raw == before and new is not raw

    def test_a_link_that_the_device_no_longer_has_is_removed_in_both_directions(self, app):
        new, messages = self.sync(project(), [(1, '1/1/1')], app)

        assert new['communication_objects'][OLD_ID + '/O-1']['group_address_links'] == ['1/1/1']
        assert new['communication_objects'][OLD_ID + '/O-2']['group_address_links'] == []
        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [OLD_ID + '/O-1', KNOWN_ID + '/O-1']
        assert messages[-1].values == {'added': 0, 'removed': 1}

    def test_another_object_with_the_same_group_keeps_its_link(self, app):
        new, _ = self.sync(project(), [], app)

        assert new['communication_objects'][KNOWN_ID + '/O-1']['group_address_links'] == ['1/1/1']
        assert new['group_addresses']['1/1/1']['communication_object_ids'] == [KNOWN_ID + '/O-1']

    def test_an_object_of_the_same_number_without_that_group_is_not_touched(self, app):
        raw = project()
        raw['communication_objects'][OLD_ID + '/O-9'] = entry(OLD_ID, 1, ['2/2/2'])
        raw['devices'][OLD_ID]['communication_object_ids'].append(OLD_ID + '/O-9')

        new, _ = self.sync(raw, [(2, '1/1/1'), (1, '2/2/2')], app)

        assert new['communication_objects'][OLD_ID + '/O-9']['group_address_links'] == ['2/2/2']
        assert new['communication_objects'][OLD_ID + '/O-1']['group_address_links'] == []

    def test_an_object_of_another_number_with_the_same_group_is_not_touched(self, app):
        new, _ = self.sync(project(), [(2, '1/1/1')], app)

        assert new['communication_objects'][OLD_ID + '/O-2']['group_address_links'] == ['1/1/1']
        assert new['communication_objects'][OLD_ID + '/O-1']['group_address_links'] == []

    def test_a_new_link_of_an_existing_object_is_added_in_both_directions(self, app):
        new, messages = self.sync(project(), [(1, '1/1/1'), (2, '1/1/1'), (1, '2/2/2')], app)

        assert new['communication_objects'][OLD_ID + '/O-1']['group_address_links'] == ['1/1/1', '2/2/2']
        assert new['group_addresses']['2/2/2']['communication_object_ids'] == [OLD_ID + '/O-1']
        assert messages[-1].values == {'added': 1, 'removed': 0}
        assert len(messages) == 1

    def test_a_link_to_an_object_that_the_device_lacks_creates_it_from_the_application(self, app):
        new, _ = self.sync(project(), [(1, '1/1/1'), (2, '1/1/1'), (3, '1/1/1')], app)

        assert new['devices'][OLD_ID]['communication_object_ids'][-1] == OLD_ID + '/O-3_R-3'
        assert new['communication_objects'][OLD_ID + '/O-3_R-3'] == {
            'number': 3, 'text': 'Extra', 'function_text': 'More', 'dpts': [{'main': 5, 'sub': 1}],
            'flags': {'read': False, 'write': True, 'communication': True, 'update': False, 'read_on_init': False,
                      'transmit': True},
            'device_id': OLD_ID, 'group_address_links': ['1/1/1']}
        assert OLD_ID + '/O-3_R-3' in new['group_addresses']['1/1/1']['communication_object_ids']

    def test_two_new_links_of_one_missing_object_create_it_once(self, app):
        new, _ = self.sync(project(), [(1, '1/1/1'), (2, '1/1/1'), (3, '1/1/1'), (3, '2/2/2')], app)

        assert new['devices'][OLD_ID]['communication_object_ids'].count(OLD_ID + '/O-3_R-3') == 1
        assert new['communication_objects'][OLD_ID + '/O-3_R-3']['group_address_links'] == ['1/1/1', '2/2/2']

    def test_an_object_that_the_application_does_not_know_is_skipped_and_reported(self, app):
        new, messages = self.sync(project(), [(1, '1/1/1'), (2, '1/1/1'), (99, '1/1/8'), (98, '2/2/2')], app)

        assert unknown_object(99, '1/1/8') in note_values(messages)
        assert unknown_object(98, '2/2/2') in note_values(messages)
        assert '1/1/8' not in new['group_addresses']
        assert new['communication_objects'][OLD_ID + '/O-1']['group_address_links'] == ['1/1/1']
        assert messages[-1].values == {'added': 2, 'removed': 0}

    def test_an_unknown_group_address_gets_a_placeholder_with_the_datapoint_of_the_object(self, app):
        new, messages = self.sync(project(), [(1, '1/1/1'), (2, '1/1/1'), (2, '1/1/9')], app)

        assert new['group_addresses']['1/1/9'] == {
            'name': 'Unnamed 1/1/9', 'dpt': {'main': 9, 'sub': 1}, 'data_secure': False,
            'communication_object_ids': [OLD_ID + '/O-2']}
        assert new_group('1/1/9') in note_values(messages)

    def test_an_object_of_the_device_that_the_application_does_not_know_does_not_stop_the_synchronisation(self, app):
        raw = project()
        raw['communication_objects'][OLD_ID + '/O-9'] = entry(OLD_ID, 9)
        raw['devices'][OLD_ID]['communication_object_ids'].append(OLD_ID + '/O-9')

        new, _ = sync_links_from_device(raw, OLD_ID, app, None, {(1, '1/1/1'), (2, '1/1/1'), (9, '1/1/9')})

        assert new['communication_objects'][OLD_ID + '/O-9']['group_address_links'] == ['1/1/9']
        assert new['group_addresses']['1/1/9']['dpt'] is None

    def test_parameter_values_are_used_to_find_the_object_of_a_link(self, app):
        new, _ = self.sync(project(), [(1, '1/1/1'), (2, '1/1/1'), (3, '1/1/9')], app, values={PARAMETER: '1'})

        assert OLD_ID + '/O-3_R-3' in new['communication_objects']

    def test_the_messages_come_in_the_order_of_the_work(self, app):
        _, messages = self.sync(project(), [(2, '1/1/9'), (99, '1/1/8')], app)

        assert note_values(messages)[:2] == [new_group('1/1/9'), unknown_object(99, '1/1/8')]
        assert len(messages) == 3 and all_translated(messages)
        assert messages[2].values == {'added': 2, 'removed': 2}

    def test_the_links_are_processed_in_sorted_order(self, app):
        new, _ = self.sync(project(), [(2, '1/1/9'), (1, '1/1/9')], app)

        assert new['group_addresses']['1/1/9']['communication_object_ids'] == [OLD_ID + '/O-1', OLD_ID + '/O-2']


class TestSeveralReferencesOfOneNumber:
    """Object number 4 has two references. The parameter decides which one is active."""

    @pytest.fixture
    def two(self):
        return Application(ElementTree.fromstring(two_reference_xml()))

    def test_without_values_the_reference_that_is_active_by_default_is_created(self, two):
        new, _ = adopt(links=[(4, '1/1/9')], app=two)

        assert sorted(added(new)) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-4_R-4']
        assert added(new)[NEW_ID + '/O-4_R-4']['group_address_links'] == ['1/1/9']

    def test_the_active_reference_by_the_values_is_created_once_and_gets_the_link(self, two):
        new, _ = adopt(links=[(4, '1/1/9')], app=two, values={PARAMETER: '1'})

        assert sorted(added(new)) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-3_R-3',
                                      NEW_ID + '/O-5_R-5']
        assert added(new)[NEW_ID + '/O-5_R-5']['text'] == 'Four alt'
        assert added(new)[NEW_ID + '/O-5_R-5']['group_address_links'] == ['1/1/9']
        assert new['group_addresses']['1/1/9']['dpt'] == {'main': 5, 'sub': 1}

    def test_a_link_of_the_synchronisation_uses_the_reference_that_the_values_activate(self, two):
        links = {(1, '1/1/1'), (2, '1/1/1'), (4, '1/1/1')}

        new, _ = sync_links_from_device(project(), OLD_ID, two, {PARAMETER: '1'}, links)

        assert new['devices'][OLD_ID]['communication_object_ids'][-1] == OLD_ID + '/O-5_R-5'
        assert new['communication_objects'][OLD_ID + '/O-5_R-5']['text'] == 'Four alt'

    def test_a_link_of_the_synchronisation_without_values_uses_the_reference_that_is_active_by_default(self, two):
        links = {(1, '1/1/1'), (2, '1/1/1'), (4, '1/1/1')}

        new, _ = sync_links_from_device(project(), OLD_ID, two, None, links)

        assert new['devices'][OLD_ID]['communication_object_ids'][-1] == OLD_ID + '/O-4_R-4'


class TestLinksNarrowAnUndeterminedParameter:
    """P-1 is an enumeration in memory without a default. A linked object 3 exists only for P-1 = 1, and P-1 = 1 also
    activates the second reference of object 4."""

    @pytest.fixture
    def selector(self):
        return Application(ElementTree.fromstring(selector_xml()))

    def test_a_link_decides_the_parameter_and_so_the_other_active_objects(self, selector):
        new, _ = adopt(links=[(3, '1/1/9')], app=selector, values={})

        assert sorted(added(new)) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-3_R-3',
                                      NEW_ID + '/O-5_R-5']

    def test_without_a_link_the_parameter_stays_undetermined_and_activates_nothing_more(self, selector):
        new, _ = adopt(app=selector, values={})

        assert sorted(added(new)) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2']

    def test_a_synchronised_link_uses_the_reference_that_the_other_links_decide(self, selector):
        links = {(1, '1/1/1'), (2, '1/1/1'), (3, '1/1/1'), (4, '1/1/1')}

        new, _ = sync_links_from_device(project(), OLD_ID, selector, {}, links)

        assert new['communication_objects'][OLD_ID + '/O-5_R-5']['text'] == 'Four alt'
        assert OLD_ID + '/O-4_R-4' not in new['communication_objects']
