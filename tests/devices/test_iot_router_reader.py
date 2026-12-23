"""IoT router reader: the network resources of the router, without Point API group objects or classic memory probes."""

from configuration.conftest import refused
from devices.classic_data import Coap, json_answer, profile_of, run
from devices.mask_master import isolated_masks  # noqa: F401
from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.iot_router import reader

PATHS = {
    'serial_number': '/dev/sn', 'individual_address': '/dev/ia', 'manufacturer': '/dev/mid', 'model': '/dev/model',
    'multicast_address': '/p/netip/mcast', 'ttl': '/p/netip/ttl',
    'ip_assignment_method': '/p/netip/ipassignmentmethod', 'ip_address': '/p/netip/ipaddress',
    'subnet_mask': '/p/netip/subnetmask', 'default_gateway': '/p/netip/defaultgateway',
}


def router():
    return Coap({path: json_answer(f'"{name}"') for name, path in PATHS.items()})


class TestReadInfo:
    def test_the_ten_network_resources_are_requested_as_json_in_order(self):
        coap = router()

        run(reader.read_info(coap, profile_of(0x6900)))

        assert coap.requests == [(path, 50) for path in PATHS.values()]

    def test_every_resource_is_reported_under_its_name(self):
        info = run(reader.read_info(router(), profile_of(0x6900)))

        assert list(info['resources']) == list(PATHS)
        assert [entry['value'] for entry in info['resources'].values()] == list(PATHS)
        assert [entry['path'] for entry in info['resources'].values()] == list(PATHS.values())

    def test_the_report_says_that_nothing_was_written(self):
        info = run(reader.read_info(router(), profile_of(0x6900)))

        assert (info['transport'], info['written']) == ('coap', False)

    def test_no_table_of_the_point_api_is_asked(self):
        coap = router()

        run(reader.read_info(coap, None))

        assert {accept for _, accept in coap.requests} == {50}
        assert not [path for path, _ in coap.requests if path.startswith('/fp')]

    def test_a_session_without_get_resource_is_refused(self):
        with refused(UnsupportedMask):
            run(reader.read_info(object(), profile_of(0x6900)))

    def test_a_resource_in_another_format_stops_the_reading(self):
        coap = router()
        coap.answers['/dev/ia'] = (40, b'')

        with refused(UnsupportedLayout):
            run(reader.read_info(coap, None))

        assert coap.requests == [('/dev/sn', 50), ('/dev/ia', 50)]
