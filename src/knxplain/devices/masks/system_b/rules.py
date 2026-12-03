"""System B interpretation rules for explicitly observed property variants."""
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.i18n import t


def table_object(profile, name, fallback):
    resource = profile.resource(name)
    if resource is None:
        return fallback
    location = next((c for c in resource if c.tag.rsplit('}', 1)[-1] == 'Location'), None)
    if (location is None or location.get('AddressSpace') != 'RelativeMemory'
            or location.get('PropertyID') != '7' or location.get('StartAddress') != '0'):
        raise UnsupportedMask(t("Unsupported table resource {name}.", name=name))
    try:
        index = int(location.get('InterfaceObjectRef'))
    except (TypeError, ValueError) as error:
        raise UnsupportedMask(t("Invalid object reference for {name}.", name=name)) from error
    if not 0 <= index <= 255:
        raise UnsupportedMask(t("Invalid object reference for {name}.", name=name))
    return index


def property_count(raw, limit, index, pid):
    count = int.from_bytes(raw, 'big')
    # MDT SCN-IP100.03 group-object table only. A malformed unrelated property
    # must not be silently reinterpreted using this observed exception.
    if (index, pid) == (3, 23) and len(raw) == 2 and count > limit:
        little = int.from_bytes(raw, 'little')
        if little <= limit:
            return little, 'little'
    return count, 'big'


def identity_object_type(index):
    return {4: 3, 5: 4}.get(index)
