"""A mask's declared data and implemented procedures have distinct authorities."""
from dataclasses import dataclass, field
from types import MappingProxyType
from collections.abc import Mapping
from xml.etree import ElementTree as E

from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.i18n import t


def _invalid_object_reference() -> str:
    return t('Invalid ApplicationId object reference.')


@dataclass(frozen=True)
class MaskProfile:
    mask: int
    management_model: str | None
    family: str | None
    medium: str | None = None
    features: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    resources: tuple[bytes, ...] = ()
    provenance: tuple[dict, ...] = ()
    capabilities: frozenset[str] = frozenset()
    schema_source: str = 'unavailable'
    definition_id: str | None = None
    management_descriptor: str | None = None
    other_medium: str | None = None
    definition_variants: tuple[str, ...] = ()
    product_deviations: tuple[dict, ...] = ()
    # Index -> object type of the InterfaceObjects the mask declares with an index (resources at fixed positions)
    object_types: Mapping[int, int] = field(default_factory=lambda: MappingProxyType({}))

    def supports(self, capability: str) -> bool:
        return capability in self.capabilities

    def require(self, capability: str):
        if not self.supports(capability):
            raise UnsupportedMask(t('Mask 0x{mask}, management model {model}: {capability} is not supported.',
                                  mask=f'{self.mask:04X}', model=repr(self.management_model), capability=capability))

    def resource(self, name):
        matches = [r for raw in self.resources if (r := E.fromstring(raw)).get('Name') == name]
        if len(matches) > 1:
            raise UnsupportedMask(t('Ambiguous mask resource {name}.', name=name))
        if matches and 'remote' not in matches[0].get('Access', '').split():
            raise UnsupportedMask(t('Mask resource {name} does not allow remote access.', name=name))
        return matches[0] if matches else None

    def application_objects(self, fallback):
        resource = self.resource('ApplicationId')
        if resource is None:
            return fallback
        children = {c.tag.rsplit('}', 1)[-1]: c for c in resource}
        location, kind = children.get('Location'), children.get('ResourceType')
        if (location is None or kind is None or kind.get('Length') != '5'
                or location.get('AddressSpace') != 'SystemProperty' or location.get('PropertyID') != '13'
                or location.get('StartAddress') != '0'):
            raise UnsupportedMask(t('Unsupported ApplicationId mask resource.'))
        try:
            index = int(location.get('InterfaceObjectRef'))
        except (TypeError, ValueError) as error:
            raise UnsupportedMask(_invalid_object_reference()) from error
        if not 0 <= index <= 255:
            raise UnsupportedMask(_invalid_object_reference())
        return (index,)

    def describe(self) -> dict:
        return {'mask': f'0x{self.mask:04X}', 'management_model': self.management_model,
                'family': self.family, 'medium': self.medium, 'features': dict(self.features),
                'capabilities': sorted(self.capabilities), 'schema_source': self.schema_source,
                'provenance': [dict(p) for p in self.provenance],
                'definition_id': self.definition_id, 'management_descriptor': self.management_descriptor,
                'other_medium': self.other_medium, 'definition_variants': list(self.definition_variants),
                'product_deviations': [dict(d) for d in self.product_deviations],
                'declared_resources': [E.fromstring(raw).get('Name') for raw in self.resources]}
