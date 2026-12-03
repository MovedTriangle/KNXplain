from knxplain.devices.masks import inventory, registry
from knxplain.devices.masks.catalog import MaskCatalog
from knxplain.devices.masks.master_store import MasterStore
from knxplain.products.application import bundled_mask_definition

from master_data_fixtures import install, updated_masks


def test_without_store_the_base_inventory_object_is_returned():
    assert registry.definitions() is inventory.DEFINITIONS
    assert registry.master_data_version() == (23, 198)
    assert registry.removed_in('MV-1900') is None


def test_active_store_version_replaces_the_base():
    install()
    definitions = registry.definitions()
    assert definitions['MV-0705'].REVIEW == 'changed' and definitions['MV-0705'].FAMILY == 'system7'
    assert definitions['MV-0700'].REVIEW == 'accepted'
    assert definitions['MV-ABCD'].FAMILY == 'system_b' and definitions['MV-ABCD'].REVIEW == 'new'
    assert definitions['MV-ABCD'].MASK == 0xABCD and definitions['MV-ABCD'].MANAGEMENT_MODEL == 'SystemB'
    assert definitions['MV-0300-01000000000000000000'].MANAGEMENT_DESCRIPTOR == '01000000000000000000'
    assert 'MV-1900' not in definitions
    assert registry.master_data_version() == (23, 319)
    assert MaskCatalog().resolve(0x0705).features['VerifyMode'] == '0'


def test_unknown_management_model_has_no_family():
    masks = updated_masks(change=False)
    masks['MV-ABCD'] = masks['MV-ABCD'].replace('SystemB', 'Unbekannt')
    install(masks=masks)
    assert registry.definitions()['MV-ABCD'].FAMILY is None


def test_removed_mask_is_found_in_history():
    store = install(version=(23, 250), masks=updated_masks(remove=()))
    install(store, version=(23, 319))
    assert registry.removed_in('MV-1900') == (23, 319)
    assert registry.removed_in('MV-0705') is None
    assert registry.removed_in('MV-FFFF') is None


def test_removed_in_base_successor():
    install()
    assert registry.removed_in('MV-1900') == (23, 319)


def test_rollback_restores_the_previous_definitions():
    store = install(version=(23, 250), masks=updated_masks(change=False, new=False, remove=()), review={})
    install(store)
    assert 'MV-1900' not in registry.definitions()
    store.activate((23, 250))
    assert 'MV-1900' in registry.definitions() and registry.master_data_version() == (23, 250)


def test_application_takes_the_active_definition():
    install()
    definition = bundled_mask_definition('mv-0705')
    feature = next(n for n in definition.iter() if n.get('Name') == 'VerifyMode')
    assert feature.get('Value') == '0'


def test_store_in_other_root_is_ignored(tmp_path):
    install(MasterStore(tmp_path))
    assert registry.definitions() is inventory.DEFINITIONS
