"""Fakes and builders for the tests of `runtime`, `sessions`, `error_policy` and the read-only adapter.

Nothing here opens a socket or talks to a bus. The fakes record what the code under test sends and return
prepared answers.
"""
import asyncio
from types import SimpleNamespace

from xknx.telegram import IndividualAddress, Telegram, apci

from downloads.evidence_readings import with_mask
from configuration.conftest import make_app

DEVICE = '1.1.5'


# ---- error policy ----------------------------------------------------------------------------------------------

def engine(*error_maps, index=7):
    """The part of the download engine that `operation_scope` reads and writes."""
    return SimpleNamespace(error_maps=list(error_maps), report={}, index=index)


def run_scope(engine_, operation, body):
    """Run `body()` inside `operation_scope`; raises what the scope lets through."""
    from knxplain.downloads.error_policy import operation_scope

    async def run():
        async with operation_scope(engine_, operation):
            body()
    asyncio.run(run())


def policy(cause, ignore=None):
    handler = {'Cause': cause}
    if ignore is not None:
        handler['Ignore'] = ignore
    return handler


# ---- sessions --------------------------------------------------------------------------------------------------

def step(name, index=0, **attributes):
    """One operation of a load plan: `LsmIdx='3'` and the like are the attributes."""
    return {'operation': name, 'index': index, 'attributes': {k: str(v) for k, v in attributes.items()}}


def numbered(*steps):
    """Give every step its position as `index`."""
    return [dict(s, index=i) for i, s in enumerate(steps)]


# ---- property description bytes --------------------------------------------------------------------------------

def description_bytes(obj=0, pid=56, index=0, pdt=4, writable=False, count=1, read=15, write=15, legacy_bit=False):
    kind = pdt | (128 if writable else 0) | (64 if legacy_bit else 0)
    return bytes([obj, pid, index, kind]) + count.to_bytes(2, 'big') + bytes([read << 4 | write])


NEGATIVE = bytes([0, 56, 0, 0, 0, 0, 0])


NOT_GIVEN = object()


class ProbeCall:
    """The `call` function of `probe_pid56`: answers by service name and records every request."""

    def __init__(self, description=NOT_GIVEN, value=b'\x00\x0f'):
        self.answers = {'Description': description_bytes() if description is NOT_GIVEN else description,
                        'ReadProperty': value}
        self.requests = []

    async def __call__(self, service, **request):
        self.requests.append((service, request))
        answer = self.answers[service]
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            return await answer()
        return answer


async def never():
    await asyncio.sleep(30)


async def short_pause():
    await asyncio.sleep(0.02)
    return description_bytes()


# ---- read-only adapter -----------------------------------------------------------------------------------------

class FakeConnection:
    """A management connection that records the payloads and answers from a queue (a reply or an exception)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.payloads = []
        self.keywords = []

    async def request(self, payload, **kwargs):
        self.payloads.append(payload)
        self.keywords.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def telegram(payload, source=DEVICE):
    return Telegram(destination_address=IndividualAddress('1.1.1'), source_address=IndividualAddress(source),
                    payload=payload)


def value_reply(data=b'\x00\x0f', source=DEVICE, **fields):
    values = {'object_index': 0, 'property_id': 56, 'count': 1, 'start_index': 1} | fields
    return telegram(apci.PropertyValueResponse(data=data, **values), source)


def description_reply(source=DEVICE, **fields):
    values = {'object_index': 0, 'property_id': 56, 'property_index': 0, 'type_': 4, 'max_count': 1,
              'access': 0xff} | fields
    return telegram(apci.PropertyDescriptionResponse(**values), source)


# ---- profile contract ------------------------------------------------------------------------------------------

FEATURE = '<Feature Name="PropertyMappedLsms" Value="1"/>'
OBJECTS = ((0, 0), (1, 1), (2, 2), (3, 9), (4, 3), (5, 4))  # reference -> object type, as the System B mask


def resource_xml(name, ref, pid, length, read='Runtime', write='None', *, space='SystemProperty', start='0',
                 access='remote', flavour=None, image=None, rights=True, location=True, kind=True):
    """Resource XML of a mask: Location, ResourceType (`length`) and AccessRights. `None` leaves a part out."""
    attributes = [f'AddressSpace="{space}"', f'PropertyID="{pid}"']
    attributes += [f'InterfaceObjectRef="{ref}"'] if ref is not None else []
    attributes += [f'StartAddress="{start}"'] if start is not None else []
    parts = f'<Location {" ".join(attributes)}/>' if location else ''
    if image is not None:
        parts += f'<ImgLocation AddressSpace="SystemProperty" InterfaceObjectRef="{image}" PropertyID="{pid}"/>'
    if kind:
        flavour_attribute = f' Flavour="{flavour}"' if flavour else ''
        parts += f'<ResourceType Length="{length}"{flavour_attribute}/>'
    parts += f'<AccessRights Read="{read}" Write="{write}"/>' if rights else ''
    access_attribute = f' Access="{access}"' if access is not None else ''
    return f'<Resource Name="{name}"{access_attribute}>{parts}</Resource>'


def load_pair(ref, name='Application', *, device=None, **changes):
    """The load control and the load status of one LSM (`device` is the object of the control, if it differs)."""
    control = {'length': 10, 'read': 'None', 'write': 'Configuration', 'flavour': 'LoadControl_Bcu2'}
    status = {'length': 1, 'read': 'Runtime', 'write': 'None'}
    control_changes = {k[len('control_'):]: v for k, v in changes.items() if k.startswith('control_')}
    status_changes = {k[len('status_'):]: v for k, v in changes.items() if k.startswith('status_')}
    own = ref if device is None else device
    return [resource_xml(f'{name}LoadControl', own, 5, **(control | control_changes),
                         image=None if device is None else ref),
            resource_xml(f'{name}LoadStatus', own, 5, **(status | status_changes))]


def interface_object(ref, kind, *properties):
    """InterfaceObject XML; `properties` are (PID, datatype token) pairs. `ref=None` leaves the Index out."""
    index = f' Index="{ref}"' if ref is not None else ''
    inner = ''.join(f'<Property PropertyID="{pid}" PropertyDataType="{token}"/>' for pid, token in properties)
    return f'<InterfaceObject{index} ObjectType="{kind}">{inner}</InterfaceObject>'


def configuration(resources=(), objects=None, features=FEATURE, legacy=None):
    """HawkConfigurationData XML. `objects` are InterfaceObject XML strings (default: the System B objects)."""
    if objects is None:
        objects = [interface_object(ref, kind) for ref, kind in OBJECTS]
    legacy_attribute = f' LegacyVersion="{legacy}"' if legacy is not None else ''
    return (f'<HawkConfigurationData{legacy_attribute}><Features>{features}</Features>'
            f'<Resources>{"".join(resources)}</Resources>'
            f'<InterfaceObjects>{"".join(objects)}</InterfaceObjects></HawkConfigurationData>')


def profile_app(*resources, objects=None, features=FEATURE, mask='MV-07B0'):
    """A product whose mask definition is one current configuration of the given resources."""
    return with_mask(make_app(mask), configuration(resources, objects, features))


def with_configurations(*configs, mask='MV-07B0'):
    return with_mask(make_app(mask), *configs)


def image_of(*operations):
    return {'bound_load_plan': {'operations': list(operations)}}


def load_step(lsm, name='LdCtrlLoad', index=0):
    """A load event of an LSM (profile_contract reads the keys `load_event` and `attributes.LsmIdx`)."""
    return {'operation': name, 'index': index, 'attributes': {'LsmIdx': str(lsm)}, 'load_event': {'kind': name}}


def property_step(name, ref, pid, index=0, count=1, **extra):
    """An operation with a property request (write, compare, load image)."""
    return {'operation': name, 'index': index, 'attributes': {'ObjIdx': str(ref), 'PropId': str(pid)},
            'property_request': {'object_index': ref, 'property_id': pid, 'start_index': 1, 'count': count}} | extra


def relative_step(ref, name='LdCtrlWriteRelMem', index=0):
    return {'operation': name, 'index': index, 'attributes': {'ObjIdx': str(ref)}}


def declare_step(ref, pid, token, *, writable=True, index=0, max_elements=1, **extra):
    attributes = {'ObjIdx': str(ref), 'PropId': str(pid), 'PropType': token,
                  'Writable': 'true' if writable else 'false', 'MaxElements': str(max_elements), 'ReadAccess': '15',
                  'WriteAccess': '15'} | extra
    return {'operation': 'LdCtrlDeclarePropDesc', 'index': index, 'attributes': attributes}


def compare_step(ref, pid, data_hex, *, count=1, index=0):
    return property_step('LdCtrlCompareProp', ref, pid, index, count, inline_data_hex=data_hex)


def standard_objects(*declared):
    """The System B objects; `declared` are (reference, PID, datatype token) property declarations."""
    return [interface_object(ref, kind, *[(pid, token) for r, pid, token in declared if r == ref])
            for ref, kind in OBJECTS]


def set_rights(app, name, *, read=None, write=None):
    """Change the AccessRights of one resource of a bundled mask (`resource_images.resource_nodes` finds it)."""
    from downloads.resource_images import resource_nodes
    node = resource_nodes(app, name)[0]
    rights = next(c for c in node if c.tag.rsplit('}', 1)[-1] == 'AccessRights')
    for key, value in (('Read', read), ('Write', write)):
        if value is not None:
            rights.set(key, value)
    return app
