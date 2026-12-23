"""Synthetic master data for the tests of the top-level mask modules: mask definitions, a `knx_master.xml`, a product
file, a temporary store and a scripted device. Nothing here reads the real `catalog/` store or a bus."""
import zipfile
from pathlib import Path
from xml.etree import ElementTree as E

import pytest
from xknx.exceptions import ManagementConnectionError

from knxplain.devices.masks import registry
from knxplain.devices.masks.master_store import MasterStore
from knxplain.devices.masks.model import MaskProfile
from knxplain.transport.answers import NEGATIVE_VALUE_ANSWER

SCHEMA = 23
NS = f'http://knx.org/xml/project/{SCHEMA}'
BASE_VERSION = (23, 198)


@pytest.fixture(autouse=True)
def isolated_masks(tmp_path, monkeypatch):
    """Default store of a test: an empty one in the temporary folder. Clears the cache of the registry."""
    monkeypatch.setenv('KNXPLAIN_CATALOG', str(tmp_path / 'default-catalog'))
    registry._cache.clear()
    yield
    registry._cache.clear()


def feature(name, value):
    return f'<Feature Name="{name}" Value="{value}"/>'


def resource_xml(name, space='Constant', *, start=None, length=1, access='remote', rights='Read', pid=None, ref=None,
                 occurrence=None, ptr=None, flavour=None, style=None, namespace=False):
    """One mask `Resource` with an `AccessRights`, a `Location` and a `ResourceType`."""
    attributes = {'AddressSpace': space, 'StartAddress': start, 'PropertyID': pid, 'InterfaceObjectRef': ref,
                  'Occurrence': occurrence, 'PtrResource': ptr}
    location = ' '.join(f'{key}="{value}"' for key, value in attributes.items() if value is not None)
    kind = f'Length="{length}"' + (f' Flavour="{flavour}"' if flavour else '')
    tail = (f'<AccessRights Read="{rights}"/>' if rights else '') + f'<Location {location}/><ResourceType {kind}/>'
    extra = (f' Access="{access}"' if access is not None else '') + (f' MgmtStyle="{style}"' if style else '')
    xmlns = f' xmlns="{NS}"' if namespace else ''
    return f'<Resource{xmlns} Name="{name}"{extra}>{tail}</Resource>'


def resource_bytes(*args, **kwargs):
    return E.tostring(E.fromstring(resource_xml(*args, **kwargs)))


def mask_xml(identifier='MV-0701', *, model='BimM112', medium='MT-0', features=(), resources=(), objects=(),
             legacy=None, other_medium=None, descriptor=None, configs=1, mask_version='keep'):
    """A `MaskVersion` with one current `HawkConfigurationData` (plus an optional legacy one)."""
    number = int(identifier.split('-')[1], 16)
    attributes = f'Id="{identifier}" Name="Test"'
    if mask_version == 'keep':
        attributes += f' MaskVersion="{number}"'
    elif mask_version is not None:
        attributes += f' MaskVersion="{mask_version}"'
    if model is not None:
        attributes += f' ManagementModel="{model}"'
    if medium is not None:
        attributes += f' MediumTypeRefId="{medium}"'
    if other_medium:
        attributes += f' OtherMediumTypeRefId="{other_medium}"'
    if descriptor:
        attributes += f' MgmtDescriptor01="{descriptor}"'
    interface = ''.join(f'<InterfaceObject Index="{i}" ObjectType="{t}"/>' if i is not None
                        else f'<InterfaceObject ObjectType="{t}"/>' for i, t in objects)
    config = (f'<HawkConfigurationData><Features>{"".join(features)}</Features>'
              f'<Resources>{"".join(resources)}</Resources><InterfaceObjects>{interface}</InterfaceObjects>'
              f'</HawkConfigurationData>')
    old = ('' if legacy is None
           else f'<HawkConfigurationData LegacyVersion="{legacy}"><Features/></HawkConfigurationData>')
    return f'<MaskVersion xmlns="{NS}" {attributes}>{config * configs}{old}</MaskVersion>'


def master_xml(masks, *, schema=SCHEMA, version=198):
    """A `knx_master.xml` with the given `MaskVersion` texts."""
    return (f'<KNX xmlns="http://knx.org/xml/project/{schema}"><MasterData Version="{version}">'
            f'<MaskVersions>{"".join(masks)}</MaskVersions></MasterData></KNX>')


def product_file(folder, master, *, name='product.knxprod', members=None):
    """A product file in `folder`. `members` replaces the archive content (name -> bytes)."""
    path = Path(folder) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as archive:
        for member, data in (members if members is not None else {'knx_master.xml': master}).items():
            archive.writestr(member, data)
    return path


def store_in(folder):
    return MasterStore(Path(folder) / 'store')


def default_store(folder):
    """The store that `MasterStore()` opens in a test (see `isolated_masks`)."""
    return MasterStore(Path(folder) / 'default-catalog')


def stored(folder, version=(23, 199), masks=None, review=None, source=None):
    """A store in `folder` with one installed and active version."""
    store = store_in(folder)
    texts = masks if masks is not None else {'MV-0701': mask_xml('MV-0701')}
    store.install(version, dict(texts), dict(source or {'product': 'p.knxprod', 'sha256': 'abc'}), dict(review or {}))
    return store


def negative():
    """The negative answer of a property value read (nr_of_elem 0)."""
    return ManagementConnectionError(f'Property read for 0/71 {NEGATIVE_VALUE_ANSWER}')


def profile(*resources, family='system7', objects=None, model='BimM112', definition='MV-0701', mask=0x0701,
            capabilities=frozenset()):
    """A mask profile whose resources are given as XML texts."""
    return MaskProfile(mask, model, family, resources=tuple(E.tostring(E.fromstring(r)) for r in resources),
                       definition_id=definition, object_types=dict(objects or {}), capabilities=capabilities)


class Device:
    """A scripted device. `properties` maps (index, pid) to bytes, or to a list of bytes that are returned one after
    the other (the last one repeats), to a function of (count, start) or to an exception that is raised.
    `memory_bytes` maps an address to the bytes that start there. The calls are recorded."""

    def __init__(self, properties=None, memory=None, router=None):
        self.properties = dict(properties or {})
        self.memory_bytes = dict(memory or {})
        self.router_bytes = dict(router or {})
        self.calls = []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.calls.append(('property', index, pid, count, start))
        value = self.properties.get((index, pid, start) if (index, pid, start) in self.properties else (index, pid))
        if callable(value):
            value = value(count, start)
        if isinstance(value, list):
            value = value.pop(0) if len(value) > 1 else value[0]
        if value is None:
            raise negative()
        if isinstance(value, Exception):
            raise value
        return value

    async def memory(self, address, count, max_apdu=15):
        self.calls.append(('memory', address, count))
        return self._slice(self.memory_bytes, address, count)

    async def router_memory(self, address, count):
        self.calls.append(('router', address, count))
        return self._slice(self.router_bytes, address, count)

    @staticmethod
    def _slice(source, address, count):
        data = source.get(address)
        if isinstance(data, Exception):
            raise data
        if data is None:
            raise AssertionError(f'unscripted read at {address:#x}')
        return data[:count] if len(data) >= count else data
