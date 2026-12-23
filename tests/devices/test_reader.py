"""Reading a device: the descriptor first, then the procedures of the mask family that the profile selects."""
import importlib
from types import SimpleNamespace

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.management.procedures import dmp_interface_object_read_r, dmp_mem_read_r_co
from xknx.telegram import apci

from configuration.conftest import refused
from devices.bus_fakes import FakeDevice, isolated_masters, program_device, run, system1_device
from downloads.ids import safe_id
from knxplain.devices import reader
from knxplain.devices.masks import inventory
from knxplain.devices.masks.access import DeviceAccess
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.model import MaskProfile
from knxplain.devices.reader import ProgramVersion

pytestmark = pytest.mark.usefixtures('isolated_masters')

DESCRIPTOR_V1 = bytes.fromhex('01000000000000000000')
DESCRIPTOR_V2 = bytes.fromhex('01000001000000000000')


class RecordingReader:
    """A family reader that records its calls and returns the prepared answers."""

    def __init__(self, **answers):
        self.answers = answers
        self.calls = []

    def __getattr__(self, name):
        if name not in self.answers:
            raise AttributeError(name)

        async def procedure(*arguments):
            self.calls.append((name, *arguments))
            return self.answers[name]
        return procedure


def use_reader(monkeypatch, family, **answers):
    fake = RecordingReader(**answers)
    monkeypatch.setitem(reader.READERS, family, fake)
    return fake


def profile_of(mask, *capabilities, family='system1'):
    """A profile that declares only the given capabilities, for the choice of the procedure."""
    return MaskProfile(mask, None, family, capabilities=frozenset(capabilities))


def device_300(descriptor=DESCRIPTOR_V1):
    device = FakeDevice(mask=0x0300)
    device.set_property(0, 72, descriptor, type_=0x04)
    return device


class TestSelectedProfile:
    def test_a_mask_number_is_resolved_through_the_catalog(self):
        profile = reader.selected_profile(0x0020)

        assert (profile.mask, profile.family) == (0x0020, 'system2')

    def test_a_resolved_profile_is_returned_as_it_is(self):
        profile = profile_of(0x0020, 'order_info')

        assert reader.selected_profile(profile) is profile

    @pytest.mark.parametrize('mask', [-1, 0x10000, '0x20', None, 1.0, True], ids=safe_id)
    def test_a_value_that_is_no_mask_number_is_refused(self, mask):
        with refused(UnsupportedMask):
            reader.selected_profile(mask)


class TestAccessFor:
    def test_the_access_uses_the_connection_and_the_xknx_read_procedures(self):
        connection = object()

        access = reader.access_for(connection)

        assert isinstance(access, DeviceAccess)
        assert access.connection is connection
        assert access.property_read is dmp_interface_object_read_r
        assert access.memory_read is dmp_mem_read_r_co


class TestReadDeviceMask:
    @pytest.mark.parametrize('mask', [0x0010, 0x0701, 0x07B0], ids=safe_id)
    def test_the_mask_version_is_the_answer_to_the_descriptor_request(self, mask):
        device = FakeDevice(mask=mask)

        assert run(reader.read_device_mask(device)) == mask
        assert [type(p) for p in device.requests] == [apci.DeviceDescriptorRead]
        assert device.requests[0].descriptor == 0


class TestResolveLiveProfile:
    def test_a_mask_without_descriptor_variants_is_resolved_without_a_bus_request(self):
        device = FakeDevice(mask=0x0020)

        profile = run(reader.resolve_live_profile(device, 0x0020))

        assert (profile.mask, profile.definition_id) == (0x0020, 'MV-0020')
        assert device.requests == []

    @pytest.mark.parametrize('descriptor, definition', [
        (DESCRIPTOR_V1, 'MV-0300-01000000000000000000'), (DESCRIPTOR_V2, 'MV-0300-01000001000000000000'),
    ], ids=safe_id)
    def test_system_300_is_resolved_by_the_live_management_descriptor(self, descriptor, definition):
        device = device_300(descriptor)

        profile = run(reader.resolve_live_profile(device, 0x0300))

        assert profile.definition_id == definition
        assert [(p.object_index, p.property_id) for p in device.requests] == [(0, 72)]

    def test_the_given_catalog_resolves_the_mask(self):
        catalog = SimpleNamespace(resolved=[], resolve=lambda mask: catalog.resolved.append(mask) or profile_of(mask))

        profile = run(reader.resolve_live_profile(FakeDevice(), 0x0020, catalog))

        assert catalog.resolved == [0x0020] and profile.mask == 0x0020

    def test_the_given_catalog_resolves_the_live_variant_too(self):
        calls = []

        class Catalog(MaskCatalog):
            def resolve(self, mask, **options):
                calls.append((mask, options))
                return super().resolve(mask, **options)

        profile = run(reader.resolve_live_profile(device_300(), 0x0300, Catalog()))

        assert calls == [(0x0300, {}), (0x0300, {'management_descriptor': DESCRIPTOR_V1})]
        assert profile.management_descriptor == DESCRIPTOR_V1.hex()

    def test_a_device_that_does_not_report_ten_descriptor_bytes_is_refused(self):
        device = device_300(bytes(9))

        with refused():
            run(reader.resolve_live_profile(device, 0x0300))


class TestProfileForRead:
    def test_a_resolved_profile_is_used_without_a_bus_request(self):
        device = FakeDevice(mask=0x0300)
        profile = profile_of(0x0300, 'management_descriptor')

        assert run(reader.profile_for_read(device, profile)) is profile
        assert device.requests == []

    def test_a_mask_number_with_descriptor_variants_is_resolved_live(self):
        profile = run(reader.profile_for_read(device_300(DESCRIPTOR_V2), 0x0300))

        assert profile.definition_id == 'MV-0300-01000001000000000000'

    @pytest.mark.parametrize('mask', [0x0010, 0x0020, 0x0701], ids=safe_id)
    def test_a_mask_number_without_descriptor_variants_needs_no_bus_request(self, mask):
        device = FakeDevice(mask=mask)

        profile = run(reader.profile_for_read(device, mask))

        assert profile.mask == mask
        assert device.requests == []

    def test_the_resolved_variant_is_a_profile_that_needs_no_second_resolution(self):
        device = device_300()
        profile = run(reader.profile_for_read(device, 0x0300))

        assert run(reader.profile_for_read(device, profile)) is profile
        assert len(device.requests) == 1


class TestReadFamilyDetails:
    def test_a_filter_table_mask_returns_the_filter_of_its_family_reader(self, monkeypatch):
        fake = use_reader(monkeypatch, 'system1', read_filter=b'filter')
        device = FakeDevice()
        profile = profile_of(0x0900, 'filter_table')

        details = run(reader.read_family_details(device, profile))

        assert details == {'filter_table': b'filter'}
        [(name, access, used)] = fake.calls
        assert (name, used, access.connection) == ('read_filter', profile, device)

    @pytest.mark.parametrize('capability, procedure', [('cemi_server_info', 'cemi_server'), ('dummy', 'dummy')])
    def test_a_server_or_dummy_mask_returns_the_info_of_its_reader(self, monkeypatch, capability, procedure):
        fake = use_reader(monkeypatch, procedure, read_info={'what': procedure})
        device = FakeDevice()
        profile = profile_of(0x0310, capability, family=procedure)

        details = run(reader.read_family_details(device, profile))

        assert details == {'what': procedure}
        [(name, access, used)] = fake.calls
        assert (name, used, access.connection) == ('read_info', profile, device)

    def test_an_iot_mask_gets_the_connection_itself_from_the_reader_of_its_family(self, monkeypatch):
        fake = RecordingReader(read_info={'iot': True})
        requested = []

        def fake_import(name):
            requested.append(name)
            return fake

        monkeypatch.setattr(importlib, 'import_module', fake_import)
        device = FakeDevice()
        profile = profile_of(0x6800, 'iot_resources', family='iot_point_api')

        details = run(reader.read_family_details(device, profile))

        assert details == {'iot': True}
        assert requested == ['knxplain.devices.masks.iot_point_api.reader']
        assert fake.calls == [('read_info', device, profile)]

    def test_a_mask_without_family_details_returns_an_empty_dictionary(self):
        assert run(reader.read_family_details(FakeDevice(), 0x0020)) == {}

    def test_the_filter_table_wins_over_the_other_capabilities(self, monkeypatch):
        use_reader(monkeypatch, 'system1', read_filter='filter', read_info='info')
        profile = profile_of(0x0900, 'filter_table', 'cemi_server_info', 'dummy', 'iot_resources')

        assert run(reader.read_family_details(FakeDevice(), profile)) == {'filter_table': 'filter'}

    def test_the_cemi_and_dummy_capabilities_win_over_iot_resources(self, monkeypatch):
        use_reader(monkeypatch, 'system1', read_info={'info': 1})
        profile = profile_of(0x0900, 'dummy', 'iot_resources')

        assert run(reader.read_family_details(FakeDevice(), profile)) == {'info': 1}

    def test_a_system_300_mask_number_is_resolved_live_first(self, monkeypatch):
        fake = use_reader(monkeypatch, 'system300')

        assert run(reader.read_family_details(device_300(), 0x0300)) == {}
        assert fake.calls == []


class TestReadOrderInfo:
    @pytest.mark.parametrize('mask', [0x0010, 0x0900, 0x0001], ids=safe_id)
    def test_a_mask_without_order_info_is_refused(self, mask):
        with refused(UnsupportedMask):
            run(reader.read_order_info(FakeDevice(), mask))

    @pytest.mark.parametrize('mask', [0x0705, 0x07B0], ids=safe_id)
    def test_these_masks_read_the_order_info_property_of_the_device_object(self, monkeypatch, mask):
        fake = use_reader(monkeypatch, 'system7', read_order=b'family')
        use_reader(monkeypatch, 'system_b', read_order=b'family')
        device = FakeDevice(mask=mask)
        device.set_property(0, 15, b'ORDER 1')

        order = run(reader.read_order_info(device, mask))

        assert order == 'ORDER 1'
        assert fake.calls == []

    @pytest.mark.parametrize('mask, family', [(0x0020, 'system2'), (0x2705, 'system7'), (0x17B0, 'system_b')],
                             ids=safe_id)
    def test_other_masks_read_the_order_info_with_the_procedure_of_their_family(self, monkeypatch, mask, family):
        fake = use_reader(monkeypatch, family, read_order=b'ORDER 2')
        device = FakeDevice(mask=mask)

        order = run(reader.read_order_info(device, mask))

        assert order == 'ORDER 2'
        [(name, access, profile)] = fake.calls
        assert (name, profile.mask, access.connection) == ('read_order', mask, device)

    def test_only_printable_ascii_characters_stay(self, monkeypatch):
        use_reader(monkeypatch, 'system2', read_order=b'\x1fA\x20B~C\x7fD\xffE\x00')

        assert run(reader.read_order_info(FakeDevice(), 0x0020)) == 'A B~CDE'

    @pytest.mark.parametrize('mask', [0x0705, 0x07B0], ids=safe_id)
    def test_a_device_that_refuses_the_property_has_an_empty_order_info(self, mask):
        assert run(reader.read_order_info(FakeDevice(mask=mask), mask)) == ''

    def test_a_family_procedure_that_fails_with_a_connection_error_has_an_empty_order_info(self, monkeypatch):
        class Failing:
            async def read_order(self, access, profile):
                raise ManagementConnectionError('no answer')

        monkeypatch.setitem(reader.READERS, 'system2', Failing())

        assert run(reader.read_order_info(FakeDevice(), 0x0020)) == ''

    def test_another_error_is_not_swallowed(self, monkeypatch):
        class Failing:
            async def read_order(self, access, profile):
                raise ValueError('broken')

        monkeypatch.setitem(reader.READERS, 'system2', Failing())

        with pytest.raises(ValueError):
            run(reader.read_order_info(FakeDevice(), 0x0020))

    def test_a_resolved_profile_of_these_masks_reads_the_property_too(self):
        device = FakeDevice(mask=0x0705)
        device.set_property(0, 15, b'AB')

        assert run(reader.read_order_info(device, MaskCatalog().resolve(0x0705))) == 'AB'


class TestLiveProfileOfTheReads:
    """System 300 masks need the connection to learn their live descriptor before any procedure is chosen."""

    def live_definition(self, monkeypatch, call, **answers):
        fake = use_reader(monkeypatch, 'system300', **answers)

        run(call(device_300(DESCRIPTOR_V2), 0x0300))

        [(_name, _access, profile)] = fake.calls
        return profile.definition_id

    def test_the_order_info_is_read_for_the_live_variant(self, monkeypatch):
        definition = self.live_definition(monkeypatch, reader.read_order_info, read_order=b'ORDER')

        assert definition == 'MV-0300-01000001000000000000'

    def test_the_program_is_read_for_the_live_variant(self, monkeypatch):
        definition = self.live_definition(monkeypatch, reader.read_application_program, read_program=None)

        assert definition == 'MV-0300-01000001000000000000'

    def test_the_raw_tables_are_read_for_the_live_variant(self, monkeypatch):
        definition = self.live_definition(monkeypatch, reader.read_raw_tables, read_tables='raw')

        assert definition == 'MV-0300-01000001000000000000'

    def test_the_family_details_are_read_for_the_live_variant(self, monkeypatch):
        fake = use_reader(monkeypatch, 'system300')
        device = device_300(DESCRIPTOR_V2)

        run(reader.read_family_details(device, 0x0300))

        assert fake.calls == []
        assert [(p.object_index, p.property_id) for p in device.requests] == [(0, 72)]


class TestProgramVersion:
    def test_the_values_are_listed_by_name(self):
        assert ProgramVersion(0x83, 5, 2).as_dict() == {'manufacturer': 0x83, 'number': 5, 'version': 2}

    def test_a_version_is_immutable(self):
        with pytest.raises(AttributeError):
            ProgramVersion(1, 2, 3).number = 4


class TestReadApplicationProgram:
    def test_the_index_and_the_program_version_are_decoded_from_the_five_bytes(self, monkeypatch):
        use_reader(monkeypatch, 'system2', read_program=(3, bytes([0x01, 0x83, 0x12, 0x34, 0x56])))

        found = run(reader.read_application_program(FakeDevice(), 0x0020))

        assert found == (3, ProgramVersion(0x0183, 0x1234, 0x56))

    def test_a_device_without_a_program_gives_none(self, monkeypatch):
        use_reader(monkeypatch, 'system2', read_program=None)

        assert run(reader.read_application_program(FakeDevice(), 0x0020)) is None

    def test_the_procedure_of_the_family_gets_the_access_and_the_profile(self, monkeypatch):
        fake = use_reader(monkeypatch, 'system2', read_program=None)
        device = FakeDevice()

        run(reader.read_application_program(device, 0x0020))

        [(name, access, profile)] = fake.calls
        assert (name, profile.mask, access.connection) == ('read_program', 0x0020, device)

    @pytest.mark.parametrize('mask', [0x0900, 0x0310, 0x0001], ids=safe_id)
    def test_a_mask_without_program_identity_is_refused_before_any_read(self, monkeypatch, mask):
        fake = use_reader(monkeypatch, MaskCatalog().resolve(mask).family, read_program=(0, bytes(5)))

        with refused(UnsupportedMask):
            run(reader.read_application_program(FakeDevice(), mask))

        assert fake.calls == []

    def test_a_real_device_reports_its_program(self):
        found = run(reader.read_application_program(program_device(manufacturer=0x83, number=5, version=2), 0x0020))

        assert found == (3, ProgramVersion(0x83, 5, 2))

    def test_a_system_1_device_reports_its_program(self):
        device = system1_device(manufacturer=0x83, number=0x0102, version=4)

        found = run(reader.read_application_program(device, 0x0010))

        assert found[1] == ProgramVersion(0x83, 0x0102, 4)


class TestReadProgramVersion:
    def test_the_version_without_the_index_is_returned(self, monkeypatch):
        use_reader(monkeypatch, 'system2', read_program=(3, bytes([0, 0x83, 0, 5, 2])))

        assert run(reader.read_program_version(FakeDevice(), 0x0020)) == ProgramVersion(0x83, 5, 2)

    def test_a_device_without_a_program_has_no_version(self, monkeypatch):
        use_reader(monkeypatch, 'system2', read_program=None)

        assert run(reader.read_program_version(FakeDevice(), 0x0020)) is None

    def test_an_index_of_zero_does_not_hide_the_version(self, monkeypatch):
        use_reader(monkeypatch, 'system2', read_program=(0, bytes([0, 0x83, 0, 5, 2])))

        assert run(reader.read_program_version(FakeDevice(), 0x0020)) == ProgramVersion(0x83, 5, 2)


class TestReadTables:
    def test_the_raw_tables_come_from_the_procedure_of_the_family(self, monkeypatch):
        fake = use_reader(monkeypatch, 'system1', read_tables='raw')
        device = FakeDevice()

        assert run(reader.read_raw_tables(device, 0x0010)) == 'raw'
        [(name, access, profile)] = fake.calls
        assert (name, profile.mask, access.connection) == ('read_tables', 0x0010, device)

    @pytest.mark.parametrize('mask', [0x0900, 0x0310, 0x0001, 0x2920], ids=safe_id)
    def test_a_mask_without_tables_is_refused_before_any_read(self, monkeypatch, mask):
        fake = use_reader(monkeypatch, MaskCatalog().resolve(mask).family, read_tables='raw')

        with refused(UnsupportedMask):
            run(reader.read_raw_tables(FakeDevice(), mask))

        assert fake.calls == []

    def test_the_decoded_tables_are_the_decoding_of_the_raw_tables(self, monkeypatch):
        raw = SimpleNamespace(decode=lambda: 'decoded')
        use_reader(monkeypatch, 'system1', read_tables=raw)

        assert run(reader.read_tables(FakeDevice(), 0x0010)) == 'decoded'

    def test_a_system_1_device_gives_its_group_addresses_and_links(self):
        device = system1_device(own=0x1101, groups=(0x0801, 0x0802), links=((1, 1), (2, 2)))

        tables = run(reader.read_tables(device, 0x0010))

        assert tables.own_address == '1.1.1'
        assert tables.group_addresses == ('1/0/1', '1/0/2')
        assert tables.links == {(1, '1/0/1'), (2, '1/0/2')}

    def test_the_raw_tables_of_a_system_1_device_keep_the_layout(self):
        raw = run(reader.read_raw_tables(system1_device(), 0x0010))

        assert raw.decode().group_addresses == ('1/0/1',)


class TestReaders:
    def test_the_standard_property_identifiers(self):
        assert (reader.PID_OBJECT_TYPE, reader.PID_TABLE_REFERENCE, reader.PID_TABLE, reader.PID_MAX_APDU_LENGTH) == (
            1, 7, 23, 56)
        assert reader.PID_ORDER_INFO == 15

    def test_every_family_with_a_procedure_has_a_reader(self):
        catalog = MaskCatalog()
        needed = set()
        for identifier, definition in inventory.DEFINITIONS.items():
            profile = catalog.resolve(int(identifier.split('-')[1], 16),
                                      management_descriptor=definition.MANAGEMENT_DESCRIPTOR)
            if profile.capabilities & {'filter_table', 'cemi_server_info', 'dummy', 'tables', 'program_identity',
                                       'order_info'}:
                needed.add(profile.family)

        assert needed <= set(reader.READERS)
        assert needed == set(reader.READERS)
