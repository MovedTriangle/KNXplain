"""IoT router resources; no Point API group-object or classic memory probes."""
from knxplain.devices.masks.iot_point_api.reader import read_resources

RESOURCES = {
    'serial_number': '/dev/sn', 'individual_address': '/dev/ia',
    'manufacturer': '/dev/mid', 'model': '/dev/model',
    'multicast_address': '/p/netip/mcast', 'ttl': '/p/netip/ttl',
    'ip_assignment_method': '/p/netip/ipassignmentmethod',
    'ip_address': '/p/netip/ipaddress', 'subnet_mask': '/p/netip/subnetmask',
    'default_gateway': '/p/netip/defaultgateway',
}


async def read_info(transport, profile):
    return await read_resources(transport, RESOURCES)
