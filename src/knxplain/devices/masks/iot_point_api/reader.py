"""Read-only Point API representations, separate from classic KNX management.

Paths follow Falcon's IoTResources. An explicitly bound CoAP session supplies
get_resource(path, accept=50); it must return (content_format, payload). This
reader requests the JSON representation and never opens a default endpoint.
Authentication and protected transport belong to that session, not mask rules.
"""
import json
import re
from urllib.parse import unquote

from knxplain.devices.masks.errors import UnsupportedMask, UnsupportedLayout
from knxplain.i18n import t

RESOURCES = {
    'serial_number': '/dev/sn', 'individual_address': '/dev/ia',
    'manufacturer': '/dev/mid', 'model': '/dev/model',
    'firmware_version': '/dev/fwv', 'hardware_version': '/dev/hwv',
    'application_program': '/ap/pv', 'load_state': '/a/lsm',
}
COLLECTIONS = {'group_objects': '/fp/g', 'recipients': '/fp/r',
               'publishers': '/fp/p', 'parameters': '/p', 'group_address_mapping': '/fp/gm'}

LINK = re.compile(r'\s*<([^<>]+)>((?:\s*;\s*[\w-]+(?:\s*=\s*(?:"(?:[^"\\]|\\.)*"|[^\s;,"<>\\]+))?)*)\s*(?:,|$)')


def collection_paths(payload, root):
    """CoRE link format; only child resources of this exact table are followed."""
    if not isinstance(payload, bytes) or len(payload) > 65536:
        raise UnsupportedLayout(t("Invalid IoT link collection."))
    try:
        text = payload.decode('utf-8').strip()
    except UnicodeError as error:
        raise UnsupportedLayout(t("Invalid link format.")) from error
    if text.endswith(','):
        raise UnsupportedLayout(t("Incomplete link collection."))
    result, offset = [], 0
    while offset < len(text):
        match = LINK.match(text, offset)
        if not match:
            raise UnsupportedLayout(t("Invalid link format."))
        href = unquote(match[1])
        if not re.fullmatch(r'/?[A-Za-z0-9_/-]+', href):
            raise UnsupportedLayout(t("The IoT link is not an allowed local resource path."))
        path = href if href.startswith('/') else root + '/' + href
        suffix = path.removeprefix(root + '/')
        if not path.startswith(root + '/') or '/' in suffix or not suffix or path in result:
            raise UnsupportedLayout(t("Foreign or duplicate IoT table link."))
        result.append(path)
        if len(result) > 256:
            raise UnsupportedLayout(t("The IoT collection exceeds the read limit."))
        offset = match.end()
    return result


def decode_json(payload):
    if not isinstance(payload, bytes) or len(payload) > 65536:
        raise UnsupportedLayout(t("Invalid or too large IoT representation."))

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise UnsupportedLayout(t("Duplicate JSON key."))
            result[key] = value
        return result
    try:
        return json.loads(payload, object_pairs_hook=pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except UnsupportedLayout:
        raise
    except (ValueError, UnicodeError, RecursionError) as error:
        raise UnsupportedLayout(t("Invalid IoT JSON representation.")) from error


async def read_json(get, path):
    content_format, payload = await get(path, accept=50)
    if content_format != 50:
        raise UnsupportedLayout(t("{path}: the requested JSON representation is missing.", path=path))
    value = decode_json(payload)
    return {'path': path, 'content_format': content_format, 'raw': payload.hex(), 'value': value}


async def read_resources(transport, resources, collections=None):
    get = getattr(transport, 'get_resource', None)
    if not callable(get):
        raise UnsupportedMask(t("IoT needs a specifically bound CoAP Point API connection. Classic DMP is not enough."))
    result = {}
    for name, path in resources.items():
        result[name] = await read_json(get, path)
    for name, path in (collections or {}).items():
        content_format, payload = await get(path, accept=40)
        if content_format != 40:
            raise UnsupportedLayout(t("{path}: the CoRE link representation is missing.", path=path))
        entries, size = [], len(payload)
        for target in collection_paths(payload, path):
            entry = await read_json(get, target)
            size += len(entry['raw']) // 2
            if size > 65536:
                raise UnsupportedLayout(t("The IoT table data exceed the read limit."))
            entries.append(entry)
        result[name] = {'path': path, 'content_format': 40, 'raw': payload.hex(), 'value': entries}
    return {'transport': 'coap', 'resources': result, 'written': False}


async def read_info(transport, profile):
    return await read_resources(transport, RESOURCES, COLLECTIONS)
