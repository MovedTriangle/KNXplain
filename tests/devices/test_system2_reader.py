"""BCU2 reader: property program id, order id, management style and the tables of the simple or the LSM pointers."""
import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import refused
from configuration.fake_device import system2_device
from devices.classic_data import access_of, profile_of, run
from devices.mask_master import Device, isolated_masks, profile, resource_xml  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.errors import DeviceNotLoaded, UnsupportedLayout
from knxplain.devices.masks.system2 import reader

MASKS = (0x0020, 0x0021, 0x0025)
ORDER = b'ABCDEFGHIJ'


def style_profile(*resources):
    return profile(*resources, family='system2', model='Bcu2', definition='MV-0020', mask=0x0020)


def style_resource(space='StandardMemory', start=277, flavour='ManagementStyle_Bcu2'):
    return resource_xml('ManagementStyle', space, start=start, flavour=flavour)


def style_of(*resources, memory=None):
    return run(reader.management_style(Device(memory=memory or {}), style_profile(*resources)))


def device_with_order():
    device = system2_device()
    device.set_property(0, 15, ORDER, type_=0x04)
    return device


class TestReadProgram:
    @pytest.mark.parametrize('mask', MASKS, ids=safe_id)
    def test_the_program_id_comes_from_the_application_object_with_its_index(self, mask):
        device = system2_device(manufacturer=0x83, number=0x0102, version=4)

        found = run(reader.read_program(access_of(device), profile_of(mask)))

        assert found == (3, bytes([0, 0x83, 0x01, 0x02, 4]))

    def test_a_device_without_the_program_property_gives_the_bus_error(self):
        device = system2_device()
        del device.properties[3, 13]

        with pytest.raises(ManagementConnectionError):
            run(reader.read_program(access_of(device), profile_of(0x0020)))


class TestReadOrder:
    @pytest.mark.parametrize('mask', MASKS, ids=safe_id)
    def test_the_order_id_is_the_ten_bytes_of_the_device_object(self, mask):
        assert run(reader.read_order(access_of(device_with_order()), profile_of(mask))) == ORDER

    @pytest.mark.parametrize('size', (9, 11, 1))
    def test_an_order_id_of_another_length_is_refused(self, size):
        device = system2_device()
        device.set_property(0, 15, bytes(size), type_=0x04)

        with refused(UnsupportedLayout):
            run(reader.read_order(access_of(device), profile_of(0x0020)))


class TestLsmResources:
    """Where a mask declares a resource once per management style, the program id and the order id are the LSM ones."""

    @staticmethod
    def variants(name, length, **location):
        lsm = resource_xml(name, 'SystemProperty', start=0, length=length, style='lsm', **location)
        simple = resource_xml(name, 'SystemProperty', start=0, length=length, style='simple',
                              **{**location, 'pid': location['pid'] + 1})
        return style_profile(lsm, simple)

    def test_the_program_id_is_read_from_the_lsm_resource(self):
        found = self.variants('ApplicationId', 5, ref=3, pid=13)
        device = Device({(3, 13): bytes([0, 0x83, 0, 5, 2]), (3, 14): bytes([0, 0x01, 0, 1, 1])})

        assert run(reader.read_program(device, found)) == (3, bytes([0, 0x83, 0, 5, 2]))

    def test_the_order_id_is_read_from_the_lsm_resource(self):
        found = self.variants('DeviceOrderId', 10, ref=0, pid=15)
        device = Device({(0, 15): ORDER, (0, 16): b'0123456789'})

        assert run(reader.read_order(device, found)) == ORDER


class TestManagementStyle:
    @pytest.mark.parametrize('mask', (0x0020, 0x0021))
    def test_a_zero_user_save_pointer_keeps_lsm(self, mask):
        device = system2_device(style=b'\0')

        assert run(reader.management_style(access_of(device), profile_of(mask))) == 'lsm'

    @pytest.mark.parametrize('style', (b'\1', b'\2', b'\x10', b'\xff'), ids=safe_id)
    def test_a_nonzero_pointer_selects_simple_management(self, style):
        device = system2_device(style=style)

        assert run(reader.management_style(access_of(device), profile_of(0x0020))) == 'simple'

    def test_the_mask_0025_has_only_lsm(self):
        assert run(reader.management_style(access_of(system2_device()), profile_of(0x0025))) == 'lsm'

    def test_the_flavour_of_the_resource_decides_before_a_constant_is_looked_at(self):
        resource = style_resource('Constant', start=2)

        assert style_of(resource) == 'simple'

    def test_a_constant_two_without_the_flavour_is_lsm(self):
        assert style_of(style_resource('Constant', start=2, flavour=None)) == 'lsm'

    @pytest.mark.parametrize('flavour', (None, 'Other'), ids=safe_id)
    def test_a_constant_other_than_two_is_an_unknown_style(self, flavour):
        with refused(UnsupportedLayout):
            style_of(style_resource('Constant', start=1, flavour=flavour))

    def test_a_memory_resource_without_the_flavour_is_an_unknown_style(self):
        with refused(UnsupportedLayout):
            style_of(style_resource(flavour=None), memory={277: b'\2'})

    def test_a_missing_resource_is_refused(self):
        with refused(UnsupportedLayout):
            style_of()


class TestReadTables:
    @pytest.mark.parametrize('mask', MASKS, ids=safe_id)
    def test_an_lsm_device_gives_the_tables_of_the_lsm_pointers(self, mask):
        device = system2_device(own=0x1101, groups=(0x0801, 0x0802), links=((1, 1), (2, 2)))

        tables = run(reader.read_tables(access_of(device), profile_of(mask)))

        assert tables.address == bytes([3, 0x11, 0x01, 0x08, 0x01, 0x08, 0x02])
        assert tables.association == bytes([2, 1, 1, 2, 2])
        assert tables.pl is False

    def test_the_style_is_read_from_the_device_when_it_is_not_given(self):
        device = system2_device(style=b'\0')

        run(reader.read_tables(access_of(device), profile_of(0x0020)))

        assert 0x115 in [p.address for p in device.requests if hasattr(p, 'address')]

    def test_a_given_style_is_not_read_from_the_device(self):
        device = system2_device(style=b'\1')

        tables = run(reader.read_tables(access_of(device), profile_of(0x0020), style='lsm'))

        assert tables.association_location == 0x150
        assert 0x115 not in [p.address for p in device.requests if hasattr(p, 'address')]

    def test_the_simple_style_reads_the_legacy_pointers_and_needs_no_load_state(self):
        device = system2_device(style=b'\1', load_state=b'\0')

        tables = run(reader.read_tables(access_of(device), profile_of(0x0020)))

        assert tables.association_location == 0x100
        assert not [p for p in device.requests if type(p).__name__ == 'PropertyValueRead']

    def test_the_simple_style_differs_from_the_lsm_style_in_the_association_table(self):
        simple = run(reader.read_tables(access_of(system2_device()), profile_of(0x0020), style='simple'))
        lsm = run(reader.read_tables(access_of(system2_device()), profile_of(0x0020), style='lsm'))

        assert (simple.association_location, lsm.association_location) == (0x100, 0x150)

    @pytest.mark.parametrize('style', ('', 'LSM', 'Simple', 'other', 'lsm '), ids=safe_id)
    def test_a_style_that_is_neither_simple_nor_lsm_is_refused_before_any_read(self, style):
        device = system2_device()

        with pytest.raises(ValueError):
            run(reader.read_tables(access_of(device), profile_of(0x0020), style=style))

        assert device.requests == []

    @pytest.mark.parametrize('load_state', (b'\0', b'\2', b'\3', b'\4'), ids=safe_id)
    def test_an_lsm_device_with_an_application_that_is_not_loaded_is_refused(self, load_state):
        device = system2_device(load_state=load_state)

        with refused(DeviceNotLoaded):
            run(reader.read_tables(access_of(device), profile_of(0x0020)))

    @pytest.mark.parametrize(('index', 'name'), ((1, 'GroupAddressTableLoadStatus'),
                                                  (2, 'GroupAssociationTableLoadStatus')))
    def test_each_table_must_be_loaded_and_the_refusal_names_it(self, index, name):
        device = system2_device()
        device.set_property(index, 5, b'\0', type_=0x02)

        with refused(DeviceNotLoaded) as caught:
            run(reader.read_tables(access_of(device), profile_of(0x0020)))

        assert caught.value.args[0].values == {'name': name}

    def test_the_load_state_of_the_application_object_is_not_asked(self):
        device = system2_device()
        device.set_property(3, 5, b'\0', type_=0x02)

        tables = run(reader.read_tables(access_of(device), profile_of(0x0020)))

        assert tables.address[0] == 2

    def test_a_loaded_table_is_read_after_the_load_state_check_only(self):
        device = system2_device()
        device.set_property(1, 5, b'\0', type_=0x02)

        with refused(DeviceNotLoaded):
            run(reader.read_tables(access_of(device), profile_of(0x0020)))

        assert [p.address for p in device.requests if type(p).__name__ == 'MemoryRead'] == [0x115]
