"""A small System B restore archive for the release gate, with a fresh reading, identity, path and job report."""
import copy
import hashlib
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from configuration.conftest import APP, NS, SEGMENT
from configuration.image_snapshots import ADDRESS, property_reading, product_xml
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.products.application import Application

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
SERIAL = '000c00500ff1'
DEVICE_ID = 'ab' * 16
GATEWAY = {'host': 'gateway.invalid', 'port': 3671}
MEMBER = f'M-0083/{APP}.xml'
PID27_DATA = '0000000200000000'
LOAD_PROCEDURES = '<LoadProcedures/>'
HARDWARE = (f'<KNX xmlns="{NS}"><ManufacturerData><Manufacturer RefId="M-0083"><Hardware>'
            '<Hardware Id="M-0083_H-1" Name="Box"><Products><Product Id="P-1" Text="Box"/></Products>'
            '<Hardware2Programs><Hardware2Program Id="HP-1">'
            f'<ApplicationProgramRef RefId="{APP}"/></Hardware2Program></Hardware2Programs></Hardware>'
            '</Hardware></Manufacturer></ManufacturerData></KNX>')


def ago(**delta):
    return (NOW - timedelta(**delta)).isoformat()


def knxprod(xml, hardware=HARDWARE, extra=()):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in ((MEMBER, xml), ('M-0083/Hardware.xml', hardware), *extra):
            archive.writestr(zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


class Device:
    """The product file, its application, one reading of the device, the unchanged image and the sealed archive."""

    def __init__(self, parameters=None, **parts):
        xml = product_xml(mask='MV-07B0', static=parts.pop('static', LOAD_PROCEDURES), **parts)
        self.product = knxprod(xml)
        self.product_sha = hashlib.sha256(self.product).hexdigest()
        with zipfile.ZipFile(io.BytesIO(self.product)) as archive:
            self.app = Application.from_archive(archive, APP)
        self.snapshot = property_reading(self, started=ago(hours=1, minutes=1), finished=ago(hours=1), properties=[],
                                         application_object=4, coverage_complete=True,
                                         source_sha256=self.product_sha)
        self.image = build_image(self.app, self.snapshot, parameters or {}, address=ADDRESS,
                                 product_sha256=self.product_sha)
        self.raw = package_image(self.image, self.product, json.dumps(self.snapshot).encode())

    @property
    def sha256(self):
        return self.product_sha


@lru_cache(maxsize=None)
def device():
    """One device per process. Tests must not change it: take copies (`reading`, `report`)."""
    return Device()


def reading(source=None, **changes):
    """A second, independent capture of the same stable device, ten minutes after the first."""
    result = copy.deepcopy(source or device().snapshot)
    result.update(started=ago(minutes=51), finished=ago(minutes=50))
    result.update(changes)
    return result


def identity(**changes):
    result = {'address': ADDRESS, 'mask': '0x07B0', 'program': dict(device().snapshot['program']), 'complete': True,
              'read_only': True, 'written': False, 'count_hex': '0001', 'serial_number': SERIAL,
              'serial_repeat_hex': SERIAL, 'serial_after_probe_hex': SERIAL, 'finished': ago(minutes=5),
              'serial_address_read': {'status': 'confirmed_at_expected_address', 'addresses': [ADDRESS]}}
    result.update(changes)
    return result


def direct_path(**changes):
    """The record of downloads.path.summarize_path for a target on the line of the gateway."""
    result = {'route_verified': True, 'status': 'direct_line', 'session_consistent': True, 'candidates': [],
              'address_conflict': False, 'target_address': ADDRESS, 'usable_download_budget': 55,
              'observed_minimum': 55, 'finished': ago(minutes=5),
              'local_interface': {'endpoint': dict(GATEWAY), 'router_address': '1.1.0', 'tunnel_address': '1.1.250',
                                  'knxnetip_description': {'individual_address': '1.1.0'}}}
    result.update(changes)
    return result


def confirmed_serial():
    return {'serial_number': SERIAL, 'serial_address_read': {'status': 'confirmed_at_expected_address'}}


def report(**changes):
    """report.json of a completed real job with the readings the job stored before and after."""
    dev = device()
    result = {'job_id': 'c' * 32, 'device_id': DEVICE_ID, 'serial_number': SERIAL, 'simulated': False,
              'status': 'completed', 'success': True, 'verified': True, 'hardware_verified': True,
              'state_uncertain': False, 'restart_dispatched': True, 'download_mode': 'full', 'write_attempted': True,
              'endpoint': dict(GATEWAY), 'connection_epoch': '7', 'parameters': {},
              'identity_before_capture': confirmed_serial(), 'identity_after_capture': confirmed_serial(),
              'archive_sha256': hashlib.sha256(dev.raw).hexdigest(), 'candidate_archive': dev.raw,
              'candidate_language': 'en', 'before_reading': copy.deepcopy(dev.snapshot),
              'verified_reading': reading(started=ago(hours=2), finished=ago(hours=2))}
    result.update(changes)
    return result
