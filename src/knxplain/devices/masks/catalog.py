"""Resolve live descriptors against local mask data before choosing procedures.

All 34 definitions of the pinned master data have their own modules in
nine family folders. Family capability modules admit specific read procedures;
the full capture and the offline image follow the declared table resources.

The mask modules plus the local master data store (`registry`) are the only
authority for bus access, reading and programming alike, like a central
master data. Here product master data is only compared and differences are
reported; `master_update` takes newer master data over by the rule. A
differing definition from master data newer than the active version marks the
mask files as possibly outdated; programming must stop on it.
"""
import copy
import hashlib
from importlib import import_module
from types import MappingProxyType, SimpleNamespace
from xml.etree import ElementTree as E
import zipfile

from knxplain.devices.masks.errors import UnsupportedLayout, UnsupportedMask
from knxplain.devices.masks.model import MaskProfile
from knxplain.devices.masks import registry
from knxplain.devices.masks.inventory import DEFINITIONS as BASE_DEFINITIONS
from knxplain.i18n import t
from knxplain.products.application import _children, _child, _local_name, master_data_version
from knxplain.products.database import xml_database

TABLE_RESOURCES = frozenset({'GroupAddressTable', 'GroupAssociationTable', 'GroupObjectTable'})
COMMUNICATION_CAPABILITIES = frozenset({'communication_tables', 'offline_download'})
SERIAL_RESOURCE = 'DeviceSerialNumber'
MODELS = {definition.MANAGEMENT_MODEL: definition.FAMILY for definition in BASE_DEFINITIONS.values()
          if definition.MANAGEMENT_MODEL != 'None'}


def _invalid_identifier() -> str:
    return t('Invalid mask identifier in the master data.')


def _descriptor(value):
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.hex()
    try:
        if not isinstance(value, str) or len(value) != 20 or len(bytes.fromhex(value)) != 10:
            raise ValueError
    except ValueError as error:
        raise UnsupportedMask(t('Invalid management descriptor 01.')) from error
    return value.lower()


def _data(definition):
    configs = [c for c in _children(definition, 'HawkConfigurationData') if c.get('LegacyVersion') is None]
    if len(configs) > 1:
        raise UnsupportedMask(t('Ambiguous current mask configuration.'))
    features, resources = {}, ()
    if configs:
        for node in _children(_child(configs[0], 'Features'), 'Feature'):
            name = node.get('Name')
            if not name or name in features or node.get('Value') is None:
                raise UnsupportedMask(t('Ambiguous or incomplete mask features.'))
            features[name] = node.get('Value')
        resources = tuple(E.tostring(r) for r in _children(_child(configs[0], 'Resources'), 'Resource'))
    return definition.get('ManagementModel'), definition.get('MediumTypeRefId'), features, resources


def _object_types(definition):
    """Index -> object type of the current configuration's InterfaceObjects that declare an index."""
    configs = [c for c in _children(definition, 'HawkConfigurationData') if c.get('LegacyVersion') is None]
    result = {}
    for node in (_children(_child(configs[0], 'InterfaceObjects'), 'InterfaceObject') if configs else []):
        if node.get('Index') is None:
            continue  # type-addressed objects (System 300) are found through the IO list
        index = int(node.get('Index'))
        if index in result:
            raise UnsupportedMask(t('Duplicate index of an interface object in the mask.'))
        result[index] = int(node.get('ObjectType'))
    return result


def _semantic(element):
    """Ignore namespace prefixes/formatting when comparing the same resource."""
    return (_local_name(element.tag), tuple(sorted(element.attrib.items())),
            (element.text or '').strip(), tuple(_semantic(c) for c in element))


def _comparable(definition):
    values = _data(definition)
    return (*values[:3], tuple(sorted(_semantic(E.fromstring(r)) for r in values[3])),
            definition.get('OtherMediumTypeRefId'))


def _newer(version):
    active = registry.master_data_version()
    return version is not None and version[0] == active[0] and version[1] > active[1]


def _deviation(definition, reference):
    if reference is None:
        return t('The mask is missing in the mask files.')
    try:
        same = _comparable(definition) == reference
    except UnsupportedMask as error:
        return t('Invalid product mask data: {error}', error=error)
    return None if same else t('Differs from the mask file.')


def _deviations(bundled, products):
    """Product master data that differs from the mask module; reported, never applied."""
    reference = _comparable(E.fromstring(bundled.DEFINITION_XML)) if bundled else None
    result = []
    for definition, origin in products:
        reason = _deviation(definition, reference)
        if reason is not None:
            result.append({**origin, 'definition_id': definition.get('Id'), 'reason': reason,
                           'newer_master_data': _newer(origin.get('master_data_version'))})
    return tuple(result)


class MaskCatalog:
    def __init__(self):
        self._definitions = {}
        self.error = None

    def add(self, definition, *, source, sha256, master_version=None):
        identifier = definition.get('Id', '')
        try:
            mask = int(identifier.split('-')[1], 16)
            descriptor = _descriptor(definition.get('MgmtDescriptor01'))
            expected = f'MV-{mask:04X}' + (f'-{descriptor}' if descriptor else '')
            if identifier.upper() != expected.upper():
                raise ValueError
            if definition.get('MaskVersion') is not None and int(definition.get('MaskVersion')) != mask:
                raise ValueError
        except (ValueError, IndexError) as error:
            raise UnsupportedMask(_invalid_identifier()) from error
        if not identifier.startswith('MV-') or not 0 <= mask <= 0xFFFF:
            raise UnsupportedMask(_invalid_identifier())
        origin = {'source': source, 'sha256': sha256,
                  'master_data_version': list(master_version) if master_version else None}
        self._definitions.setdefault((mask, descriptor), []).append((copy.deepcopy(definition), origin))

    @classmethod
    def from_products(cls, paths):
        catalog = cls()
        for path in dict.fromkeys(paths):
            with zipfile.ZipFile(xml_database(path)) as archive:
                if 'knx_master.xml' not in archive.namelist():
                    continue
                if archive.namelist().count('knx_master.xml') != 1:
                    raise UnsupportedMask(t('Duplicate KNX master data in the product archive.'))
                raw = archive.read('knx_master.xml')
            seen, root = set(), E.fromstring(raw)
            version, digest = master_data_version(root), hashlib.sha256(raw).hexdigest()
            for definition in root.iter():
                if _local_name(definition.tag) != 'MaskVersion':
                    continue
                if definition.get('Id') in seen:
                    raise UnsupportedMask(t('Duplicate mask identifier in the product archive.'))
                seen.add(definition.get('Id'))
                catalog.add(definition, source=str(path), sha256=digest, master_version=version)
        return catalog

    def resolve(self, mask, *, management_descriptor=None):
        if type(mask) is not int or not 0 <= mask <= 0xFFFF:
            raise UnsupportedMask(t('Invalid device descriptor.'))
        if self.error:
            raise UnsupportedMask(self.error)
        descriptor = _descriptor(management_descriptor)
        identifier = f'MV-{mask:04X}' + (f'-{descriptor.upper()}' if descriptor else '')
        definitions = registry.definitions()
        bundled = definitions.get(identifier)
        deviations = _deviations(bundled, self._definitions.get((mask, descriptor), []))
        if bundled is None:
            removed = registry.removed_in(identifier)
            if removed is not None:
                raise UnsupportedMask(
                    t(
                        '{identifier} has been removed since master data {schema}/{version}.',
                        identifier=identifier,
                        schema=removed[0],
                        version=removed[1],
                    )
                )
            if descriptor is not None:
                raise UnsupportedMask(t('Unknown descriptor variant for mask 0x{mask}.', mask=f'{mask:04X}'))
            return MaskProfile(mask, None, None, product_deviations=deviations)
        definition = E.fromstring(bundled.DEFINITION_XML)
        model, medium, features, resources = _data(definition)
        capabilities, source = _capabilities(bundled, mask, identifier)
        variants = tuple(
            sorted(d.DEFINITION_ID for d in definitions.values() if d.MASK == mask and d.MANAGEMENT_DESCRIPTOR)
        )
        provenance = ({'source': bundled.SOURCE + '#' + bundled.DEFINITION_ID, 'sha256': bundled.SOURCE_SHA256,
                       **({'product': bundled.PRODUCT} if getattr(bundled, 'PRODUCT', None) else {})},)
        return MaskProfile(mask, model, bundled.FAMILY, medium, MappingProxyType(features), resources, provenance,
                           capabilities, source, bundled.DEFINITION_ID, descriptor, bundled.OTHER_MEDIUM, variants,
                           deviations, MappingProxyType(_object_types(definition)))


def _capabilities(bundled, mask, identifier):
    """Readers rely on fixed resource assumptions; changed or new definitions stay inert until reviewed."""
    if getattr(bundled, 'REVIEW', registry.BASE_REVIEW) != registry.BASE_REVIEW:
        return frozenset(), 'review_pending'
    if bundled.FAMILY is None or identifier not in BASE_DEFINITIONS:
        return frozenset(), 'declared_only'
    capabilities = import_module(f'knxplain.devices.masks.{bundled.FAMILY}.capabilities').for_definition(identifier)
    if 'tables' in capabilities and _communication_tables(bundled, mask):
        capabilities |= COMMUNICATION_CAPABILITIES
    if 'serial_identity' in capabilities and not _declares_remote(bundled, SERIAL_RESOURCE):
        capabilities -= {'serial_identity'}
    return capabilities, 'verified_implementation' if capabilities else 'declared_only'


def _declares_remote(bundled, name):
    """The active mask configuration (not a legacy one) declares the resource with bus access."""
    resources = (E.fromstring(raw) for raw in _data(E.fromstring(bundled.DEFINITION_XML))[3])
    return any(r.get('Name') == name and 'remote' in r.get('Access', '').split() for r in resources)


def _communication_tables(bundled, mask):
    """The mask file declares all three table resources."""
    from knxplain.configuration.table_formats import formatter_for
    definition = E.fromstring(bundled.DEFINITION_XML)
    names = {r.get('Name') for r in definition.iter() if _local_name(r.tag) == 'Resource'}
    if not TABLE_RESOURCES <= names:
        return False
    try:
        formatter_for(SimpleNamespace(mask_version=mask, mask_definition=definition))
    except UnsupportedLayout:
        return False
    return True


def profile_for_application(app):
    """The application selects the mask; its product master data is only compared."""
    if type(app.mask_version) is not int or not 0 <= app.mask_version <= 0xFFFF:
        raise UnsupportedMask(t('Invalid mask version of the application.'))
    catalog = MaskCatalog()
    product = getattr(app, 'product_mask_definition', None)
    for definition in (app.mask_definition, product):
        if (
            definition is not None
            and '-'.join(definition.get('Id', '').split('-')[:2]).upper() != f'MV-{app.mask_version:04X}'
        ):
            raise UnsupportedMask(t('The mask definition does not match the chosen application.'))
    if product is not None:
        catalog.add(product, source='product.knxprod/knx_master.xml', sha256=getattr(app, 'master_data_sha256', None),
                    master_version=getattr(app, 'product_master_version', None))
    selected = app.mask_definition if app.mask_definition is not None else product
    descriptor = selected.get('MgmtDescriptor01') if selected is not None else None
    return catalog.resolve(app.mask_version, management_descriptor=descriptor)


def require_current_mask_files(profile):
    """programming must not use possibly outdated mask files."""
    if profile.schema_source == 'review_pending':
        raise UnsupportedMask(
            t(
                '{definition}: the mask from {source} is waiting for review (python -m knxplain.devices.masks.cli '
                'review).',
                definition=profile.definition_id,
                source=profile.provenance[0]["source"],
            )
        )
    newer = [d['source'] for d in profile.product_deviations if d.get('newer_master_data')]
    if newer:
        raise UnsupportedMask(t('{definition}: newer differing master data in {sources}; update the mask files first.',
                              definition=profile.definition_id, sources=", ".join(newer)))
