"""Shared builders for commissioning tests: a small valid project, fresh identity readings and a journal."""
import copy
from contextlib import contextmanager

import pytest

from knxplain import i18n
from knxplain.i18n import Translated, using_language
from knxplain.projects.format import META_KEY

DEVICE = 'a' * 32       # switch actuator 1.1.4, ordinary device with application
NEIGHBOUR = 'b' * 32    # push button 1.1.7 on the same line
COUPLER = 'c' * 32      # line coupler 1.1.0, identity device without application
OTHER_LINE = 'd' * 32   # device on line 1.2, makes 1.2.0 a used line
SERIAL = '0083a1b2c3d4'
COUPLER_SERIAL = '00fa11223344'
MASK = 0x07B0
PROGRAM = {'manufacturer': 0x83, 'number': 0xB0, 'version': 0x32}


def device(device_id, address, serial, **changes):
    row = {'device_id': device_id, 'individual_address': address, 'profile_name': f'mdt_akk_{device_id}',
           'name': f'Device {address}', 'communication_object_ids': [], 'application': 'M-0083_A-00B0-32-0B5E',
           'manufacturer_name': 'MDT technologies', 'hardware_name': 'AKK-0410.03', 'order_number': 'AKK-0410.03',
           'knx_serial_number': serial,
           'knx_identity': {'program': dict(PROGRAM), 'serial_number': serial, 'mask': f'0x{MASK:04X}'}}
    row.update(changes)
    return row


def coupler(address='1.1.0', serial=COUPLER_SERIAL, **changes):
    row = {'device_id': COUPLER, 'individual_address': address, 'profile_name': f'abb_lk_{COUPLER}',
           'name': 'Line coupler', 'communication_object_ids': [], 'product_source': 'identity',
           'manufacturer_name': 'ABB', 'hardware_name': 'LK/S 4.2', 'order_number': '2CDG110180R0011',
           'knx_serial_number': serial, 'knx_identity': {'serial_number': serial, 'mask': '0x0910'}}
    row.update(changes)
    return row


def make_project(**extra_devices):
    meta = {'name': 'Haus', 'created': '2026-01-01T00:00:00+00:00', 'modified': '2026-01-01T00:00:00+00:00',
            'sources': [], 'history': []}
    devices = {DEVICE: device(DEVICE, '1.1.4', SERIAL), NEIGHBOUR: device(NEIGHBOUR, '1.1.7', '0083a1b2c3d5'),
               COUPLER: coupler(), OTHER_LINE: device(OTHER_LINE, '1.2.3', '0083a1b2c3d6')}
    devices.update(extra_devices)
    return {META_KEY: meta, 'devices': devices, 'communication_objects': {}, 'group_addresses': {},
            'locations': {}, 'group_ranges': {}}


@pytest.fixture
def project():
    return make_project()


def identity(address, serial, mask, program, /, **changes):
    """A complete read-only identity reading as the bus adapter reports it."""
    reading = {'address': address, 'complete': True, 'read_only': True, 'written': False, 'mask': f'0x{mask:04X}',
               'program': copy.deepcopy(program), 'serial_number': serial, 'serial_repeat_hex': serial,
               'serial_after_probe_hex': serial, 'finished': '2026-12-01T10:00:00+00:00',
               'serial_address_read': {'status': 'confirmed_at_expected_address', 'request_serial': serial,
                                       'addresses': [address],
                                       'responses': [{'source_address': address, 'serial_number': serial}]}}
    reading.update(changes)
    return reading


@contextmanager
def refused():
    """The block must raise a ValueError whose text reaches the user translated (German catalogue entry)."""
    with using_language('de'), pytest.raises(ValueError) as caught:
        yield caught
    message = caught.value.args[0] if caught.value.args else None
    assert isinstance(message, Translated), f'untranslated refusal: {message!r}'
    assert message.source in i18n.catalog('de'), f'no German text for: {message.source!r}'


class Journal(list):
    """Collects every saved report state in order."""

    def __call__(self, report):
        self.append(report)

    @property
    def statuses(self):
        return [entry['status'] for entry in self]


@pytest.fixture
def journal():
    return Journal()
