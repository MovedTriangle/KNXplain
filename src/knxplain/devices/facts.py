"""Device state in the profile: facts, communication objects and their flags.

The facts (what identifies a device on the bus and what the product says about it) live in the `device` section of the
device profile. The communication objects of the device with their text, datapoint types and flags live in the
`objects` section. The project file keeps only the project's own view of a device (name, room, KNX address) and the
group links of its objects. The project loader joins both. A damaged profile affects only its own device.
This module reads and checks profile files and is free of heavy imports, so the project format can use it.
"""
import copy
import hashlib
import json
import re
from pathlib import Path

from knxplain.i18n import message, t

FORMAT ='knxplain-device-profile'
FILE_VERSION = 2
FACT_KEYS = ('manufacturer_name', 'hardware_name', 'order_number', 'application', 'table_capacity',
             'adopted_from_device', 'product_source', 'knx_serial_number', 'knx_identity', 'previous_knx_identities',
             'knxnetip_description', 'tunnel_addresses')
PROBLEM_KEY = 'profile_problem'  # In memory only: why the facts of a device are missing. Never stored.
REQUIRED_FACTS = ('manufacturer_name', 'hardware_name', 'order_number')
OBJECT_LOCAL = ('group_address_links', 'device_id')  # parts of an object that do not belong to the profile
LOCAL_NUMBER = re.compile(r'^O-(\d+)')

_CACHE = {}


def identity_only_text():
    return t(
        "An identity device has no application, parameters, tables or downloads. It cannot be configured or programmed."
    )


def dummy_device_text():
    return t("A dummy device is no physical device. KNXplain never reads, programs or addresses it.")


def corrupt_text():
    return t("The device profile is damaged or has an unknown format. The readings in the history are unchanged.")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def facts_of(device):
    """The facts of a device. A device with a profile problem has placeholders only, which are never facts."""
    if PROBLEM_KEY in device:
        return {}
    return {key: copy.deepcopy(device[key]) for key in FACT_KEYS if key in device}


def is_identity_only(device):
    """A device known only by mask, serial number and address (for example a coupler), without application."""
    return device.get('product_source') == 'identity'


def strip_facts(device):
    return {key: value for key, value in device.items() if key not in FACT_KEYS and key != PROBLEM_KEY}


def read_profile(path):
    """The checked profile record of a file, or None if there is no file. Raises ValueError for a broken file."""
    path = Path(path)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _CACHE.get(path)
    if cached is not None and cached[0] == stamp:
        return copy.deepcopy(cached[1])
    try:
        record = json.loads(path.read_text())
        payload = {key: value for key, value in record.items() if key != 'checksum'}
        valid = (record['format'] == FORMAT and record['version'] == FILE_VERSION
                 and record['checksum'] == digest(payload) and isinstance(record.get('device', {}), dict)
                 and isinstance(record.get('objects', {}), dict))
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        valid = False
    if not valid:
        raise ValueError(corrupt_text())
    if len(_CACHE) >= 256:
        _CACHE.clear()
    _CACHE[path] = (stamp, record)
    return copy.deepcopy(record)


def _problem(status, detail):
    return {'status': status, 'detail': detail}


def objects_of(raw, device_id):
    """The communication objects of a device as the profile stores them: without links and owner."""
    return {
        object_id.split('/', 1)[1]: {
            key: copy.deepcopy(value)
            for key, value in raw['communication_objects'][object_id].items()
            if key not in OBJECT_LOCAL
        }
        for object_id in raw['devices'][device_id]['communication_object_ids']
    }


def links_of(raw, device_id):
    """The group links of the objects of a device by local object key. Objects without a link are left out."""
    return {object_id.split('/', 1)[1]: list(raw['communication_objects'][object_id]['group_address_links'])
            for object_id in raw['devices'][device_id]['communication_object_ids']
            if raw['communication_objects'][object_id]['group_address_links']}


def _placeholder(local, identifier, links):
    """An object known only by its links, for a device whose profile cannot tell more."""
    match = LOCAL_NUMBER.match(local)
    number = int(match.group(1)) if match else 0
    return {
        'number': number,
        'text': t("Object {number} (not in the device profile)", number=number),
        'function_text': '',
        'dpts': [],
        'flags': {
            'read': False,
            'write': False,
            'communication': False,
            'update': False,
            'read_on_init': False,
            'transmit': False,
        },
        'device_id': identifier,
        'group_address_links': list(links),
    }


def merge_device_state(raw, folder, links):
    """Add facts and objects from the device profiles to the project data. `links` are the group links by device.

    A missing, damaged or incomplete profile never stops the project from opening and never affects another device.
    The device keeps empty placeholders and carries `profile_problem`, its links stay and show as placeholder objects.
    """
    folder = Path(folder) if folder is not None else None
    for identifier, device in raw['devices'].items():
        problem, record = None, None
        try:
            record = read_profile(folder / (device['profile_name'] + '.json')) if folder is not None else None
            if record is not None and record.get('device_id') != identifier:
                raise ValueError(corrupt_text())
        except ValueError as error:
            record, problem = None, _problem('corrupt', message(error))
        if record is not None:
            device.update(copy.deepcopy(record.get('device', {})))
        elif problem is None:
            problem = _problem('missing', t("There is no device profile for this device. The device data is missing."))
        if problem is None and any(key not in device for key in REQUIRED_FACTS):
            problem = _problem('incomplete', t("The device profile lacks device data (manufacturer, product)."))
        if problem is not None:
            for key in REQUIRED_FACTS:
                device.setdefault(key, '')
            device[PROBLEM_KEY] = problem
        entries = {}
        for local, stored in (record or {}).get('objects', {}).items():
            entries[local] = {
                **copy.deepcopy(stored),
                'device_id': identifier,
                'group_address_links': list(links.get(identifier, {}).get(local, [])),
            }
        for local, linked in links.get(identifier, {}).items():
            entries.setdefault(local, _placeholder(local, identifier, linked))
        device['communication_object_ids'] = []
        for local, entry in entries.items():
            raw['communication_objects'][f'{identifier}/{local}'] = entry
            device['communication_object_ids'].append(f'{identifier}/{local}')
    return raw
