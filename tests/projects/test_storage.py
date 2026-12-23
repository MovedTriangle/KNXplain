"""The project file the app owns: creating, opening, saving with a backup and a history entry. All in `tmp_path`."""
import copy
import json
import re
import time
from datetime import datetime, timedelta, timezone

import pytest

from configuration.conftest import refused, translated
from knxplain.i18n import t, using_language
from knxplain.projects import storage
from knxplain.projects.editing import rename_device
from knxplain.projects.format import META_KEY, SCHEMA_VERSION, read_project
from knxplain.projects.storage import BACKUPS_TO_KEEP, ProjectExists, ProjectStore
from projects.storage_data import ACTOR, BUTTON, create, fresh_caches, house  # noqa: F401

pytestmark = pytest.mark.usefixtures('fresh_caches')

BACKUP_NAME = re.compile(r'^project-\d{8}-\d{6}-\d{6}\.json$')


def backups(store):
    folder = store.folder / 'backups'
    return sorted(folder.iterdir()) if folder.is_dir() else []


def profile_files(store):
    return {path.name: path.read_bytes() for path in store.device_profiles_folder.glob('*.json')}


def made_old(store, count, prefix='project-2020'):
    """`count` older backups whose names sort before every new one."""
    folder = store.folder / 'backups'
    folder.mkdir(exist_ok=True)
    for number in range(count):
        (folder / f'{prefix}0101-000000-{number:06d}.json').write_text(f'old {number}')


def saved(store):
    return json.loads(store.path.read_text(encoding='utf-8'))


class TestNow:
    def test_the_time_is_utc_with_whole_seconds(self):
        before = datetime.now(timezone.utc).replace(microsecond=0)

        stamp = storage._now()

        parsed = datetime.fromisoformat(stamp)
        assert stamp.endswith('+00:00') and '.' not in stamp
        assert parsed.utcoffset() == timedelta(0)
        assert before <= parsed <= datetime.now(timezone.utc)


class TestCreate:
    def test_a_new_project_has_a_file_a_meta_block_and_its_folders(self, tmp_path):
        store = create(tmp_path, name='Home')

        assert store.path == tmp_path / 'project.json' and store.path.is_file()
        assert store.product_data_folder.is_dir() and store.device_profiles_folder.is_dir()
        assert store.meta['name'] == 'Home' and store.meta['schema_version'] == SCHEMA_VERSION

    def test_the_meta_block_without_a_source_has_no_sources_and_the_empty_project_as_detail(self, tmp_path):
        store = create(tmp_path)

        assert store.meta['sources'] == []
        assert store.meta['created'] == store.meta['modified'] == store.meta['history'][0]['at']
        assert store.meta['history'] == [{'at': store.meta['created'], 'action': 'create', 'detail': 'empty project'}]

    def test_the_source_is_listed_and_named_in_the_history(self, tmp_path):
        store = create(tmp_path, source='home.knxproj')

        assert store.meta['sources'] == ['home.knxproj']
        assert store.meta['history'][0]['detail'] == 'home.knxproj'

    def test_the_stored_project_reads_back_the_same(self, tmp_path):
        store = create(tmp_path)

        loaded = read_project(store.path)

        assert loaded[META_KEY] == store.meta
        assert loaded['devices'].keys() == store.data['devices'].keys()
        assert loaded['group_addresses'] == store.data['group_addresses']

    def test_the_facts_of_the_devices_go_into_their_profiles(self, tmp_path):
        store = create(tmp_path)

        assert sorted(profile_files(store)) == [f'acme_a_{ACTOR}.json', f'acme_a_{BUTTON}.json']

    def test_a_device_without_a_profile_name_gets_one(self, tmp_path):
        raw = house()
        del raw['devices'][ACTOR]['profile_name']

        store = create(tmp_path, raw)

        assert store.data['devices'][ACTOR]['profile_name'] == f'acme_a_{ACTOR}'
        assert f'acme_a_{ACTOR}.json' in profile_files(store)

    def test_a_device_with_an_invalid_identity_is_refused_and_nothing_is_written(self, tmp_path):
        raw = house()
        raw['devices'][ACTOR]['profile_name'] = 'wrong name'

        with refused(ValueError):
            create(tmp_path, raw)

        assert list(tmp_path.iterdir()) == []

    def test_the_input_is_not_changed_and_its_own_meta_block_is_replaced(self, tmp_path):
        raw = house()
        raw[META_KEY] = {'name': 'Foreign', 'history': ['x']}
        before = copy.deepcopy(raw)

        store = ProjectStore.create(tmp_path / 'project.json', raw, 'Mine')

        assert raw == before
        assert store.meta['name'] == 'Mine' and store.meta['history'][0]['action'] == 'create'

    def test_an_existing_project_is_not_replaced_and_stays_untouched(self, tmp_path):
        store = create(tmp_path)
        before = store.path.read_bytes()

        with refused(ProjectExists) as caught:
            create(tmp_path, name='Other')

        assert caught.value.args[0].values == {'path': store.path}
        assert store.path.read_bytes() == before and backups(store) == []

    def test_an_existing_file_that_is_no_project_is_not_replaced_either(self, tmp_path):
        (tmp_path / 'project.json').write_text('mine')

        with refused(ProjectExists):
            create(tmp_path)

        assert (tmp_path / 'project.json').read_text() == 'mine'

    def test_a_forced_creation_replaces_the_project_and_keeps_a_backup_of_the_old_file(self, tmp_path):
        first = create(tmp_path, name='First')
        old = first.path.read_bytes()

        second = create(tmp_path, name='Second', force=True)

        assert second.meta['name'] == 'Second' and read_project(second.path)[META_KEY]['name'] == 'Second'
        assert [path.read_bytes() for path in backups(second)] == [old]

    def test_an_invalid_project_does_not_replace_the_old_one_even_when_forced(self, tmp_path):
        first = create(tmp_path)
        before = first.path.read_bytes()
        broken = house()
        broken['group_addresses']['1/1/10']['communication_object_ids'] = []

        with pytest.raises(ValueError):
            create(tmp_path, broken, force=True)

        assert first.path.read_bytes() == before and backups(first) == []

    def test_a_new_project_makes_no_backup(self, tmp_path):
        store = create(tmp_path)

        assert backups(store) == [] and not (tmp_path / 'backups').exists()

    def test_the_folder_of_the_project_is_created(self, tmp_path):
        store = ProjectStore.create(tmp_path / 'a' / 'b' / 'project.json', house(), 'Deep')

        assert store.path.is_file()

    def test_the_file_is_utf_8_with_readable_umlauts(self, tmp_path):
        raw = house()
        raw['info']['name'] = 'K\u00fcche'

        store = create(tmp_path, raw, name='K\u00fcche')

        text = store.path.read_bytes().decode('utf-8')
        assert 'K\u00fcche' in text and '\\u00fc' not in text

    def test_the_project_data_of_the_store_hold_the_meta_block_under_its_key(self, tmp_path):
        store = create(tmp_path)

        assert META_KEY in store.data and store.data[META_KEY] is store.meta

    def test_a_given_profile_folder_is_not_used_by_a_created_project(self, tmp_path):
        store = create(tmp_path)

        assert store.device_profiles_folder == tmp_path / 'device-profiles'


class TestOpen:
    def test_an_opened_project_has_its_data_and_paths(self, tmp_path):
        created = create(tmp_path)

        opened = ProjectStore.open(created.path)

        assert opened.path == created.path and opened.folder == tmp_path
        assert opened.meta == created.meta
        assert opened.data['devices'][ACTOR]['manufacturer_name'] == 'Acme'

    def test_a_missing_file_is_an_error(self, tmp_path):
        with pytest.raises(OSError):
            ProjectStore.open(tmp_path / 'project.json')

    def test_the_profiles_come_from_the_folder_that_is_named(self, tmp_path):
        created = create(tmp_path / 'real')
        copy_path = tmp_path / 'staging' / 'project.json'
        copy_path.parent.mkdir()
        copy_path.write_bytes(created.path.read_bytes())

        plain = ProjectStore.open(copy_path)
        staged = ProjectStore.open(copy_path, profiles_folder=created.device_profiles_folder)

        assert plain.data['devices'][ACTOR]['profile_problem']['status'] == 'missing'
        assert 'profile_problem' not in staged.data['devices'][ACTOR]
        assert staged.device_profiles_folder == created.device_profiles_folder

    def test_a_staging_copy_that_may_not_write_profiles_leaves_them_alone(self, tmp_path):
        created = create(tmp_path / 'real')
        staged = ProjectStore.open(created.path, write_profiles=False)
        before = profile_files(created)
        raw = staged.data
        raw['devices'][ACTOR]['hardware_name'] = 'Changed'

        staged.save('change', ['x'], data=raw)

        assert profile_files(created) == before

    def test_a_normal_copy_writes_the_changed_facts_into_the_profile(self, tmp_path):
        created = create(tmp_path)
        opened = ProjectStore.open(created.path)
        raw = opened.data
        raw['devices'][ACTOR]['hardware_name'] = 'Changed'

        opened.save('change', ['x'], data=raw)

        assert profile_files(created)[f'acme_a_{ACTOR}.json'] != profile_files(created)[f'acme_a_{BUTTON}.json']
        assert b'Changed' in profile_files(created)[f'acme_a_{ACTOR}.json']

    def test_a_damaged_profile_is_left_alone_by_a_save(self, tmp_path):
        created = create(tmp_path)
        damaged = created.device_profiles_folder / f'acme_a_{ACTOR}.json'
        damaged.write_text('not json')
        opened = ProjectStore.open(created.path)

        opened.save('rename', ['x'], data=opened.data)

        assert opened.data['devices'][ACTOR]['profile_problem']['status'] == 'corrupt'
        assert damaged.read_text() == 'not json'


class TestPaths:
    def test_the_folders_belong_to_the_project_folder(self, tmp_path):
        store = create(tmp_path)

        assert store.folder == tmp_path
        assert store.product_data_folder == tmp_path / 'product-data'
        assert store.manuals_folder == tmp_path / 'manuals'
        assert store.device_profiles_folder == tmp_path / 'device-profiles'
        assert store.product_directories() == [tmp_path / 'product-data']

    def test_a_given_profile_folder_replaces_the_default(self, tmp_path):
        store = ProjectStore(tmp_path / 'project.json', {}, tmp_path / 'elsewhere')

        assert store.device_profiles_folder == tmp_path / 'elsewhere'

    def test_settings_are_those_of_the_meta_block_or_empty(self, tmp_path):
        with_settings = ProjectStore(tmp_path / 'p.json', {META_KEY: {'settings': {'a': 1}}})
        without = ProjectStore(tmp_path / 'p.json', {META_KEY: {}})

        assert with_settings.settings == {'a': 1} and without.settings == {}

    def test_the_folders_are_created_with_their_parents_and_twice_without_trouble(self, tmp_path):
        store = ProjectStore(tmp_path / 'a' / 'project.json', {}, tmp_path / 'x' / 'y' / 'profiles')

        store.ensure_folders()
        store.ensure_folders()

        assert (tmp_path / 'a' / 'product-data').is_dir() and (tmp_path / 'x' / 'y' / 'profiles').is_dir()

    def test_the_manuals_folder_is_not_created_with_the_others(self, tmp_path):
        store = create(tmp_path)

        assert not store.manuals_folder.exists()


class TestSave:
    def test_a_saved_change_reaches_the_file_and_the_store(self, tmp_path):
        store = create(tmp_path)
        raw, messages = rename_device(store.data, ACTOR, 'New name')

        store.save('rename', messages, data=raw)

        assert read_project(store.path)['devices'][ACTOR]['name'] == 'New name'
        assert store.data['devices'][ACTOR]['name'] == 'New name'

    def test_the_history_gets_one_entry_with_the_action_and_the_time_of_the_change(self, tmp_path, monkeypatch):
        store = create(tmp_path)
        created = store.meta['created']
        monkeypatch.setattr(storage, '_now', lambda: '2030-01-01T00:00:00+00:00')

        store.save('rename', ['first', 'second'], data=store.data)

        entry = store.meta['history'][-1]
        assert store.meta['modified'] == '2030-01-01T00:00:00+00:00' and entry['at'] == store.meta['modified']
        assert len(store.meta['history']) == 2 and store.meta['history'][0]['action'] == 'create'
        assert entry['action'] == 'rename' and entry['detail'] == 'first; second'
        assert entry['at'] == store.meta['modified'] and store.meta['created'] == created
        assert saved(store)['metadata']['history'][-1] == entry

    def test_the_time_of_the_change_is_the_current_time(self, tmp_path):
        store = create(tmp_path)
        before = datetime.now(timezone.utc).replace(microsecond=0)

        store.save('a', [], data=store.data)

        assert before <= datetime.fromisoformat(store.meta['modified']) <= datetime.now(timezone.utc)

    def test_the_history_is_english_in_every_language(self, tmp_path):
        store = create(tmp_path)
        with using_language('de'):
            raw, messages = rename_device(store.data, ACTOR, 'Neu')
            assert messages[0] != 'x' and translated(messages[0])
            german = str(messages[0])

            store.save('rename', messages, data=raw)

        detail = store.meta['history'][-1]['detail']
        assert detail == '1.1.1: name changed from \u201cActor\u201d to \u201cNeu\u201d'
        assert detail != german

    def test_plain_texts_stay_as_they_are(self, tmp_path):
        store = create(tmp_path)

        store.save('a', ['plain', t('Created')], data=store.data)

        assert store.meta['history'][-1]['detail'] == 'plain; Created'

    def test_no_messages_give_an_empty_detail(self, tmp_path):
        store = create(tmp_path)

        store.save('a', [], data=store.data)

        assert store.meta['history'][-1]['detail'] == ''

    def test_one_text_instead_of_a_list_is_refused_and_nothing_is_written(self, tmp_path):
        store = create(tmp_path)
        before = store.path.read_bytes()

        with pytest.raises(TypeError):
            store.save('a', 'one text', data=store.data)

        assert store.path.read_bytes() == before and backups(store) == []

    def test_without_data_the_current_data_are_saved_again(self, tmp_path):
        store = create(tmp_path)
        store.data['devices'][ACTOR]['name'] = 'Changed in memory'

        store.save('a', [], meta_update={'name': 'Other'})

        assert read_project(store.path)['devices'][ACTOR]['name'] == 'Changed in memory'
        assert store.meta['name'] == 'Other'

    def test_the_meta_block_of_the_store_wins_over_the_one_in_the_new_data(self, tmp_path):
        store = create(tmp_path, name='Mine')
        raw = copy.deepcopy(store.data)
        raw[META_KEY] = {'name': 'Theirs', 'history': [], 'created': 'x', 'modified': 'y', 'sources': [],
                         'settings': {}}

        store.save('a', [], data=raw)

        assert store.meta['name'] == 'Mine' and len(store.meta['history']) == 2

    def test_the_new_data_may_lack_a_meta_block(self, tmp_path):
        store = create(tmp_path)
        raw = copy.deepcopy(store.data)
        del raw[META_KEY]

        store.save('a', [], data=raw)

        assert store.meta['history'][-1]['action'] == 'a'

    def test_the_meta_update_changes_the_named_fields_only(self, tmp_path):
        store = create(tmp_path, name='Home', source='s')

        store.save('details', [], data=store.data, meta_update={'name': 'Other', 'settings': {'x': 1}})

        assert store.meta['name'] == 'Other' and store.meta['settings'] == {'x': 1}
        assert store.meta['sources'] == ['s'] and read_project(store.path)[META_KEY]['settings'] == {'x': 1}

    def test_a_meta_update_may_not_stay_linked_to_the_caller(self, tmp_path):
        store = create(tmp_path)
        update = {'settings': {'x': [1]}}

        store.save('a', [], data=store.data, meta_update=update)
        update['settings']['x'].append(2)

        assert store.meta['settings'] == {'x': [1]}

    def test_the_stored_data_do_not_stay_linked_to_the_caller(self, tmp_path):
        store = create(tmp_path)
        raw = copy.deepcopy(store.data)

        store.save('a', [], data=raw)
        raw['devices'][ACTOR]['name'] = 'Later'
        raw['group_addresses']['1/1/10']['name'] = 'Later'

        assert store.data['devices'][ACTOR]['name'] == 'Actor'
        assert store.data['group_addresses']['1/1/10']['name'] == 'Ceiling light on/off'

    def test_saving_without_data_does_not_change_the_data_of_the_caller_by_the_history(self, tmp_path):
        store = create(tmp_path)
        before = copy.deepcopy(store.data)

        store.save('a', [], data=None)

        assert before[META_KEY]['history'] != store.meta['history'] and len(before[META_KEY]['history']) == 1

    def test_the_input_data_stay_as_they_were(self, tmp_path):
        store = create(tmp_path)
        raw = copy.deepcopy(store.data)
        before = copy.deepcopy(raw)

        store.save('a', ['x'], data=raw, meta_update={'name': 'N'})

        assert raw == before

    def test_a_device_without_a_profile_name_gets_one_at_a_save(self, tmp_path):
        store = create(tmp_path)
        raw = copy.deepcopy(store.data)
        raw['devices'][ACTOR].pop('profile_name')

        store.save('a', [], data=raw)

        assert store.data['devices'][ACTOR]['profile_name'] == f'acme_a_{ACTOR}'

    def test_invalid_data_are_refused_before_anything_is_touched(self, tmp_path):
        store = create(tmp_path)
        before_bytes, before_data = store.path.read_bytes(), copy.deepcopy(store.data)
        broken = copy.deepcopy(store.data)
        broken['group_addresses']['1/1/10']['communication_object_ids'] = []

        with pytest.raises(ValueError):
            store.save('a', ['x'], data=broken)

        assert store.path.read_bytes() == before_bytes and backups(store) == []
        assert store.data == before_data
        assert not (tmp_path / 'project.tmp').exists()

    def test_the_name_of_a_backup_holds_the_time_in_utc(self, tmp_path, monkeypatch):
        store = create(tmp_path)
        monkeypatch.setenv('TZ', 'Asia/Tokyo')  # nine hours from UTC, so a local time would be noticed
        time.tzset()
        try:
            before = datetime.now(timezone.utc).replace(microsecond=0)
            store.save('a', [], data=store.data)
            after = datetime.now(timezone.utc)
        finally:
            monkeypatch.undo()
            time.tzset()

        stamp = re.match(r'project-(\d{8}-\d{6})-', backups(store)[0].name).group(1)
        named = datetime.strptime(stamp, '%Y%m%d-%H%M%S').replace(tzinfo=timezone.utc)
        assert before <= named <= after

    def test_the_old_file_is_kept_as_a_backup(self, tmp_path):
        store = create(tmp_path)
        old = store.path.read_bytes()

        store.save('a', [], data=store.data)

        (backup,) = backups(store)
        assert BACKUP_NAME.match(backup.name) and backup.read_bytes() == old

    def test_every_save_adds_a_backup_of_the_file_before_it(self, tmp_path):
        store = create(tmp_path)
        states = []

        for number in range(3):
            states.append(store.path.read_bytes())
            store.save('a', [str(number)], data=store.data)

        assert [path.read_bytes() for path in backups(store)] == states

    def test_a_backup_is_a_copy_and_the_folder_of_the_backups_is_in_the_project_folder(self, tmp_path):
        store = create(tmp_path)

        store.save('a', [], data=store.data)

        assert backups(store)[0].parent == tmp_path / 'backups'

    def test_at_most_thirty_backups_are_kept_and_the_oldest_go_first(self, tmp_path):
        store = create(tmp_path)
        made_old(store, BACKUPS_TO_KEEP + 4)

        store.save('a', [], data=store.data)

        names = [path.name for path in backups(store)]
        assert len(names) == BACKUPS_TO_KEEP == 30
        assert names[:-1] == [f'project-20200101-000000-{n:06d}.json' for n in range(5, BACKUPS_TO_KEEP + 4)]
        assert BACKUP_NAME.match(names[-1]) and not names[-1].startswith('project-2020')

    def test_thirty_backups_in_all_lose_none(self, tmp_path):
        store = create(tmp_path)
        made_old(store, BACKUPS_TO_KEEP - 1)

        store.save('a', [], data=store.data)

        assert len(backups(store)) == BACKUPS_TO_KEEP

    def test_thirty_old_backups_and_a_new_one_lose_the_oldest(self, tmp_path):
        store = create(tmp_path)
        made_old(store, BACKUPS_TO_KEEP)

        store.save('a', [], data=store.data)

        names = [path.name for path in backups(store)]
        assert len(names) == BACKUPS_TO_KEEP and 'project-20200101-000000-000000.json' not in names

    def test_files_in_the_backup_folder_that_are_no_backups_stay(self, tmp_path):
        store = create(tmp_path)
        made_old(store, BACKUPS_TO_KEEP + 2)
        (store.folder / 'backups' / 'notes.txt').write_text('mine')
        (store.folder / 'backups' / 'other-2019.json').write_text('mine')

        store.save('a', [], data=store.data)

        assert (store.folder / 'backups' / 'notes.txt').read_text() == 'mine'
        assert (store.folder / 'backups' / 'other-2019.json').read_text() == 'mine'
        assert len([p for p in backups(store) if p.name.startswith('project-')]) == BACKUPS_TO_KEEP

    def test_no_temporary_file_is_left_behind(self, tmp_path):
        store = create(tmp_path)

        store.save('a', [], data=store.data)

        assert sorted(p.name for p in tmp_path.iterdir()) == [
            'backups', 'device-profiles', 'product-data', 'project.json']

    def test_a_failure_while_writing_keeps_the_old_file_and_removes_the_temporary_one(self, tmp_path, monkeypatch):
        store = create(tmp_path)
        before = store.path.read_bytes()
        data_before = copy.deepcopy(store.data)

        def broken(source, target):
            raise OSError('disk full')

        monkeypatch.setattr(storage.os, 'replace', broken)
        with pytest.raises(OSError):
            store.save('a', [], data=store.data)
        monkeypatch.undo()

        assert store.path.read_bytes() == before
        assert not (tmp_path / 'project.tmp').exists()
        assert store.data == data_before

    def test_the_facts_are_stored_in_the_profile_before_the_project_file_refers_to_them(self, tmp_path, monkeypatch):
        store = create(tmp_path)
        order = []
        real_replace = storage.os.replace
        raw = copy.deepcopy(store.data)
        raw['devices'][ACTOR]['hardware_name'] = 'Changed'

        def replace(source, target):
            if target == store.path:
                order.append(b'Changed' in profile_files(store)[f'acme_a_{ACTOR}.json'])
            real_replace(source, target)

        monkeypatch.setattr(storage.os, 'replace', replace)

        store.save('a', [], data=raw)

        assert order == [True]

    def test_a_profile_with_unchanged_facts_is_not_written_again(self, tmp_path):
        store = create(tmp_path)
        before = {name: path.stat().st_mtime_ns for name, path in
                  ((p.name, p) for p in store.device_profiles_folder.glob('*.json'))}

        store.save('a', [], data=store.data)

        after = {p.name: p.stat().st_mtime_ns for p in store.device_profiles_folder.glob('*.json')}
        assert after == before

    def test_a_project_saved_under_a_given_profile_folder_writes_there(self, tmp_path):
        created = create(tmp_path / 'a', house(function=False))
        folder = tmp_path / 'elsewhere'
        opened = ProjectStore.open(created.path, profiles_folder=folder)
        raw = copy.deepcopy(opened.data)
        for device in raw['devices'].values():  # the facts of a device with a profile problem are never stored
            device.pop('profile_problem')
            device.update(manufacturer_name='Acme', hardware_name='Switch Actuator', order_number='A')

        opened.save('a', [], data=raw)

        assert (folder / f'acme_a_{ACTOR}.json').is_file()
        assert not (created.device_profiles_folder / 'new.json').exists()
        assert opened.device_profiles_folder == folder
