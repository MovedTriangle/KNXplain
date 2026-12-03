"""Active mask definitions: the newest activated store version, else the base modules.

Store versions and base modules together are the only authority for bus
access. Without an active store version the base inventory object itself is
returned, so code and tests see exactly the shipped modules.
"""
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from xml.etree import ElementTree as E

from knxplain.devices.masks import inventory
from knxplain.devices.masks.master_store import MasterStore, Version

BASE_REVIEW = 'accepted'


@dataclass(frozen=True)
class MaskDefinition:
    MASK: int
    DEFINITION_ID: str
    FAMILY: str | None
    MANAGEMENT_MODEL: str
    MEDIUM: str | None
    OTHER_MEDIUM: str | None
    MANAGEMENT_DESCRIPTOR: str | None
    SOURCE: str
    SOURCE_SHA256: str
    DEFINITION_XML: str
    REVIEW: str
    PRODUCT: str | None = None


_MODELS = {d.MANAGEMENT_MODEL: d.FAMILY for d in inventory.DEFINITIONS.values() if d.MANAGEMENT_MODEL != 'None'}
_cache: dict = {}


def _family(identifier, model):
    base = inventory.DEFINITIONS.get(identifier)
    return base.FAMILY if base is not None else _MODELS.get(model)


def _definition(identifier, text, store, version, review):
    root = E.fromstring(text)
    descriptor = root.get('MgmtDescriptor01')
    source = store.source(version)
    model = root.get('ManagementModel', 'None')
    return MaskDefinition(
        MASK=int(identifier.split('-')[1], 16), DEFINITION_ID=identifier, FAMILY=_family(identifier, model),
        MANAGEMENT_MODEL=model, MEDIUM=root.get('MediumTypeRefId'), OTHER_MEDIUM=root.get('OtherMediumTypeRefId'),
        MANAGEMENT_DESCRIPTOR=descriptor.lower() if descriptor else None,
        SOURCE=str(store.root / str(version[0]) / str(version[1]) / 'masks.json'),
        SOURCE_SHA256=source.get('sha256', ''), DEFINITION_XML=text,
        REVIEW=review.get(identifier, BASE_REVIEW), PRODUCT=source.get('product'))


def _stamp(path):
    try:
        status = path.stat()
    except FileNotFoundError:
        return None
    return status.st_ino, status.st_mtime_ns, status.st_size


def _active(store) -> tuple[Version | None, Mapping]:
    version = store.active()
    if version is None:
        return None, inventory.DEFINITIONS
    folder = store.root / str(version[0]) / str(version[1])
    key = (str(store.root.resolve()), _stamp(store.root / 'active.json'), _stamp(folder / 'review.json'))
    if key not in _cache:
        review = store.review(version)
        definitions = {i: _definition(i, t, store, version, review) for i, t in store.definitions(version).items()}
        _cache.clear()
        _cache[key] = (version, MappingProxyType(definitions))
    return _cache[key]


def definitions(store: MasterStore | None = None) -> Mapping[str, object]:
    return _active(store or MasterStore())[1]


def master_data_version(store: MasterStore | None = None) -> Version:
    return _active(store or MasterStore())[0] or inventory.MASTER_DATA_VERSION


def removed_in(identifier: str, store: MasterStore | None = None) -> Version | None:
    """Store version that dropped the definition, as long as the active version still lacks it."""
    store = store or MasterStore()
    active = store.active()
    if active is None:
        return None
    previous, removed = set(inventory.DEFINITIONS), None
    for version in (v for v in store.versions() if v[0] == active[0] and v <= active):
        present = set(store.definitions(version))
        if identifier in previous and identifier not in present:
            removed = version
        elif identifier in present:
            removed = None
        previous = present
    return removed
