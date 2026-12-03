"""Every ETS mask has an explicit family and definition; support remains separate."""
from xml.etree.ElementTree import fromstring

import pytest

from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.errors import UnsupportedMask

EXPECTED = {
    'system1': {0x0010,0x0011,0x0012,0x0013,0x0900,0x0910,0x0911,0x0912,0x091A,0x1011,0x1012,0x1013},
    'system2': {0x0020,0x0021,0x0025},
    'system300': {0x0300},
    'system7': {0x0700,0x0701,0x0705,0x1900,0x2705,0x5705},
    'system_b': {0x07B0,0x17B0,0x27B0,0x57B0,0x2920},
    'dummy': {0x0001}, 'cemi_server': {0x0310,0x1310},
    'iot_point_api': {0x6800}, 'iot_router': {0x6900},
}


@pytest.mark.parametrize('family,mask', [(family,mask) for family,masks in EXPECTED.items() for mask in sorted(masks)])
def test_every_known_mask_is_classified_without_product_files(family, mask):
    profile = MaskCatalog().resolve(mask)
    assert profile.family == family
    assert profile.definition_id == f'MV-{mask:04X}'
    assert profile.provenance and len(profile.provenance[0]['sha256']) == 64
    assert profile.supports('configuration') == (mask in {
        0x0010,0x0011,0x0012,0x0013,0x1011,0x1012,0x1013,0x0020,0x0021,0x0025,
        0x0700,0x0701,0x0705,0x2705,0x5705,0x07B0,0x17B0,0x27B0,0x57B0})
    # Every application mask declares the three table resources and has an ETS formatter.
    assert profile.supports('offline_download') == profile.supports('configuration')
    assert profile.supports('communication_tables') == profile.supports('configuration')
    assert not profile.supports('hardware_programming')


def test_system300_descriptor_variants_are_not_conflicting_mask_definitions():
    catalog = MaskCatalog()
    catalog.add(fromstring('<MaskVersion Id="MV-0300" MaskVersion="768" ManagementModel="PropertyBased"/>'), source='product', sha256='a'*64)
    catalog.add(fromstring('<MaskVersion Id="MV-0300-01000000000000000000" MaskVersion="768" MgmtDescriptor01="01000000000000000000" ManagementModel="PropertyBased"/>'), source='product', sha256='a'*64)
    assert catalog.resolve(0x0300).management_descriptor is None
    selected = catalog.resolve(0x0300, management_descriptor='01000000000000000000')
    assert selected.management_descriptor == '01000000000000000000'
    assert selected.definition_id == 'MV-0300-01000000000000000000'
    with pytest.raises(UnsupportedMask):
        catalog.resolve(0x0300, management_descriptor='ff'*10)


def test_system7_legacy_and_property_lsm_masks_keep_their_own_features():
    catalog = MaskCatalog()
    assert catalog.resolve(0x0700).features['PropertyMappedLsms'] == '0'
    assert catalog.resolve(0x0705).features['PropertyMappedLsms'] == '1'
    assert catalog.resolve(0x1900).medium == 'MT-0'
    assert catalog.resolve(0x1900).other_medium == 'MT-1'
    assert catalog.resolve(0x2920).other_medium == 'MT-2'


def test_the_complete_master_catalog_can_be_loaded_from_a_product_archive(tmp_path):
    import zipfile
    from knxplain.devices.masks.inventory import DEFINITIONS
    from xml.etree.ElementTree import Element, SubElement, tostring
    root = Element('KNX')
    masks = SubElement(root, 'MaskVersions')
    for definition in DEFINITIONS.values():
        masks.append(fromstring(definition.DEFINITION_XML))
    path = tmp_path / 'complete.knxprod'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('knx_master.xml', tostring(root))
    catalog = MaskCatalog.from_products([path])
    for family, numbers in EXPECTED.items():
        for mask in numbers:
            assert catalog.resolve(mask).family == family
    assert len(catalog.resolve(0x0300).definition_variants) == 2
    for descriptor in ('01000000000000000000', '01000001000000000000'):
        profile = catalog.resolve(0x0300, management_descriptor=descriptor)
        assert profile.family == 'system300' and profile.product_deviations == ()
        assert profile.provenance[0]['source'].endswith('#MV-0300-' + descriptor.upper())


def test_an_application_can_select_a_complete_system300_variant():
    from knxplain.products.application import Application
    from knxplain.devices.masks.catalog import profile_for_application
    from knxplain.devices.masks.inventory import DEFINITIONS
    identifier = 'MV-0300-01000000000000000000'
    app = Application(fromstring(f'<ApplicationProgram Id="M-0001_A-0001" MaskVersion="{identifier}"/>'))
    app.mask_definition = fromstring(DEFINITIONS[identifier].DEFINITION_XML)
    app.master_data_sha256 = 'a' * 64
    assert app.mask_version == 0x0300
    assert profile_for_application(app).definition_id == identifier


@pytest.mark.parametrize('identifier', ['MV-0300-garbage', 'MV-0300-01', 'MV-0300-'+'xx'*10, 'MV-0300-'])
def test_invalid_descriptor_suffixes_are_not_silently_treated_as_base_masks(identifier):
    from knxplain.products.application import Application
    app = Application(fromstring(f'<ApplicationProgram Id="M-0001_A-0001" MaskVersion="{identifier}"/>'))
    assert app.mask_version is None


@pytest.mark.parametrize('family,masks', EXPECTED.items())
def test_every_family_schema_lists_all_of_its_concrete_masks(family, masks):
    from importlib import import_module
    schema = import_module(f'knxplain.devices.masks.{family}.schema')
    assert schema.DECLARED_MASKS == masks
