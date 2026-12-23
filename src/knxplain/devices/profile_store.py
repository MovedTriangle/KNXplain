"""Persistent device profiles, named by readable permanent device identity.

The profile file is the single source of the device state. It has three parts. `device` holds the facts that identify
the device on the bus and describe its product (see `devices/facts.py`). `reading` holds the last verified reading,
the actual configuration as a raw capture. `derived` holds the values decoded from it. The derived part is a cache keyed
by product, decoder, reading and language. Every capture is also kept as a
log record in `device-readings/history/`. Only diagnostics read that log, the application never does.
"""
import copy
import hashlib
import json
import threading
from pathlib import Path

from knxplain.storage.atomic import durable_write
from knxplain.devices.facts import FILE_VERSION, FORMAT, corrupt_text, digest, facts_of, read_profile
from knxplain.i18n import language, t
from knxplain.devices.keys import ID, NAME
from knxplain.devices.profile import DeviceProfile
from knxplain.devices.readings import minimal_reading, reading_bytes
from knxplain.configuration.decoding import DECODER_VERSION
from knxplain.configuration.image import IMAGE_VERSION

PROFILE_VERSION = 3
_KEEP = object()


def _own_reading(device, record):
    """The checked reading. A reading of another device would make the profile file unreadable."""
    reading = minimal_reading(record)
    if reading['device_id'] != device['device_id'] or reading['profile_name'] != device['profile_name']:
        raise ValueError(t("The reading belongs to another device."))
    return reading


# One lock for every store object: readers, publication and tests open several stores on one folder.
FILE_LOCK = threading.RLock()


class DeviceProfileStore:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.lock = FILE_LOCK

    @property
    def log_folder(self):
        return self.folder.parent / 'device-readings' / 'history'

    def path(self, device):
        identifier, name = device.get('device_id'), device.get('profile_name')
        if not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise ValueError(t("The permanent device ID is missing or invalid."))
        if not isinstance(name, str) or not NAME.fullmatch(name) or not name.endswith('_' + identifier):
            raise ValueError(t("Invalid device profile name."))
        return self.folder / (name + '.json')

    def _read(self, device):
        """The checked profile record, or None if the device has no profile file yet."""
        record = read_profile(self.path(device))
        if record is None:
            return None
        valid = record.get('device_id') == device['device_id'] and record.get('profile_name') == device['profile_name']
        try:
            if valid and record.get('reading') is not None:
                minimal_reading(record['reading'])
                valid = (record['reading']['device_id'] == device['device_id']
                         and record['reading']['profile_name'] == device['profile_name'])
        except (ValueError, KeyError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise ValueError(corrupt_text())
        return record

    def _read_for_write(self, device):
        """Like `_read`, but a damaged file is kept aside in the log. Only an explicit write may replace it."""
        try:
            return self._read(device)
        except ValueError:
            raw = self.path(device).read_bytes()
            self.log_folder.mkdir(parents=True, exist_ok=True)
            kept = self.log_folder / (
                device['profile_name'] + '-broken-' + hashlib.sha256(raw).hexdigest() + '.json.broken'
            )
            if not kept.exists():
                kept.write_bytes(raw)
            return None

    def facts(self, device):
        """The stored facts of the device profile (empty if there are none)."""
        with self.lock:
            record = self._read(device)
        return {} if record is None else copy.deepcopy(record.get('device', {}))

    def reading(self, device):
        """The stored reading record (format knxplain-device-reading), or None."""
        with self.lock:
            record = self._read(device)
        return None if record is None else copy.deepcopy(record.get('reading'))

    def reading_bytes(self, device):
        record = self.reading(device)
        return None if record is None else reading_bytes(record)

    def reading_digest(self, device):
        """Digest of the reading alone, stable while the derived cache is rebuilt."""
        raw = self.reading_bytes(device)
        return None if raw is None else hashlib.sha256(raw).hexdigest()

    def _body(self, device, stored, *, reading=_KEEP, derived=_KEEP, facts=None, objects=None):
        """The bytes of a profile file. A section that is not named stays as it is in `stored`."""
        self.path(device)
        body = {
            'format': FORMAT,
            'version': FILE_VERSION,
            'device_id': device['device_id'],
            'profile_name': device['profile_name'],
        }
        sections = {'device': {**stored.get('device', {}), **facts} if facts else stored.get('device'),
                    'objects': stored.get('objects') if objects is None else objects,
                    'reading': stored.get('reading') if reading is _KEEP else reading,
                    'derived': stored.get('derived') if derived is _KEEP else derived}
        for name, section in sections.items():
            if section is not None and section != {}:
                body[name] = _own_reading(device, section) if name == 'reading' else section
        body['checksum'] = digest(body)
        return (json.dumps(body, ensure_ascii=False, indent=2) + '\n').encode()

    def render(self, device, record, derived=None, *, facts=None, objects=None):
        """A profile file holding `record` as its reading. `facts` default to the facts of `device`."""
        return self._body(
            device,
            {},
            reading=record,
            derived=derived,
            facts=facts_of(device) if facts is None else facts,
            objects=objects,
        )

    def with_facts(self, device):
        """The profile file of `device` with its current facts. Reading, objects and derived values stay."""
        with self.lock:
            return self._body(device, self._read(device) or {}, facts=facts_of(device))

    def with_reading(self, device, record, objects=None):
        """The profile file of `device` with `record` as its reading. Facts stay; objects stay unless `objects` is
        given."""
        with self.lock:
            return self._body(device, self._read(device) or {}, reading=record, derived=None, facts=facts_of(device),
                              objects=objects)

    def write_device_state(self, device, objects):
        """Store the facts and the communication objects of `device` in its profile. Writes only if they changed.

        Reading and derived values stay. A device without facts (a profile problem) is left alone.
        """
        with self.lock:
            facts = facts_of(device)
            if not facts:
                return
            stored = self._read_for_write(device)
            if stored is not None and stored.get('device') == facts and stored.get('objects', {}) == objects:
                return
            # Derived values depend on the facts through their key. They are rebuilt on the next load.
            changed = stored is None or stored.get('device') != facts
            durable_write(self.path(device), self._body(device, stored or {}, facts=facts, objects=objects,
                                                        derived=None if changed else _KEEP))

    def write_facts(self, device):
        """Store only the facts of `device`. The objects of the profile stay."""
        with self.lock:
            self.write_device_state(device, (self._read_for_write(device) or {}).get('objects', {}))

    def objects(self, device):
        with self.lock:
            record = self._read(device)
        return {} if record is None else copy.deepcopy(record.get('objects', {}))

    def log(self, device, record, *, name_suffix):
        """Keep a reading record in the log. Never overwrites an existing log file."""
        raw = reading_bytes(record)
        self.log_folder.mkdir(parents=True, exist_ok=True)
        path = self.log_folder / (device['profile_name'] + name_suffix + '.json')
        if not path.exists():
            with path.open('xb') as stream:
                stream.write(raw)
        return path

    def write_reading(self, device, record):
        """Replace the reading of the profile. The previous reading stays in the log."""
        with self.lock:
            stored = self._read_for_write(device) or {}
            old = stored.get('reading')
            if old is not None and reading_bytes(old) != reading_bytes(record):
                self.log(device, old, name_suffix='-previous-' + hashlib.sha256(reading_bytes(old)).hexdigest())
            durable_write(
                self.path(device), self._body(device, stored, reading=record, derived=None, facts=facts_of(device))
            )

    def load(self, app, *, address, product_sha256, device):
        with self.lock:
            return self._load(app, address=address, product_sha256=product_sha256, device=device)

    def _load(self, app, *, address, product_sha256, device):
        stored = self._read(device)
        if stored is None or stored.get('reading') is None:
            raise ValueError(t("There is no saved reading."))
        path = self.path(device)
        record = stored['reading']
        key = {'device_id': device['device_id'], 'profile_name': device['profile_name'],
            'application': app.id, 'project_application': device.get('application'),
            'product_sha256': product_sha256, 'master_data_sha256': app.master_data_sha256,
            'serial_number': device.get('knx_serial_number'),
            'reading_sha256': hashlib.sha256(reading_bytes(record)).hexdigest(), 'address': address,
            'decoder_version': DECODER_VERSION, 'image_version': IMAGE_VERSION, 'profile_version': PROFILE_VERSION,
            'language': language()}
        derived = stored.get('derived')
        try:
            if (
                derived['source'] == key
                and derived['checksum'] == digest({k: v for k, v in derived.items() if k != 'checksum'})
                and derived['profile']['device_id'] == device['device_id']
                and derived['profile']['address'] == address
                and isinstance(derived['decoded']['values'], dict)
            ):
                profile = copy.deepcopy(derived['profile'])
                profile.update(write_authorized=False, hardware_download_verified=False)
                return copy.deepcopy(derived['decoded']), profile
        except (KeyError, TypeError):
            pass  # Rebuild from the reading after any missing, old or corrupt derived part.
        # Validation reads the original capture and product again, never cache success flags.
        joined = DeviceProfile(app, record['snapshot'], address=address, product_sha256=product_sha256,
                               project_application=device.get('application'))
        decoded, profile = joined.decoded, joined.describe()
        profile.update(device_id=device['device_id'], profile_name=device['profile_name'],
                       serial_number=device.get('knx_serial_number'), filename=path.name)
        derived = {'source': key, 'profile': profile, 'decoded': decoded}
        derived['checksum'] = digest(derived)
        try:
            durable_write(path, self._body(device, stored, reading=record, derived=derived, facts=facts_of(device)))
        except OSError as error:
            profile['cache_write_error'] = str(error)
        return decoded, profile
