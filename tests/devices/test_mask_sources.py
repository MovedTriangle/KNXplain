"""Each bundled mask module matches its own embedded definition."""
from xml.etree import ElementTree as E

from knxplain.devices.masks.inventory import DEFINITIONS, FAMILIES


def test_modules_match_their_embedded_definition():
    assert len({d.SOURCE for d in DEFINITIONS.values()}) == 1
    assert len({d.SOURCE_SHA256 for d in DEFINITIONS.values()}) == 1
    for family, definitions in FAMILIES.items():
        for definition in definitions:
            xml = E.fromstring(definition.DEFINITION_XML)
            descriptor = xml.get('MgmtDescriptor01')
            assert definition.FAMILY == family
            assert definition.DEFINITION_ID == xml.get('Id')
            assert definition.MASK == int(xml.get('MaskVersion'))
            assert definition.MANAGEMENT_MODEL == xml.get('ManagementModel')
            assert definition.MEDIUM == xml.get('MediumTypeRefId')
            assert definition.OTHER_MEDIUM == xml.get('OtherMediumTypeRefId')
            assert definition.MANAGEMENT_DESCRIPTOR == (descriptor.lower() if descriptor else None)
            assert definition.__name__.rsplit('.', 1)[1] == (
                f'mask_{definition.MASK:04x}' + (f'_{descriptor.lower()}' if descriptor else ''))
