"""Permanent project device identity; KNX addresses remain mutable routing data."""
import copy
import re
import unicodedata
import uuid

from knxplain.i18n import t


ID =re.compile(r'^[0-9a-f]{32}$')
NAME = re.compile(r'^[a-z0-9_]{1,100}_[0-9a-f]{32}$')


def slug(value):
    value = unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '_', value).strip('_')


def profile_name(device, identifier):
    manufacturer = (slug(device.get('manufacturer_name') or '') or 'hersteller')[:35]
    product = (slug(device.get('order_number') or device.get('hardware_name') or '') or 'geraet')[:60]
    return f'{manufacturer}_{product}_{identifier}'


def with_device_keys(raw):
    """Copy and add missing identities. Never match devices by their KNX address."""
    result = copy.deepcopy(raw)
    if not isinstance(result, dict) or not isinstance(result.get('devices', {}), dict):
        raise ValueError(t("Invalid device inventory."))
    seen = set()
    changed = False
    for address, source_device in list(result.get('devices', {}).items()):
        device = copy.deepcopy(source_device)
        result['devices'][address] = device
        if not isinstance(device, dict):
            raise ValueError(t("Invalid device record."))
        identifier = device.get('device_id')
        if not isinstance(address, str) or not ID.fullmatch(address) or identifier != address:
            raise ValueError(t("Devices must be referenced by permanent identifiers."))
        if not isinstance(identifier, str) or not ID.fullmatch(identifier) or identifier in seen:
            raise ValueError(t("Device IDs must be valid and unique in the project."))
        seen.add(identifier)
        name = device.get('profile_name')
        if name is None:
            name = profile_name(device, identifier)
            device['profile_name'] = name
            changed = True
        if not isinstance(name, str) or not NAME.fullmatch(name) or not name.endswith('_' + identifier):
            raise ValueError(t("Invalid device profile name or different device ID."))
    return result, changed


def identify_import(raw):
    """Normalize external input once, before it enters the project model."""
    result = copy.deepcopy(raw)
    keys = {}
    for address, device in result['devices'].items():
        key = uuid.uuid4().hex
        keys[address] = key
        device.update(device_id=key, individual_address=address, profile_name=profile_name(device, key))
    objects = {}
    object_keys = {}
    for old_id, obj in result['communication_objects'].items():
        owner, local = old_id.split('/', 1)
        key = keys[owner]
        new_id = key + '/' + local
        object_keys[old_id] = new_id
        obj.pop('device_address', None)
        obj['device_id'] = key
        objects[new_id] = obj
    result['communication_objects'] = objects
    result['devices'] = {keys[address]: device for address, device in result['devices'].items()}
    for device in result['devices'].values():
        device['communication_object_ids'] = [object_keys[x] for x in device['communication_object_ids']]
    for group in result['group_addresses'].values():
        group['communication_object_ids'] = [object_keys[x] for x in group['communication_object_ids']]

    def spaces(items):
        for item in items.values():
            item['devices'] = [keys[x] for x in item['devices']]
            spaces(item['spaces'])
    spaces(result.get('locations', {}))
    return result


def require_device_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(t("A permanent device identifier is expected; individual addresses are not identifiers."))
    return value


def reading_name(device):
    require_device_id(device.get('device_id'))
    name = device.get('profile_name', '')
    if not NAME.fullmatch(name) or not name.endswith('_' + device['device_id']):
        raise ValueError(t("Invalid device profile name."))
    return name


class UnsupportedArtifact(ValueError):
    """Recognized unsupported sidecars must never be silently reset."""


def reject_unsupported_artifact(row, format_name, legacy_key):
    if isinstance(row, dict) and (
            row.get('format') == format_name and (type(row.get('version')) is not int or row.get('version') != 2)
            or row.get('format') is None and legacy_key in row):
        raise UnsupportedArtifact(t("This file format is not supported."))
