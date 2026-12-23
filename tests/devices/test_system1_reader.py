"""BCU1 reader: the four-byte program id and the byte tables, read from a System 1 device in memory."""
import pytest

from configuration.fake_device import system1_device
from devices.classic_data import access_of, profile_of, run
from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import filter_table
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.system1 import reader

APPLICATION_MASKS = (0x0010, 0x0011, 0x0012, 0x0013, 0x1011, 0x1012, 0x1013)
PL_MASKS = (0x1011, 0x1012, 0x1013)


class TestReadProgram:
    @pytest.mark.parametrize('mask', APPLICATION_MASKS, ids=safe_id)
    def test_the_program_id_is_the_four_bytes_behind_a_zero_byte(self, mask):
        device = system1_device(manufacturer=0x83, number=0x0102, version=4)

        index, data = run(reader.read_program(access_of(device), profile_of(mask)))

        assert data == bytes([0, 0x83, 0x01, 0x02, 4])
        assert index is None

    def test_the_program_id_is_read_from_the_application_id_address(self):
        device = system1_device()
        device.poke(0x104, bytes([0x01, 0x23, 0x45, 0x06]))

        _, data = run(reader.read_program(access_of(device), profile_of(0x0010)))

        assert data == bytes([0, 0x01, 0x23, 0x45, 0x06])
        assert [(p.address, p.count) for p in device.requests if hasattr(p, 'count') and hasattr(p, 'address')] == [
            (0x104, 4)]


class TestReadTables:
    @pytest.mark.parametrize('mask', APPLICATION_MASKS, ids=safe_id)
    def test_the_tables_hold_the_raw_bytes_and_their_places(self, mask):
        device = system1_device(own=0x1101, groups=(0x0801, 0x0802), links=((1, 1), (2, 2)))

        tables = run(reader.read_tables(access_of(device), profile_of(mask)))

        assert tables.address == bytes([3, 0x11, 0x01, 0x08, 0x01, 0x08, 0x02])
        assert tables.association == bytes([2, 1, 1, 2, 2])
        assert (tables.address_location, tables.association_location) == (0x116, 0x150)

    @pytest.mark.parametrize('mask', PL_MASKS, ids=safe_id)
    def test_a_powerline_mask_reads_the_tables_as_powerline_tables(self, mask):
        device = system1_device(groups=(0x8801,))

        tables = run(reader.read_tables(access_of(device), profile_of(mask)))

        assert tables.pl is True
        assert tables.decode().group_addresses == ('1/0/1',)

    @pytest.mark.parametrize('mask', (0x0010, 0x0011, 0x0012, 0x0013), ids=safe_id)
    def test_a_twisted_pair_mask_reads_the_tables_as_plain_tables(self, mask):
        tables = run(reader.read_tables(access_of(system1_device()), profile_of(mask)))

        assert tables.pl is False

    def test_the_responder_flag_of_a_powerline_group_address_is_not_part_of_the_address(self):
        device = system1_device(groups=(0x8801,))
        powerline = run(reader.read_tables(access_of(device), profile_of(0x1011))).decode()
        plain = run(reader.read_tables(access_of(device), profile_of(0x0010))).decode()

        assert powerline.group_addresses == ('1/0/1',)
        assert plain.group_addresses != ('1/0/1',)

    def test_the_decoded_tables_name_the_own_address_the_groups_and_the_links(self):
        device = system1_device(own=0x1101, groups=(0x0801, 0x0802), links=((1, 1), (2, 2)))

        tables = run(reader.read_tables(access_of(device), profile_of(0x0010))).decode()

        assert tables.own_address == '1.1.1'
        assert tables.group_addresses == ('1/0/1', '1/0/2')
        assert tables.links == {(1, '1/0/1'), (2, '1/0/2')}

    def test_a_table_that_changes_its_length_is_refused(self):
        device = system1_device()
        device.change_on(lambda payload: getattr(payload, 'address', None) == 0x116 and payload.count > 1, 1,
                         lambda: device.poke(0x116, bytes([5])))

        with pytest.raises(UnsupportedLayout):
            run(reader.read_tables(access_of(device), profile_of(0x0010)))


class TestFilterTable:
    def test_the_filter_reader_of_the_router_memory_is_part_of_the_family_reader(self):
        assert reader.read_filter is filter_table.read_filter
