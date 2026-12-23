"""cEMI server reader: the three properties of the cEMI server object (type 8), found through the object list."""
import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import refused
from devices.classic_data import io_list, profile_of, run
from devices.mask_master import Device, isolated_masks, negative  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.errors import UnsupportedLayout
from knxplain.devices.masks.cemi_server import reader

PROPERTIES = (('medium_type', 51, 2), ('communication_mode', 52, 1), ('medium_availability', 53, 2))


def server_device(types=(0, 8), index=1, medium=b'\x00\x02', mode=b'\x01', availability=b'\x01\x02', extra=None):
    properties = {(0, 71): io_list(types), (index, 51): medium, (index, 52): mode, (index, 53): availability}
    return Device(properties | (extra or {}))


def read(device):
    return run(reader.read_info(device, profile_of(0x0310)))


class TestReadInfo:
    def test_every_property_is_reported_with_its_raw_bytes_its_value_and_its_identifier(self):
        info = read(server_device(medium=b'\x01\x02', mode=b'\xfe', availability=b'\x03\x04'))

        assert info['properties'] == {
            'medium_type': {'raw': '0102', 'value': 0x0102, 'pid': 51},
            'communication_mode': {'raw': 'fe', 'value': 0xFE, 'pid': 52},
            'medium_availability': {'raw': '0304', 'value': 0x0304, 'pid': 53},
        }

    def test_the_report_has_only_the_object_index_and_the_properties(self):
        assert sorted(read(server_device())) == ['object_index', 'properties']

    def test_the_properties_are_reported_in_the_order_of_the_standard(self):
        assert list(read(server_device())['properties']) == [name for name, _, _ in PROPERTIES]

    @pytest.mark.parametrize('types', ((0, 8), (0, 1, 8), (0, 1, 2, 3, 8, 9)), ids=safe_id)
    def test_the_index_of_the_server_object_comes_from_the_object_list(self, types):
        index = types.index(8)

        info = read(server_device(types=types, index=index))

        assert info['object_index'] == index
        assert info['properties']['medium_type']['pid'] == 51

    def test_the_first_cemi_server_object_is_used(self):
        device = server_device(types=(0, 8, 8), index=1, medium=b'\x00\x01',
                               extra={(2, 51): b'\x00\x09', (2, 52): b'\x09', (2, 53): b'\x00\x09'})

        assert read(device)['properties']['medium_type']['value'] == 1

    def test_the_properties_are_asked_one_after_the_other_at_the_object_index(self):
        device = server_device(types=(0, 1, 8), index=2)

        read(device)

        assert [call[1:3] for call in device.calls if call[0] == 'property' and call[1] == 2] == [
            (2, 51), (2, 52), (2, 53)]
        assert not [call for call in device.calls if call[1] == 8]

    def test_a_device_without_a_cemi_server_object_is_refused(self):
        with refused(UnsupportedLayout):
            read(server_device(types=(0, 1, 2), index=1))

    def test_a_device_that_refuses_the_object_list_is_scanned_by_object_type(self):
        device = Device({(0, 71): negative(), (0, 1): b'\x00\x00', (1, 1): b'\x00\x08', (2, 1): None,
                         (1, 51): b'\x00\x02', (1, 52): b'\x01', (1, 53): b'\x00\x02'})

        assert read(device)['object_index'] == 1

    @pytest.mark.parametrize(('name', 'pid', 'width'), PROPERTIES, ids=safe_id)
    @pytest.mark.parametrize('delta', (-1, 1))
    def test_a_property_of_the_wrong_width_is_refused(self, name, pid, width, delta):
        device = server_device(extra={(1, pid): bytes(width + delta)})

        with refused(UnsupportedLayout):
            read(device)

    @pytest.mark.parametrize(('name', 'pid', 'width'), PROPERTIES, ids=safe_id)
    def test_a_property_that_the_device_refuses_stops_the_reading(self, name, pid, width):
        device = server_device(extra={(1, pid): negative()})

        with pytest.raises(ManagementConnectionError):
            read(device)

    def test_the_reading_stops_at_the_first_wrong_width(self):
        device = server_device(extra={(1, 51): bytes(3)})

        with refused(UnsupportedLayout):
            read(device)

        assert (1, 52) not in [call[1:3] for call in device.calls if call[0] == 'property']
