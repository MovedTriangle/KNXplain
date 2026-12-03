from pathlib import Path

from knxplain.web.launcher import product_directories
from knxplain.projects.storage import ProjectStore


def empty_project(tmp_path):
    return ProjectStore.create(tmp_path / 'haus' / 'project.json', {
        'info': {'name': 'Haus'}, 'devices': {}, 'communication_objects': {},
        'group_addresses': {}, 'locations': {}, 'group_ranges': {},
    }, 'Haus')


def test_project_owns_product_data_and_profiles(tmp_path, monkeypatch):
    store = empty_project(tmp_path)
    assert store.product_data_folder == store.folder / 'product-data'
    assert store.device_profiles_folder == store.folder / 'device-profiles'
    assert store.product_data_folder.is_dir() and store.device_profiles_folder.is_dir()
    # Old settings and environment must not move another project's sources in.
    store.meta['settings'] = {'product_directories': ['/elsewhere']}
    monkeypatch.setenv('KNXPLAIN_PRODUCTS', '/elsewhere')
    assert product_directories(store) == [store.folder / 'product-data']






def test_imported_project_gets_both_directories(tmp_path):
    from knxplain.projects.catalog import import_file
    store = empty_project(tmp_path / 'original')
    slug = import_file(tmp_path / 'imported', store.path.read_bytes())
    folder = tmp_path / 'imported' / slug
    assert (folder / 'product-data').is_dir()
    assert (folder / 'device-profiles').is_dir()


def test_profile_directory_follows_project_even_with_external_drafts(tmp_path):
    from knxplain.configuration.service import ConfigurationDraft
    store = empty_project(tmp_path)
    external_config = tmp_path / 'external-drafts' / 'configuration.json'
    external_config.parent.mkdir(parents=True, exist_ok=True)
    configuration = ConfigurationDraft(lambda: None, store.product_directories(), external_config,
                                        profiles_directory=store.device_profiles_folder)
    assert configuration.profile_store.folder == store.device_profiles_folder
