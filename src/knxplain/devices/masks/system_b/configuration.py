"""System B configuration additions selected after descriptor verification."""
from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.system_b.rules import table_object
from knxplain.i18n import t

STATE_RESOURCE = 'ApplicationLoadStatus'
ACKNOWLEDGE_RESOURCE = 'GroupAcknowledgeTable'
MANAGEMENT_STYLE = None
PARAMETER_KINDS = frozenset({'absolute', 'relative', 'property'})
OBJECT_RESOLUTION = 'io_list'


def accepts_state(raw):
    return raw == b'\1'


async def capture_group_objects(access, record, profile, *, capture_property):
    index = table_object(profile, 'GroupObjectTable', 3)
    kind = int.from_bytes(await access.property(index, 1), "big")
    expected = profile.object_types.get(index)
    if expected is not None and kind != expected:
        raise UnsupportedLayout(
            t(
                "Object {index} reports type {kind}, the mask requires type {expected}.",
                index=index,
                kind=kind,
                expected=expected,
            )
        )
    if kind == 9:
        record["group_object_table"] = await capture_property(index, 23)
    acknowledge = acknowledge_property(profile)
    if acknowledge is not None:
        record["tables"]["acknowledge_hex"] = (await capture_property(*acknowledge))["data_hex"]


def acknowledge_property(profile):
    """(object index, PID) of the mask resource `GroupAcknowledgeTable`; None when the mask declares none."""
    resource = profile.resource(ACKNOWLEDGE_RESOURCE)
    if resource is None:
        return None
    location = next((c for c in resource if c.tag.rsplit('}', 1)[-1] == 'Location'), None)
    if location is None or location.get('AddressSpace') != 'SystemProperty' or location.get('StartAddress') != '0':
        raise UnsupportedMask(t("Unsupported table resource {name}.", name=ACKNOWLEDGE_RESOURCE))
    return int(location.get('InterfaceObjectRef')), int(location.get('PropertyID'))
