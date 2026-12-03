"""Mask files are the authority for bus access; product master data is only compared.

Like ETS's central master data: product copies never apply, and a newer
differing definition of the same schema blocks programming until the mask
files are updated.
"""
import hashlib
import zipfile
from types import SimpleNamespace
from xml.etree.ElementTree import fromstring, tostring

import pytest

from knxplain.devices.masks.catalog import MaskCatalog, profile_for_application, require_current_mask_files
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.inventory import DEFINITIONS, MASTER_DATA_VERSION
from knxplain.downloads.execution_profile import execution_model


def definition(mask='0705', model='BimM112', value='1'):
    return fromstring(f'<MaskVersion Id="MV-{mask}" ManagementModel="{model}" MediumTypeRefId="MT-0">'
                      '<HawkConfigurationData><Features>'
                      f'<Feature Name="VerifyMode" Value="{value}"/>'
                      '<Feature Name="FirstAppObjectIdx" Value="5"/>'
                      '</Features><Resources/></HawkConfigurationData></MaskVersion>')


def bundled(identifier='MV-0705'):
    return fromstring(DEFINITIONS[identifier].DEFINITION_XML)


def reasons(profile):
    return [(d['source'], d['reason']) for d in profile.product_deviations]


def test_mask_file_supplies_features_and_provenance_and_reports_differing_product_data():
    catalog = MaskCatalog()
    catalog.add(definition(value='0'), source='local-product', sha256='a' * 64)
    profile = catalog.resolve(0x0705)
    assert profile.features['VerifyMode'] == '1'
    assert profile.provenance == ({'source': DEFINITIONS['MV-0705'].SOURCE + '#MV-0705',
                                   'sha256': DEFINITIONS['MV-0705'].SOURCE_SHA256},)
    assert reasons(profile) == [('local-product', 'Weicht von der Maskendatei ab.')]
    assert profile.describe()['product_deviations'][0]['definition_id'] == 'MV-0705'
    assert profile.supports('configuration') and not profile.supports('hardware_programming')


def test_identical_product_data_reports_nothing():
    catalog = MaskCatalog()
    catalog.add(bundled('MV-07B0'), source='product', sha256='a' * 64)
    assert catalog.resolve(0x07B0).product_deviations == ()


def test_product_mask_outside_the_mask_files_is_reported_and_unavailable():
    catalog = MaskCatalog()
    catalog.add(fromstring('<MaskVersion Id="MV-ABCD" ManagementModel="SystemB"/>'), source='product', sha256='a' * 64)
    profile = catalog.resolve(0xABCD)
    assert profile.schema_source == 'unavailable' and profile.family is None
    assert reasons(profile) == [('product', 'Maske fehlt in den Maskendateien.')]


def test_conflicting_product_data_is_reported_not_applied():
    catalog = MaskCatalog()
    catalog.add(definition(), source='first', sha256='a' * 64)
    catalog.add(definition(model='SystemB'), source='second', sha256='b' * 64)
    node = definition()
    node.set('MediumTypeRefId', 'MT-2')
    catalog.add(node, source='third', sha256='c' * 64)
    profile = catalog.resolve(0x0705)
    assert (profile.management_model, profile.family, profile.medium) == ('BimM112', 'system7', 'MT-0')
    assert [s for s, _ in reasons(profile)] == ['first', 'second', 'third']


@pytest.mark.parametrize('mask', ['17B0', '2705', '0300'])
def test_capabilities_come_from_the_mask_file_rules_only(mask):
    profile = MaskCatalog().resolve(int(mask, 16))
    assert profile.supports('offline_download') == profile.supports('communication_tables') == (mask != '0300')
    assert profile.supports('tables') == (mask != '0300')
    assert not profile.supports('table_allocations')


def test_mask_definition_for_another_application_is_rejected():
    app = SimpleNamespace(mask_version=0x07B0, mask_definition=bundled(), product_mask_definition=None)
    with pytest.raises(UnsupportedMask, match='passt nicht'):
        profile_for_application(app)
    app = SimpleNamespace(mask_version=0x07B0, mask_definition=bundled('MV-07B0'), product_mask_definition=definition())
    with pytest.raises(UnsupportedMask, match='passt nicht'):
        profile_for_application(app)


def application_with_differing_master_data(version):
    return SimpleNamespace(mask_version=0x0705, mask_definition=bundled(), product_mask_definition=definition(value='0'),
                           product_master_version=version, master_data_sha256='a' * 64)


def test_newer_master_data_of_the_same_schema_blocks_programming():
    app = application_with_differing_master_data((23, MASTER_DATA_VERSION[1] + 1))
    profile = profile_for_application(app)
    assert profile.features['VerifyMode'] == '1'
    assert profile.product_deviations[0]['newer_master_data'] is True
    with pytest.raises(UnsupportedMask, match='neuere abweichende Stammdaten'):
        require_current_mask_files(profile)
    with pytest.raises(ValueError, match='neuere abweichende Stammdaten'):
        execution_model(app)


@pytest.mark.parametrize('version', [None, (23, MASTER_DATA_VERSION[1]), (20, 999)],
                         ids=['no_version', 'same_version', 'other_schema'])
def test_master_data_that_is_not_newer_of_the_same_schema_does_not_block_programming(version):
    app = application_with_differing_master_data(version)
    profile = profile_for_application(app)
    assert profile.features['VerifyMode'] == '1'
    assert profile.product_deviations[0]['newer_master_data'] is False
    require_current_mask_files(profile)
    assert execution_model(app) == 'BimM112'


def test_newer_identical_master_data_does_not_block():
    app = SimpleNamespace(mask_version=0x0705, mask_definition=bundled(), product_mask_definition=bundled(),
                          product_master_version=(23, 999), master_data_sha256='a' * 64)
    assert execution_model(app) == 'BimM112'


def test_product_catalog_keeps_hash_and_master_version(tmp_path):
    raw = (b'<KNX xmlns="http://knx.org/xml/project/23"><MasterData Version="250"/><MaskVersions>'
           + tostring(definition(value='0')) + b'</MaskVersions></KNX>')
    path = tmp_path / 'local.knxprod'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('knx_master.xml', raw)
    deviation = MaskCatalog.from_products([path, path]).resolve(0x0705).product_deviations
    assert len(deviation) == 1
    assert deviation[0]['source'] == str(path) and deviation[0]['sha256'] == hashlib.sha256(raw).hexdigest()
    assert deviation[0]['master_data_version'] == [23, 250] and deviation[0]['newer_master_data']


def test_changed_mask_has_no_capabilities_until_accepted():
    from master_data_fixtures import install
    store = install()
    profile = MaskCatalog().resolve(0x0705)
    assert profile.schema_source == 'review_pending' and not profile.supports('tables')
    assert profile.features['VerifyMode'] == '0' and profile.provenance[0]['product'] == 'synthetisch.knxprod'
    with pytest.raises(UnsupportedMask, match='wartet auf Prüfung'):
        require_current_mask_files(profile)
    store.accept('MV-0705')
    profile = MaskCatalog().resolve(0x0705)
    assert profile.supports('tables') and profile.schema_source == 'verified_implementation'
    require_current_mask_files(profile)


def test_programming_is_blocked_for_a_pending_mask():
    from master_data_fixtures import install
    install()
    app = SimpleNamespace(mask_version=0x0705, mask_definition=bundled(), product_mask_definition=None)
    with pytest.raises(ValueError, match='wartet auf Prüfung'):
        execution_model(app)


def test_new_mask_is_declared_without_capabilities_even_when_accepted():
    from master_data_fixtures import install, updated_masks
    masks = updated_masks()
    masks['MV-ABCD'] = masks['MV-ABCD'].replace('SystemB', 'Unbekannt')
    store = install(masks=masks)
    assert MaskCatalog().resolve(0xABCD).schema_source == 'review_pending'
    store.accept('MV-ABCD')
    profile = MaskCatalog().resolve(0xABCD)
    assert profile.family is None and profile.capabilities == frozenset() and profile.schema_source == 'declared_only'


def test_unchanged_mask_keeps_its_capabilities_in_a_store_version():
    from master_data_fixtures import install
    install()
    profile = MaskCatalog().resolve(0x07B0)
    assert profile.supports('tables') and profile.schema_source == 'verified_implementation'


def test_removed_mask_names_the_version():
    from master_data_fixtures import install
    install()
    with pytest.raises(UnsupportedMask, match='MV-1900 ist seit Stammdaten 23/319 entfallen'):
        MaskCatalog().resolve(0x1900)


def with_definition_xml(monkeypatch, identifier, xml):
    """Resolve against a synthetic variant of one bundled definition; the mask files stay untouched."""
    from knxplain.devices.masks import registry
    original = registry.definitions()
    variant = SimpleNamespace(**{**vars(original[identifier]), 'DEFINITION_XML': xml})
    monkeypatch.setattr(registry, 'definitions', lambda store=None: {**original, identifier: variant})


@pytest.mark.parametrize('mask', ['091A', '0912'])
def test_coupler_091a_has_serial_identity_and_coupler_address(mask):
    profile = MaskCatalog().resolve(int(mask, 16))
    assert profile.supports('serial_identity') and profile.supports('coupler_address')
    assert profile.supports('filter_table') and profile.schema_source == 'verified_implementation'


@pytest.mark.parametrize('access', [None, 'local2'])
def test_serial_identity_dropped_without_device_serial_resource(monkeypatch, access):
    xml = DEFINITIONS['MV-091A'].DEFINITION_XML
    declared = '<ns0:Resource Name="DeviceSerialNumber" Access="remote local2">'
    assert declared in xml
    replacement = ('<ns0:Resource Name="Other" Access="remote local2">' if access is None
                   else f'<ns0:Resource Name="DeviceSerialNumber" Access="{access}">')
    with_definition_xml(monkeypatch, 'MV-091A', xml.replace(declared, replacement))
    profile = MaskCatalog().resolve(0x091A)
    assert not profile.supports('serial_identity')
    assert profile.supports('coupler_address') and profile.supports('filter_table')


@pytest.mark.parametrize('mask,has_serial_identity', [
    ('0900', False),
    ('0910', False),
    ('0911', False),
    ('0912', True),
    ('091A', True),
])
def test_serial_identity_follows_the_declaration_of_each_coupler_mask(mask, has_serial_identity):
    profile = MaskCatalog().resolve(int(mask, 16))
    assert profile.supports('serial_identity') is has_serial_identity
    assert profile.supports('coupler_address')



@pytest.mark.parametrize('mask', ['0900', '0910', '0911', '0912', '091A'])
def test_coupler_still_has_no_program_identity(mask):
    profile = MaskCatalog().resolve(int(mask, 16))
    assert not any(profile.supports(name) for name in ('program_identity', 'tables', 'configuration'))
    assert profile.supports('filter_table')


def test_newer_master_data_is_measured_against_the_active_version():
    from master_data_fixtures import install
    install(masks=None, review={})
    app = SimpleNamespace(mask_version=0x0700, mask_definition=bundled('MV-0700'),
                          product_mask_definition=definition('0700', value='0'),
                          product_master_version=(23, 300), master_data_sha256='a' * 64)
    assert profile_for_application(app).product_deviations[0]['newer_master_data'] is False
    app.product_master_version = (23, 320)
    assert profile_for_application(app).product_deviations[0]['newer_master_data'] is True
