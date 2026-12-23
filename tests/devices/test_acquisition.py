"""Reading a device over the bus and taking it over into the project: report, adoption from a report, a stored
reading, a chosen product and an identity report."""
import asyncio
import copy
from types import SimpleNamespace

import pytest

from configuration.conftest import refused, translated
from devices.adoption_fakes import (
    ADDRESS, APP, FakeManagement, MASK, NEW_ID, OLD_ID, broken_product, description, new_device_id,
    master_xml, no_mask_store, project, selector_xml, write_product)
from downloads.ids import safe_id
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.devices import acquisition
from knxplain.devices.acquisition import (
    EMPTY_APPLICATION, AdoptionError, DeviceReport, IdentityReport, adoption_for_report, adoption_from_choice,
    adoption_from_identity, adoption_from_report, adoption_from_stored, identity_message, not_loaded_message,
    read_device_report)
from knxplain.devices.reader import ProgramVersion
from knxplain.devices.tables import DeviceTables
from knxplain.products.database import ProductDatabaseError

pytestmark = pytest.mark.usefixtures('new_device_id', 'no_mask_store')

PROGRAM = ProgramVersion(1, 311, 32)
TABLES = DeviceTables(None, ('1/1/9',), frozenset({(1, '1/1/9')}))
SERIAL = '00c5112233aa'
PARAMETER = APP + '_P-1_R-1'  # value 1 activates object 3
TWO_PRODUCTS = (('Hw One', 'Product One', 'ORD1X'), ('Hw Two', 'Product Two', 'ORD2Y'))


def report(program=PROGRAM, order_info='', tables=TABLES, mask=MASK):
    return DeviceReport(mask, program, order_info, tables)


def new_device(raw, address=ADDRESS):
    return next(device for device in raw['devices'].values() if device['individual_address'] == address)


class TestReadDeviceReport:
    @pytest.fixture
    def bus(self, monkeypatch):
        calls = SimpleNamespace(events=[], connections=[], profile=None, features=('program_identity', 'order_info'),
                                catalogs=[], order='ORD-1', serial_arguments=None)

        class Profile:
            def supports(self, feature):
                return feature in calls.features

            def require(self, feature):
                calls.events.append(('require', feature))
                if feature not in calls.features:
                    raise RuntimeError('unsupported ' + feature)

        async def mask(conn):
            calls.connections.append(conn)
            calls.events.append(('mask',))
            return MASK

        async def resolve(conn, found_mask, catalog):
            calls.catalogs.append(catalog)
            calls.profile = Profile()
            calls.events.append(('profile', found_mask, conn))
            return calls.profile

        async def order(conn, profile):
            calls.events.append(('order', profile, conn))
            return calls.order

        async def program(conn, profile):
            calls.events.append(('program', profile, conn))
            return PROGRAM

        async def tables(conn, profile):
            calls.events.append(('tables', profile, conn))
            return SimpleNamespace(decode=lambda: TABLES)

        async def identity(management, address, *, expected_mask, expected_program):
            calls.events.append(('identity', address, expected_mask, expected_program, list(management.closed)))
            return {'serial_number': SERIAL, 'address': address}

        for name, function in (('read_device_mask', mask), ('resolve_live_profile', resolve),
                               ('read_order_info', order), ('read_program_version', program),
                               ('read_raw_tables', tables), ('read_serial_identity', identity)):
            monkeypatch.setattr(acquisition, name, function)
        return calls

    def test_an_application_device_gives_mask_program_order_info_and_tables(self, bus):
        management = FakeManagement()

        found = asyncio.run(read_device_report(management, ADDRESS))

        assert found == DeviceReport(MASK, PROGRAM, 'ORD-1', TABLES)
        assert management.opened == [ADDRESS] and management.closed == [ADDRESS]

    def test_every_read_goes_through_the_read_only_wrapper(self, bus):
        asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        wrapper = bus.connections[0]
        assert type(wrapper) is ReadOnlyConnection and wrapper.connection.marker == 'connection'
        reads = [event for event in bus.events if event[0] in ('profile', 'order', 'program', 'tables')]
        assert [event[0] for event in reads] == ['profile', 'order', 'program', 'tables']
        assert all(event[-1] is wrapper for event in reads)
        assert ('profile', MASK, wrapper) in bus.events  # the profile is resolved for the mask that was read

    def test_the_program_identity_is_required_and_the_reads_use_the_resolved_profile(self, bus):
        asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert ('require', 'program_identity') in bus.events
        assert [event[1] for event in bus.events if event[0] in ('order', 'program', 'tables')] == [bus.profile] * 3

    def test_the_catalogue_is_handed_to_the_profile_lookup(self, bus):
        catalog = object()

        asyncio.run(read_device_report(FakeManagement(), ADDRESS, catalog=catalog))

        assert bus.catalogs == [catalog]

    def test_without_a_catalogue_none_is_handed_on(self, bus):
        asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert bus.catalogs == [None]

    def test_a_mask_without_order_info_gives_an_empty_one_and_reads_none(self, bus):
        bus.features = ('program_identity',)

        found = asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert found.order_info == '' and not any(event[0] == 'order' for event in bus.events)

    def test_the_order_info_is_read_before_the_program_and_the_tables(self, bus):
        asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert [event[0] for event in bus.events if event[0] in ('order', 'program', 'tables')] == [
            'order', 'program', 'tables']

    def test_a_mask_without_program_identity_and_without_serial_identity_stops_the_read(self, bus):
        bus.features = ()

        with pytest.raises(RuntimeError):
            asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert [event[0] for event in bus.events] == ['mask', 'profile', 'require']

    def test_a_mask_with_serial_and_program_identity_is_read_as_an_application_device(self, bus):
        bus.features = ('program_identity', 'serial_identity')

        found = asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert isinstance(found, DeviceReport)

    def test_a_mask_with_serial_identity_only_gives_an_identity_report(self, bus):
        bus.features = ('serial_identity',)
        management = FakeManagement()
        gateway = description()
        local = {'serial_number': SERIAL}

        found = asyncio.run(read_device_report(management, ADDRESS, description=gateway, local_identity=local))

        assert found == IdentityReport(MASK, SERIAL, {'serial_number': SERIAL, 'address': ADDRESS}, '', gateway, local)
        assert not any(event[0] in ('order', 'program', 'tables', 'require') for event in bus.events)

    def test_the_serial_identity_is_read_after_the_first_connection_is_closed(self, bus):
        bus.features = ('serial_identity',)

        asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        identity = next(event for event in bus.events if event[0] == 'identity')
        assert identity[1:4] == (ADDRESS, MASK, None) and identity[4] == [ADDRESS]

    def test_an_identity_report_without_description_holds_none(self, bus):
        bus.features = ('serial_identity',)

        found = asyncio.run(read_device_report(FakeManagement(), ADDRESS))

        assert found.description is None and found.local_identity is None


class TestAdoptionFromReport:
    def test_a_device_is_described_from_its_report_and_the_product_database(self, tmp_path):
        write_product(tmp_path)

        new, messages = adoption_from_report(project(), ADDRESS, report(), [tmp_path])

        device = new['devices'][NEW_ID]
        assert (device['name'], device['manufacturer_name'], device['order_number'], device['application']) == (
            'Product One', 'Acme', 'ORD1', APP)
        assert device['product_source'] == 'product' and device['individual_address'] == ADDRESS
        assert new['group_addresses']['1/1/9']['communication_object_ids'] == [NEW_ID + '/O-1_R-1']
        assert all(translated(message) for message in messages) and len(messages) == 2

    def test_the_mask_the_program_and_the_order_info_of_the_report_are_stored(self, tmp_path):
        write_product(tmp_path)

        new, _ = adoption_from_report(project(), ADDRESS, report(order_info='ORD1 abc', mask=0x0020), [tmp_path])

        assert new['devices'][NEW_ID]['adopted_from_device'] == {
            'mask': '0x0020', 'application_number': 311, 'application_version': 32, 'order_info': 'ORD1 abc'}

    def test_the_given_project_is_not_changed(self, tmp_path):
        write_product(tmp_path)
        raw = project()
        before = copy.deepcopy(raw)

        adoption_from_report(raw, ADDRESS, report(), [tmp_path])

        assert raw == before

    def test_a_known_device_is_replaced_by_its_identifier(self, tmp_path):
        write_product(tmp_path)

        new, messages = adoption_from_report(project(), '1.1.1', report(), [tmp_path], device_id=OLD_ID)

        assert new['devices'][OLD_ID]['product_source'] == 'product' and len(new['devices']) == 2
        assert len(messages) == 3  # replaced note, result, and nothing about several products

    def test_the_address_of_a_known_device_needs_its_identifier(self, tmp_path):
        write_product(tmp_path)

        with refused():
            adoption_from_report(project(), '1.1.1', report(), [tmp_path])

    def test_a_device_that_does_not_report_its_application_is_refused(self, tmp_path):
        write_product(tmp_path)

        with refused(AdoptionError) as caught:
            adoption_from_report(project(), ADDRESS, report(program=None), [tmp_path])

        assert caught.value.args[0].source.startswith('The device does not report its application')

    @pytest.mark.parametrize('program', [ProgramVersion(0xFFFF, *EMPTY_APPLICATION),
                                         ProgramVersion(1, *EMPTY_APPLICATION),
                                         ProgramVersion(0, *EMPTY_APPLICATION)], ids=safe_id)
    def test_a_device_without_a_loaded_application_is_refused(self, tmp_path, program):
        with refused(AdoptionError) as caught:
            adoption_from_report(project(), ADDRESS, report(program=program), [tmp_path])

        assert caught.value.args[0].source.startswith('No application is loaded')

    @pytest.mark.parametrize('program', [ProgramVersion(1, 0xFFFF, 0x20), ProgramVersion(1, 311, 0xFF),
                                         ProgramVersion(1, 0xFFFE, 0xFF), ProgramVersion(1, 0, 0)], ids=safe_id)
    def test_a_program_that_is_only_partly_empty_is_described(self, tmp_path, program):
        new, _ = adoption_from_report(project(), ADDRESS, report(program=program), [tmp_path])

        assert new['devices'][NEW_ID]['adopted_from_device']['application_number'] == program.number

    def test_the_empty_application_is_the_pair_of_ffff_and_ff(self):
        assert EMPTY_APPLICATION == (0xFFFF, 0xFF)

    def test_an_application_that_no_product_file_holds_gives_a_device_without_product_data(self, tmp_path):
        write_product(tmp_path, version=33)

        new, messages = adoption_from_report(project(), ADDRESS, report(order_info='X-1'), [tmp_path])

        device = new['devices'][NEW_ID]
        assert device['product_source'] == 'device' and device['hardware_name'] == 'X-1'
        assert device['application'] == 'M-0001_A-0137-20-' and device['communication_object_ids'] == []
        assert '1/1/9' not in new['group_addresses']
        assert len(messages) == 2 and all(translated(message) for message in messages)
        assert messages[-1].values == {'number': 311, 'version': 32}

    def test_without_any_product_folder_the_device_is_taken_over_without_product_data(self):
        new, messages = adoption_from_report(project(), ADDRESS, report(), [])

        assert new['devices'][NEW_ID]['product_source'] == 'device' and messages[-1].values == {
            'number': 311, 'version': 32}

    def test_a_known_device_without_a_product_file_is_replaced_by_its_identifier(self):
        new, messages = adoption_from_report(project(), '1.1.1', report(), [], device_id=OLD_ID)

        assert new['devices'][OLD_ID]['product_source'] == 'device' and len(new['devices']) == 2
        assert messages[0].values == {'name': 'Actuator', 'manufacturer': 'Acme', 'hardware': 'ACT'}

    def test_the_manufacturer_of_the_report_must_match_the_product_file(self, tmp_path):
        write_product(tmp_path)

        new, _ = adoption_from_report(project(), ADDRESS, report(program=ProgramVersion(2, 311, 32)), [tmp_path])

        assert new['devices'][NEW_ID]['product_source'] == 'device'
        assert new['devices'][NEW_ID]['manufacturer_name'] == 'M-0002'

    def test_a_missing_product_database_names_the_manufacturer_by_its_number(self):
        new, _ = adoption_from_report(project(), ADDRESS, report(program=ProgramVersion(0xAB, 311, 32)), [])

        assert new['devices'][NEW_ID]['manufacturer_name'] == 'M-00AB'

    def test_the_first_matching_folder_file_is_used_in_the_order_of_the_directories(self, tmp_path):
        first, second = tmp_path / 'first', tmp_path / 'second'
        write_product(first, products=(('Hw First', 'First', 'F1'),))
        write_product(second, products=(('Hw Second', 'Second', 'S1'),))

        new, _ = adoption_from_report(project(), ADDRESS, report(), [first, second])

        assert new['devices'][NEW_ID]['name'] == 'First'

    def test_an_unreadable_product_file_next_to_a_valid_one_does_not_hinder_the_adoption(self, tmp_path):
        broken_product(tmp_path, 'a_broken.knxprod')
        write_product(tmp_path, 'b_valid.knxprod')

        new, _ = adoption_from_report(project(), ADDRESS, report(), [tmp_path])

        assert new['devices'][NEW_ID]['product_source'] == 'product'

    def test_an_unreadable_product_file_without_a_match_refuses_the_adoption(self, tmp_path):
        broken_product(tmp_path)

        with pytest.raises(AdoptionError):
            adoption_from_report(project(), ADDRESS, report(), [tmp_path])

    def test_the_refusal_for_an_unreadable_product_file_keeps_its_source_text(self, tmp_path):
        broken_product(tmp_path)

        with refused(AdoptionError):
            adoption_from_report(project(), ADDRESS, report(), [tmp_path])

    def test_the_text_of_the_product_error_reaches_the_user(self, tmp_path):
        broken_product(tmp_path, 'broken.knxprod')

        with pytest.raises(AdoptionError) as caught:
            adoption_from_report(project(), ADDRESS, report(), [tmp_path])

        assert 'broken.knxprod' in str(caught.value) and isinstance(caught.value.__cause__, ProductDatabaseError)

    def test_several_products_with_an_unclear_order_info_are_reported_and_none_is_chosen(self, tmp_path):
        write_product(tmp_path, products=TWO_PRODUCTS)

        new, messages = adoption_from_report(project(), ADDRESS, report(order_info='unknown'), [tmp_path])

        device = new['devices'][NEW_ID]
        assert device['order_number'] == '' and device['hardware_name'] == 'Test app'
        assert messages[-1].values == {'orders': 'ORD1X, ORD2Y'} and translated(messages[-1])

    def test_the_order_info_decides_between_several_products(self, tmp_path):
        write_product(tmp_path, products=TWO_PRODUCTS)

        new, messages = adoption_from_report(project(), ADDRESS, report(order_info='ORD2Y'), [tmp_path])

        assert new['devices'][NEW_ID]['order_number'] == 'ORD2Y' and len(messages) == 2
        assert not any(getattr(message, 'values', {}).get('orders') for message in messages)

    def test_a_single_product_is_chosen_without_order_info(self, tmp_path):
        write_product(tmp_path)

        new, messages = adoption_from_report(project(), ADDRESS, report(order_info=''), [tmp_path])

        assert new['devices'][NEW_ID]['order_number'] == 'ORD1' and len(messages) == 2

    def test_an_application_without_a_product_is_adopted_without_a_hint(self, tmp_path):
        write_product(tmp_path, products=())

        new, messages = adoption_from_report(project(), ADDRESS, report(), [tmp_path])

        device = new['devices'][NEW_ID]
        assert device['product_source'] == 'product' and device['name'] == 'Test app' and len(messages) == 2

    def test_the_links_of_the_report_become_links_of_the_objects(self, tmp_path):
        write_product(tmp_path)
        tables = DeviceTables(None, ('1/1/9',), frozenset({(1, '1/1/9'), (2, '1/1/1')}))

        new, _ = adoption_from_report(project(), ADDRESS, report(tables=tables), [tmp_path])

        assert new['communication_objects'][NEW_ID + '/O-2_R-2']['group_address_links'] == ['1/1/1']
        assert NEW_ID + '/O-2_R-2' in new['group_addresses']['1/1/1']['communication_object_ids']


class TestAdoptionFromChoice:
    @staticmethod
    def choose(tmp_path, raw=None, *, mask=MASK, application_id=APP, order_number='ORD1', device_id=None,
               address=ADDRESS, order_info='', product_mask='MV-07B0', **product_options):
        path = write_product(tmp_path, mask=product_mask, **product_options)
        return adoption_from_choice(project() if raw is None else raw, address, mask=mask, order_info=order_info,
                                    path=path, application_id=application_id, order_number=order_number,
                                    device_id=device_id)

    def test_the_chosen_product_describes_a_device_without_application(self, tmp_path):
        new, messages = self.choose(tmp_path, order_info='ORD1')

        device = new['devices'][NEW_ID]
        assert device['name'] == 'Product One' and device['order_number'] == 'ORD1'
        assert device['manufacturer_name'] == 'Acme' and device['application'] == APP
        assert device['adopted_from_device'] == {
            'mask': '0x07b0', 'application_number': 311, 'application_version': 32, 'order_info': 'ORD1',
            'application_loaded': False}

    def test_the_device_has_the_default_objects_of_the_product_and_no_links(self, tmp_path):
        new, _ = self.choose(tmp_path)

        assert sorted(new['devices'][NEW_ID]['communication_object_ids']) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2']
        assert all(entry['group_address_links'] == []
                   for entry in new['communication_objects'].values() if entry['device_id'] == NEW_ID)

    def test_the_messages_end_with_the_hint_that_the_application_is_not_loaded(self, tmp_path):
        _, messages = self.choose(tmp_path)

        assert messages[-1] == not_loaded_message() and len(messages) == 2

    def test_the_product_is_picked_by_its_order_number(self, tmp_path):
        new, _ = self.choose(tmp_path, order_number='ORD2Y', products=TWO_PRODUCTS)

        assert new['devices'][NEW_ID]['name'] == 'Product Two'

    def test_an_existing_device_is_replaced_by_its_identifier(self, tmp_path):
        new, messages = self.choose(tmp_path, address='1.1.1', device_id=OLD_ID)

        assert new['devices'][OLD_ID]['adopted_from_device']['application_loaded'] is False
        assert 'application_loaded' not in new['devices'].get(NEW_ID, {}).get('adopted_from_device', {})
        assert len(messages) == 3

    def test_the_device_at_the_address_gets_the_flag_even_if_another_device_comes_first(self, tmp_path):
        raw = project()

        new, _ = self.choose(tmp_path, raw)

        assert [d for d in new['devices'].values() if d['individual_address'] == ADDRESS][0][
            'adopted_from_device']['application_loaded'] is False
        assert 'adopted_from_device' not in new['devices'][OLD_ID]

    def test_an_application_that_the_file_does_not_hold_is_refused(self, tmp_path):
        with refused(AdoptionError) as caught:
            self.choose(tmp_path, application_id='M-0001_A-0999-01-0000')

        assert caught.value.args[0].values == {'application': 'M-0001_A-0999-01-0000'}

    @pytest.mark.parametrize('mask', [0x0020, 0x07B1, 0x7B00, 0])
    def test_an_application_for_another_mask_is_refused(self, tmp_path, mask):
        with refused(AdoptionError) as caught:
            self.choose(tmp_path, mask=mask)

        assert caught.value.args[0].source.startswith('The chosen application does not fit the mask')

    def test_the_mask_is_compared_as_four_hex_digits(self, tmp_path):
        new, _ = self.choose(tmp_path, mask=0x7B0)  # MV-07B0 has a leading zero

        assert new['devices'][NEW_ID]['adopted_from_device']['mask'] == '0x07b0'

    def test_a_short_mask_number_is_padded_to_four_digits(self, tmp_path):
        new, _ = self.choose(tmp_path, mask=0x0020, product_mask='MV-0020')

        assert new['devices'][NEW_ID]['adopted_from_device']['mask'] == '0x0020'

    def test_the_manufacturer_of_the_application_id_is_read_as_four_hex_digits(self, tmp_path):
        application = 'M-1A2B_A-0137-20-ABCD'

        new, _ = self.choose(tmp_path, application_id=application, application=application,
                             master=master_xml(('M-1A2B', 'Beta'), ('M-0A2B', 'Wrong'), ('M-001A', 'Wrong too')))

        assert new['devices'][NEW_ID]['manufacturer_name'] == 'Beta'

    def test_a_manufacturer_that_the_master_data_do_not_name_is_shown_by_its_number(self, tmp_path):
        application = 'M-1A2B_A-0137-20-ABCD'

        new, _ = self.choose(tmp_path, application_id=application, application=application)

        assert new['devices'][NEW_ID]['manufacturer_name'] == 'M-1A2B'

    def test_an_order_number_that_the_application_does_not_have_is_refused(self, tmp_path):
        with refused(AdoptionError) as caught:
            self.choose(tmp_path, order_number='NOPE')

        assert caught.value.args[0].values == {'order': 'NOPE'}

    def test_the_given_project_is_not_changed(self, tmp_path):
        raw = project()
        before = copy.deepcopy(raw)

        self.choose(tmp_path, raw)

        assert raw == before

    def test_a_refusal_changes_nothing(self, tmp_path):
        raw = project()
        before = copy.deepcopy(raw)

        with refused(AdoptionError):
            self.choose(tmp_path, raw, order_number='NOPE')

        assert raw == before


class TestMessages:
    @pytest.mark.parametrize('message', [not_loaded_message, identity_message])
    def test_a_message_is_a_translated_text(self, message):
        assert translated(message())


class TestAdoptionFromStored:
    @pytest.fixture
    def without_product(self, tmp_path):
        """A project in which the device 1.1.7 was taken over while no product file existed."""
        raw, _ = adoption_from_report(project(), ADDRESS, report(order_info='ORD1'), [tmp_path / 'empty'])
        assert raw['devices'][NEW_ID]['product_source'] == 'device'
        return raw

    @pytest.fixture
    def folder(self, tmp_path):
        write_product(tmp_path / 'products')
        return [tmp_path / 'products']

    @pytest.fixture
    def decoded(self, monkeypatch):
        """`decode_snapshot` and `captured_object_flags` need a complete reading; the tests answer them."""
        state = SimpleNamespace(values={'any': 'value'}, error=None, flags=None, fixed=frozenset(), decode_calls=[],
                                flag_calls=[], fixed_calls=[])

        def decode(app, snapshot, *, address, product_sha256):
            state.decode_calls.append((app.id, snapshot, address, product_sha256))
            if state.error:
                raise state.error
            return {'values': state.values}

        def captured(app, snapshot):
            state.flag_calls.append((app.id, snapshot))
            return state.flags

        def fixed(app):
            state.fixed_calls.append(app.id)
            return state.fixed

        monkeypatch.setattr(acquisition, 'captured_object_flags', captured)
        monkeypatch.setattr(acquisition, 'decode_snapshot', decode)
        monkeypatch.setattr(acquisition, 'fixed_flags', fixed)
        return state

    def test_the_product_data_are_added_to_the_device_without_a_reading(self, without_product, folder):
        new, messages = adoption_from_stored(without_product, NEW_ID, folder, None)

        device = new['devices'][NEW_ID]
        assert device['product_source'] == 'product' and device['application'] == APP
        assert device['manufacturer_name'] == 'Acme' and device['name'] == 'Product One'
        assert sorted(device['communication_object_ids']) == [NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2']
        assert all(translated(message) for message in messages)
        assert messages[-1].values['links'] == 0

    def test_the_given_project_is_not_changed(self, without_product, folder):
        before = copy.deepcopy(without_product)

        adoption_from_stored(without_product, NEW_ID, folder, None)

        assert without_product == before

    def test_the_identity_of_the_device_stays(self, without_product, folder):
        old = without_product['devices'][NEW_ID]
        old.update({'knx_serial_number': SERIAL, 'knx_identity': {'x': 1}, 'previous_knx_identities': [{'y': 2}],
                    'address_changes': [{'z': 3}], 'work_excluded': True, 'room': 'not kept'})

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, None)

        device = new['devices'][NEW_ID]
        assert (device['knx_serial_number'], device['knx_identity'], device['previous_knx_identities'],
                device['address_changes'], device['work_excluded']) == (SERIAL, {'x': 1}, [{'y': 2}], [{'z': 3}], True)
        assert 'room' not in device and device['profile_name'] == old['profile_name']

    def test_a_kept_key_that_the_device_lacks_is_not_added(self, without_product, folder):
        new, _ = adoption_from_stored(without_product, NEW_ID, folder, None)

        assert not {'knx_serial_number', 'knx_identity', 'previous_knx_identities', 'address_changes',
                    'work_excluded'} & set(new['devices'][NEW_ID])

    def test_a_kept_key_with_an_empty_value_is_kept(self, without_product, folder):
        without_product['devices'][NEW_ID]['work_excluded'] = False

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, None)

        assert new['devices'][NEW_ID]['work_excluded'] is False

    def test_the_order_info_of_the_device_chooses_the_product(self, without_product, tmp_path):
        write_product(tmp_path / 'two', products=TWO_PRODUCTS)
        without_product['devices'][NEW_ID]['adopted_from_device']['order_info'] = 'ORD2Y'

        new, _ = adoption_from_stored(without_product, NEW_ID, [tmp_path / 'two'], None)

        assert new['devices'][NEW_ID]['order_number'] == 'ORD2Y'
        assert new['devices'][NEW_ID]['adopted_from_device']['order_info'] == 'ORD2Y'

    def test_a_device_without_stored_order_info_is_adopted_with_an_empty_one(self, without_product, folder):
        del without_product['devices'][NEW_ID]['adopted_from_device']['order_info']

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, None)

        assert new['devices'][NEW_ID]['adopted_from_device']['order_info'] == ''

    def test_the_mask_and_the_program_come_from_the_stored_report(self, without_product, folder):
        without_product['devices'][NEW_ID]['adopted_from_device']['mask'] = '0x0020'

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, None)

        assert new['devices'][NEW_ID]['adopted_from_device'] == {
            'mask': '0x0020', 'application_number': 311, 'application_version': 32, 'order_info': 'ORD1'}

    def test_the_links_of_the_reading_become_links_of_the_objects(self, without_product, folder, decoded):
        snapshot = {'source_sha256': 'x', 'tables': {'links': [[1, '1/1/9'], ['2', '1/1/1']]}}

        new, messages = adoption_from_stored(without_product, NEW_ID, folder, snapshot)

        assert new['communication_objects'][NEW_ID + '/O-1_R-1']['group_address_links'] == ['1/1/9']
        assert new['communication_objects'][NEW_ID + '/O-2_R-2']['group_address_links'] == ['1/1/1']
        assert messages[-1].values['links'] == 2

    @pytest.mark.parametrize('snapshot', [
        {'source_sha256': 'x'}, {'source_sha256': 'x', 'tables': None}, {'source_sha256': 'x', 'tables': {}},
        {'source_sha256': 'x', 'tables': {'links': []}}, {},
    ], ids=safe_id)
    def test_a_reading_without_links_gives_a_device_without_links(self, without_product, folder, decoded, snapshot):
        new, messages = adoption_from_stored(without_product, NEW_ID, folder, snapshot)

        assert messages[-1].values['links'] == 0
        assert all(entry['group_address_links'] == [] for entry in new['communication_objects'].values()
                   if entry['device_id'] == NEW_ID)

    def test_the_reading_is_decoded_for_the_address_of_the_device_and_its_checksum(self, without_product, folder,
                                                                                    decoded):
        snapshot = {'source_sha256': 'abc', 'tables': {'links': []}}

        adoption_from_stored(without_product, NEW_ID, folder, snapshot)

        assert decoded.decode_calls == [(APP, snapshot, ADDRESS, 'abc')]

    def test_the_decoded_values_decide_which_objects_are_active(self, without_product, folder, decoded):
        decoded.values = {PARAMETER: '1'}

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, {'source_sha256': 'x'})

        assert len(new['devices'][NEW_ID]['communication_object_ids']) == 3

    def test_without_a_reading_the_defaults_of_the_product_decide(self, without_product, folder, decoded):
        decoded.values = {PARAMETER: '1'}

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, None)

        assert len(new['devices'][NEW_ID]['communication_object_ids']) == 2 and decoded.decode_calls == []

    @pytest.mark.parametrize('error', [ValueError('bad'), KeyError('x')], ids=safe_id)
    def test_a_reading_that_cannot_be_decoded_does_not_decide_the_objects(
            self, without_product, folder, decoded, error):
        decoded.error = error
        snapshot = {'source_sha256': 'x', 'tables': {'links': [[1, '1/1/9']]}}

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, snapshot)

        assert len(new['devices'][NEW_ID]['communication_object_ids']) == 2
        assert new['communication_objects'][NEW_ID + '/O-1_R-1']['group_address_links'] == ['1/1/9']

    def test_another_error_of_the_decoder_is_not_swallowed(self, without_product, folder, decoded):
        decoded.error = RuntimeError('unexpected')

        with pytest.raises(RuntimeError):
            adoption_from_stored(without_product, NEW_ID, folder, {'source_sha256': 'x'})

    def test_the_flags_of_the_reading_are_taken_over_and_reported(self, without_product, folder, decoded):
        decoded.flags = {1: {'read': True, 'write': False, 'communication': True, 'update': True,
                             'read_on_init': False, 'transmit': True}}

        new, messages = adoption_from_stored(without_product, NEW_ID, folder, {'source_sha256': 'x'})

        assert new['communication_objects'][NEW_ID + '/O-1_R-1']['flags'] == decoded.flags[1]
        assert new['communication_objects'][NEW_ID + '/O-2_R-2']['flags']['transmit'] is True  # not in the reading
        assert len(messages) == 3 and all(translated(message) for message in messages)  # replaced, result, flags
        assert decoded.flag_calls == [(APP, {'source_sha256': 'x'})] and decoded.fixed_calls == [APP]

    def test_a_flag_that_the_mask_does_not_store_keeps_the_value_of_the_project(self, without_product, folder, decoded):
        decoded.flags = {1: {'read': False, 'write': True, 'communication': True, 'update': True,
                             'read_on_init': False, 'transmit': False}}
        decoded.fixed = frozenset({'update'})

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, {'source_sha256': 'x'})

        assert new['communication_objects'][NEW_ID + '/O-1_R-1']['flags']['update'] is False

    def test_a_flag_that_the_mask_stores_takes_the_value_of_the_device(self, without_product, folder, decoded):
        decoded.flags = {1: {'read': False, 'write': True, 'communication': True, 'update': True,
                             'read_on_init': False, 'transmit': False}}

        new, _ = adoption_from_stored(without_product, NEW_ID, folder, {'source_sha256': 'x'})

        assert new['communication_objects'][NEW_ID + '/O-1_R-1']['flags']['update'] is True

    def test_a_reading_without_usable_flags_leaves_the_flags_of_the_product(self, without_product, folder, decoded):
        decoded.flags = None

        new, messages = adoption_from_stored(without_product, NEW_ID, folder, {'source_sha256': 'x'})

        assert new['communication_objects'][NEW_ID + '/O-1_R-1']['flags']['write'] is True and len(messages) == 2

    def test_without_a_reading_the_flags_are_not_asked_for(self, without_product, folder, decoded):
        adoption_from_stored(without_product, NEW_ID, folder, None)

        assert decoded.flag_calls == []

    @pytest.mark.parametrize('source', ['product', 'identity', None])
    def test_a_device_that_was_not_taken_over_from_the_bus_without_product_data_is_refused(
            self, without_product, folder, source):
        without_product['devices'][NEW_ID]['product_source'] = source

        with refused(AdoptionError) as caught:
            adoption_from_stored(without_product, NEW_ID, folder, None)

        assert caught.value.args[0].source.startswith('This device has its manufacturer data already')

    @pytest.mark.parametrize('info', [None, {}], ids=safe_id)
    def test_a_device_without_the_report_of_its_adoption_is_refused(self, without_product, folder, info):
        without_product['devices'][NEW_ID]['adopted_from_device'] = info

        with refused(AdoptionError):
            adoption_from_stored(without_product, NEW_ID, folder, None)

    def test_a_device_without_the_adoption_key_is_refused(self, without_product, folder):
        del without_product['devices'][NEW_ID]['adopted_from_device']

        with refused(AdoptionError):
            adoption_from_stored(without_product, NEW_ID, folder, None)

    def test_an_unknown_identifier_is_a_key_error(self, without_product, folder):
        with pytest.raises(KeyError):
            adoption_from_stored(without_product, 'c' * 32, folder, None)

    def test_the_manufacturer_of_the_stored_application_is_read_as_four_hex_digits(self, tmp_path):
        application = 'M-1A2B_A-0137-20-ABCD'
        stored, _ = adoption_from_report(project(), ADDRESS, report(program=ProgramVersion(0x1A2B, 311, 32)), [])
        write_product(tmp_path / 'products', application=application,
                      master=master_xml(('M-1A2B', 'Beta'), ('M-0A2B', 'Wrong'), ('M-001A', 'Wrong too')))

        new, _ = adoption_from_stored(stored, NEW_ID, [tmp_path / 'products'], None)

        assert new['devices'][NEW_ID]['application'] == application
        assert new['devices'][NEW_ID]['manufacturer_name'] == 'Beta'

    def test_a_manufacturer_that_the_master_data_do_not_name_is_shown_by_its_number(self, tmp_path):
        stored, _ = adoption_from_report(project(), ADDRESS, report(program=ProgramVersion(0x1A2B, 311, 32)), [])
        write_product(tmp_path / 'products', application='M-1A2B_A-0137-20-ABCD')

        new, _ = adoption_from_stored(stored, NEW_ID, [tmp_path / 'products'], None)

        assert new['devices'][NEW_ID]['manufacturer_name'] == 'M-1A2B'

    def test_without_a_reading_the_defaults_of_the_product_decide_which_objects_are_active(
            self, without_product, tmp_path):
        write_product(tmp_path / 'selector', xml=selector_xml())

        new, _ = adoption_from_stored(without_product, NEW_ID, [tmp_path / 'selector'], None)

        assert sorted(new['devices'][NEW_ID]['communication_object_ids']) == [
            NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-4_R-4']

    def test_a_reading_that_cannot_be_decoded_leaves_the_defaults_of_the_product_in_force(
            self, without_product, tmp_path, decoded):
        write_product(tmp_path / 'selector', xml=selector_xml())
        decoded.error = ValueError('bad')

        new, _ = adoption_from_stored(without_product, NEW_ID, [tmp_path / 'selector'], {'source_sha256': 'x'})

        assert sorted(new['devices'][NEW_ID]['communication_object_ids']) == [
            NEW_ID + '/O-1_R-1', NEW_ID + '/O-2_R-2', NEW_ID + '/O-4_R-4']

    def test_the_text_of_the_product_error_reaches_the_user(self, without_product, tmp_path):
        broken_product(tmp_path / 'products', 'broken.knxprod')

        with pytest.raises(AdoptionError) as caught:
            adoption_from_stored(without_product, NEW_ID, [tmp_path / 'products'], None)

        assert 'broken.knxprod' in str(caught.value) and isinstance(caught.value.__cause__, ProductDatabaseError)

    def test_a_missing_product_database_is_refused_and_names_application_and_version(self, without_product, tmp_path):
        with refused(AdoptionError) as caught:
            adoption_from_stored(without_product, NEW_ID, [tmp_path / 'none'], None)

        assert caught.value.args[0].values == {'number': 311, 'version': 32}

    def test_a_product_file_of_another_version_does_not_help(self, without_product, tmp_path):
        write_product(tmp_path / 'products', version=33)

        with refused(AdoptionError):
            adoption_from_stored(without_product, NEW_ID, [tmp_path / 'products'], None)

    def test_an_unreadable_product_file_without_a_match_is_refused(self, without_product, tmp_path):
        broken_product(tmp_path / 'products')

        with pytest.raises(AdoptionError):
            adoption_from_stored(without_product, NEW_ID, [tmp_path / 'products'], None)

    def test_the_refusal_for_an_unreadable_product_file_keeps_its_source_text(self, without_product, tmp_path):
        broken_product(tmp_path / 'products')

        with refused(AdoptionError):
            adoption_from_stored(without_product, NEW_ID, [tmp_path / 'products'], None)


class TestAdoptionFromIdentity:
    @staticmethod
    def identity_report(*, mask=0x091A, serial=SERIAL, address=ADDRESS, gateway=None, local=None, recorded_serial=None):
        recorded = {'address': address, 'serial_number': serial if recorded_serial is None else recorded_serial}
        return IdentityReport(mask, serial, recorded, '', gateway, local)

    @pytest.fixture(autouse=True)
    def attach(self, monkeypatch):
        """`attach_serial_identity` needs a complete recording and the mask store. The test records its use."""
        calls = []

        def fake(raw, identifier, identity):
            calls.append((identifier, identity))
            result = copy.deepcopy(raw)
            result['devices'][identifier]['knx_serial_number'] = identity['serial_number']
            return result

        monkeypatch.setattr(acquisition, 'attach_serial_identity', fake)
        return calls

    def test_a_coupler_is_described_by_mask_serial_number_and_address(self, attach):
        report_ = self.identity_report()

        new, messages = adoption_from_identity(project(), ADDRESS, report_)

        device = new['devices'][NEW_ID]
        assert device == {
            'name': 'Coupler (mask 0x091A)', 'hardware_name': 'Coupler (mask 0x091A)', 'order_number': '',
            'manufacturer_name': 'M-00C5', 'individual_address': ADDRESS, 'product_source': 'identity',
            'communication_object_ids': [], 'device_id': NEW_ID, 'profile_name': 'm_00c5_coupler_mask_0x091a_' + NEW_ID,
            'knx_serial_number': SERIAL}
        assert attach == [(NEW_ID, report_.identity)]
        assert messages == [identity_message()]

    def test_the_manufacturer_is_the_upper_case_start_of_the_serial_number(self):
        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(serial='00abcdef0123'))

        assert new['devices'][NEW_ID]['manufacturer_name'] == 'M-00AB'

    def test_the_given_project_is_not_changed(self):
        raw = project()
        before = copy.deepcopy(raw)

        adoption_from_identity(raw, ADDRESS, self.identity_report())

        assert raw == before

    def test_a_known_device_is_replaced_by_its_identifier_and_the_user_is_told(self):
        new, messages = adoption_from_identity(project(), '1.1.1', self.identity_report(address='1.1.1'),
                                               device_id=OLD_ID)

        assert new['devices'][OLD_ID]['product_source'] == 'identity' and len(new['devices']) == 2
        assert len(messages) == 2 and messages[-1] == identity_message()
        assert messages[0].values == {'name': 'Actuator', 'manufacturer': 'Acme', 'hardware': 'ACT'}

    def test_a_recording_of_another_address_is_refused(self):
        with refused(AdoptionError) as caught:
            adoption_from_identity(project(), ADDRESS, self.identity_report(address='1.1.9'))

        assert caught.value.args[0].values == {'recorded': '1.1.9', 'address': ADDRESS}

    def test_a_recording_without_an_address_is_refused(self):
        report_ = self.identity_report()
        del report_.identity['address']

        with refused(AdoptionError) as caught:
            adoption_from_identity(project(), ADDRESS, report_)

        assert caught.value.args[0].values == {'recorded': None, 'address': ADDRESS}

    def test_a_recording_with_another_serial_number_is_refused(self):
        with refused(AdoptionError) as caught:
            adoption_from_identity(project(), ADDRESS, self.identity_report(recorded_serial='00c5112233ab'))

        assert caught.value.args[0].source.startswith('The serial number of the report does not match')

    def test_the_address_is_checked_before_the_serial_number(self):
        report_ = self.identity_report(address='1.1.9', recorded_serial='00c5112233ab')

        with refused(AdoptionError) as caught:
            adoption_from_identity(project(), ADDRESS, report_)

        assert caught.value.args[0].source.startswith('The identity recording belongs to address')

    def test_a_matching_description_names_the_device_and_is_stored(self):
        gateway = description(address=ADDRESS, serial=SERIAL, name='IP Router X')

        new, messages = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        device = new['devices'][NEW_ID]
        assert device['name'] == 'IP Router X' and device['hardware_name'] == 'IP Router X'
        assert device['knxnetip_description'] == gateway and device['knxnetip_description'] is not gateway
        assert messages == [identity_message()]

    @pytest.mark.parametrize('name', ['', None])
    def test_a_description_without_a_name_gives_the_default_hardware_name(self, name):
        gateway = description(address=ADDRESS, serial=SERIAL, name=name)

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        assert new['devices'][NEW_ID]['hardware_name'] == 'Coupler (mask 0x091A)'
        assert 'knxnetip_description' in new['devices'][NEW_ID]

    def test_a_description_without_name_key_gives_the_default_hardware_name(self):
        gateway = description(address=ADDRESS, serial=SERIAL)
        del gateway['name']

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        assert new['devices'][NEW_ID]['hardware_name'] == 'Coupler (mask 0x091A)'

    @pytest.mark.parametrize('gateway, problem', [
        (description(address='1.1.9', serial=SERIAL), {'reported': '1.1.9', 'expected': ADDRESS}),
        (description(address=ADDRESS, serial='00c5112233ab'), {'reported': '00c5112233ab', 'expected': SERIAL}),
    ], ids=['other_address', 'other_serial'])
    def test_a_description_of_another_device_is_not_bound_and_the_user_is_told(self, gateway, problem):
        new, messages = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        device = new['devices'][NEW_ID]
        assert 'knxnetip_description' not in device and 'tunnel_addresses' not in device
        assert device['hardware_name'] == 'Coupler (mask 0x091A)'
        assert len(messages) == 2 and messages[-1] == identity_message() and translated(messages[0])
        assert translated(messages[0].values['problem']) and messages[0].values['problem'].values == problem

    def test_a_description_that_requires_secure_is_refused(self):
        gateway = description(address=ADDRESS, serial=SERIAL, tunnelling_required=True)

        with refused(AdoptionError):
            adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

    def test_a_description_that_requires_secure_routing_is_refused(self):
        gateway = description(address=ADDRESS, serial=SERIAL, routing_required=True)

        with refused(AdoptionError):
            adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

    def test_a_gateway_that_supports_secure_without_requiring_it_adds_a_notice(self):
        gateway = description(address=ADDRESS, serial=SERIAL, supports=True)

        new, messages = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        assert len(messages) == 2 and messages[-1] == identity_message() and translated(messages[0])
        assert 'knxnetip_description' in new['devices'][NEW_ID]

    def test_a_replacement_note_comes_before_the_notice_and_the_identity_message(self):
        gateway = description(address='1.1.1', serial=SERIAL, supports=True)

        _, messages = adoption_from_identity(project(), '1.1.1',
                                             self.identity_report(address='1.1.1', gateway=gateway), device_id=OLD_ID)

        assert len(messages) == 3 and messages[0].values == {
            'name': 'Actuator', 'manufacturer': 'Acme', 'hardware': 'ACT'} and messages[-1] == identity_message()

    def test_the_tunnel_addresses_of_the_local_identity_are_used_in_their_order(self):
        gateway = description(address=ADDRESS, serial=SERIAL, slots=('1.1.50', '1.1.51'))
        local = {'serial_number': SERIAL, 'additional_addresses': ['1.1.52', '1.1.51']}

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway, local=local))

        assert new['devices'][NEW_ID]['tunnel_addresses'] == ['1.1.52', '1.1.51']
        assert new['devices'][NEW_ID]['tunnel_addresses'] is not local['additional_addresses']

    def test_an_empty_list_of_the_local_identity_is_a_valid_answer(self):
        gateway = description(address=ADDRESS, serial=SERIAL, slots=('1.1.50',))
        local = {'serial_number': SERIAL, 'additional_addresses': []}

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway, local=local))

        assert new['devices'][NEW_ID]['tunnel_addresses'] == []

    @pytest.mark.parametrize('local', [
        {'serial_number': '00c5112233ab', 'additional_addresses': ['1.1.52']},
        {'serial_number': SERIAL, 'additional_addresses': None},
        {'serial_number': SERIAL},
        {'additional_addresses': ['1.1.52']},
        {},
        None,
    ], ids=safe_id)
    def test_without_a_usable_local_identity_the_slots_of_the_description_are_used_sorted(self, local):
        gateway = description(address=ADDRESS, serial=SERIAL, slots=('1.1.51', '1.1.50'))

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway, local=local))

        assert new['devices'][NEW_ID]['tunnel_addresses'] == ['1.1.50', '1.1.51']

    def test_a_description_without_slots_and_without_local_identity_has_no_tunnel_addresses(self):
        gateway = description(address=ADDRESS, serial=SERIAL, slots=())

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        assert 'tunnel_addresses' not in new['devices'][NEW_ID]

    def test_a_description_without_a_slot_list_has_no_tunnel_addresses(self):
        gateway = description(address=ADDRESS, serial=SERIAL)
        del gateway['tunnelling_slots']

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))

        assert 'tunnel_addresses' not in new['devices'][NEW_ID]

    def test_the_description_is_stored_as_a_copy(self):
        gateway = description(address=ADDRESS, serial=SERIAL, slots=('1.1.50',))

        new, _ = adoption_from_identity(project(), ADDRESS, self.identity_report(gateway=gateway))
        gateway['tunnelling_slots'].append({'address': '9.9.9'})

        assert new['devices'][NEW_ID]['knxnetip_description']['tunnelling_slots'] == [{'address': '1.1.50'}]

    def test_the_address_of_a_known_device_without_its_identifier_is_refused_as_an_adoption_error(self):
        with pytest.raises(AdoptionError):
            adoption_from_identity(project(), '1.1.1', self.identity_report(address='1.1.1'))

    def test_the_refusal_for_a_known_address_keeps_its_source_text(self):
        with refused(AdoptionError):
            adoption_from_identity(project(), '1.1.1', self.identity_report(address='1.1.1'))

    def test_an_unknown_identifier_is_an_adoption_error(self):
        with pytest.raises(AdoptionError):
            adoption_from_identity(project(), '1.1.1', self.identity_report(address='1.1.1'), device_id='c' * 32)

    def test_a_proof_that_the_serial_number_is_not_stable_is_an_adoption_error(self, monkeypatch):
        def refuse(raw, identifier, identity):
            raise ValueError('The serial number is not proven')

        monkeypatch.setattr(acquisition, 'attach_serial_identity', refuse)

        with pytest.raises(AdoptionError) as caught:
            adoption_from_identity(project(), ADDRESS, self.identity_report())

        assert str(caught.value) == 'The serial number is not proven'


class TestAdoptionForReport:
    def test_an_identity_report_is_adopted_as_an_identity_device(self, monkeypatch):
        monkeypatch.setattr(acquisition, 'attach_serial_identity', lambda raw, identifier, identity: raw)
        identity = IdentityReport(0x091A, SERIAL, {'address': ADDRESS, 'serial_number': SERIAL}, '', None, None)

        new, _ = adoption_for_report(project(), ADDRESS, identity, [])

        assert new['devices'][NEW_ID]['product_source'] == 'identity'

    def test_a_device_report_is_adopted_with_the_product_data(self, tmp_path):
        write_product(tmp_path)

        new, _ = adoption_for_report(project(), ADDRESS, report(), [tmp_path])

        assert new['devices'][NEW_ID]['product_source'] == 'product'

    def test_the_identifier_is_handed_on_for_both_kinds(self, tmp_path, monkeypatch):
        monkeypatch.setattr(acquisition, 'attach_serial_identity', lambda raw, identifier, identity: raw)
        identity = IdentityReport(0x091A, SERIAL, {'address': '1.1.1', 'serial_number': SERIAL}, '', None, None)
        write_product(tmp_path)

        by_identity, _ = adoption_for_report(project(), '1.1.1', identity, [], device_id=OLD_ID)
        by_report, _ = adoption_for_report(project(), '1.1.1', report(), [tmp_path], device_id=OLD_ID)

        assert by_identity['devices'][OLD_ID]['product_source'] == 'identity'
        assert by_report['devices'][OLD_ID]['product_source'] == 'product'
