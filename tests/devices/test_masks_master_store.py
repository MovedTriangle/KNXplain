"""The versioned local master data store: complete versions, one active pointer, review marks and a journal."""
import fcntl
import json
from datetime import datetime, timezone

import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks, store_in  # noqa: F401
from knxplain.devices.masks.master_store import MasterStore, default_root

MASKS = {'MV-0701': '<m a="1"/>'}


def installed(store, version=(23, 199), masks=None, source=None, review=None):
    store.install(version, masks or MASKS, source or {'product': 'p.knxprod'}, review or {})
    return store


def stored_json(store, version, name):
    return json.loads((store.root / str(version[0]) / str(version[1]) / name).read_text(encoding='utf-8'))


class TestDefaultRoot:
    def test_the_catalog_variable_names_the_store(self, tmp_path, monkeypatch):
        monkeypatch.setenv('KNXPLAIN_CATALOG', str(tmp_path / 'chosen'))

        assert default_root() == tmp_path / 'chosen'

    def test_without_the_variable_the_store_is_next_to_the_projects_folder(self, tmp_path, monkeypatch):
        monkeypatch.delenv('KNXPLAIN_CATALOG')
        monkeypatch.setenv('KNXPLAIN_PROJECTS', str(tmp_path / 'work' / 'projects'))

        assert default_root() == (tmp_path / 'work').resolve() / 'catalog'

    def test_an_empty_catalog_variable_counts_as_unset(self, tmp_path, monkeypatch):
        monkeypatch.setenv('KNXPLAIN_CATALOG', '')
        monkeypatch.setenv('KNXPLAIN_PROJECTS', str(tmp_path / 'work' / 'projects'))

        assert default_root() == (tmp_path / 'work').resolve() / 'catalog'

    def test_without_any_variable_the_store_is_next_to_the_projects_folder_of_the_working_directory(
            self, tmp_path, monkeypatch):
        monkeypatch.delenv('KNXPLAIN_CATALOG')
        monkeypatch.delenv('KNXPLAIN_PROJECTS', raising=False)
        monkeypatch.chdir(tmp_path)

        assert default_root() == tmp_path.resolve() / 'catalog'

    def test_a_store_without_a_root_uses_the_default(self, tmp_path):
        assert MasterStore().root == tmp_path / 'default-catalog'

    def test_a_root_given_as_text_becomes_a_path(self, tmp_path):
        assert MasterStore(str(tmp_path / 'text')).root == tmp_path / 'text'


class TestReading:
    def test_an_empty_store_has_nothing_active(self, tmp_path):
        store = store_in(tmp_path)

        assert store.active() is None
        assert store.versions() == []

    def test_the_active_version_is_read_as_numbers(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199))

        assert store.active() == (23, 199)

    def test_the_active_pointer_is_read_with_numbers_from_text(self, tmp_path):
        store = store_in(tmp_path)
        store.root.mkdir(parents=True)
        (store.root / 'active.json').write_text('{"schema": "23", "version": "200"}', encoding='utf-8')

        assert store.active() == (23, 200)

    def test_a_missing_file_gives_the_empty_default(self, tmp_path):
        store = store_in(tmp_path)

        assert (store.definitions((23, 1)), store.source((23, 1)), store.review((23, 1))) == ({}, {}, {})

    def test_the_stored_definitions_source_and_review_are_returned(self, tmp_path):
        store = installed(store_in(tmp_path), source={'product': 'p', 'sha256': 'x'}, review={'MV-0701': 'new'})

        assert store.definitions((23, 199)) == MASKS
        assert store.source((23, 199))['product'] == 'p'
        assert store.review((23, 199)) == {'MV-0701': 'new'}

    def test_versions_are_listed_in_numeric_order(self, tmp_path):
        store = store_in(tmp_path)
        for version in [(23, 9), (23, 10), (7, 300), (23, 198)]:
            installed(store, version)

        assert store.versions() == [(7, 300), (23, 9), (23, 10), (23, 198)]

    def test_folders_that_are_no_complete_versions_are_ignored(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199))
        (store.root / '23' / '200').mkdir()
        (store.root / '23' / 'draft').mkdir()
        (store.root / '23' / 'notes.txt').write_text('x')
        (store.root / 'old').mkdir()
        (store.root / 'old' / '5').mkdir()
        (store.root / 'old' / '5' / 'masks.json').write_text('{}')
        (store.root / '24').write_text('a file')

        assert store.versions() == [(23, 199)]

    def test_a_schema_folder_without_a_masks_file_is_ignored(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199))
        (store.root / '24' / '1').mkdir(parents=True)

        assert store.versions() == [(23, 199)]

    def test_a_root_that_is_a_file_has_no_versions(self, tmp_path):
        root = tmp_path / 'file'
        root.write_text('x')

        assert MasterStore(root).versions() == []


class TestInstall:
    def test_a_version_is_stored_and_made_active(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199))

        assert store.active() == (23, 199)
        assert store.versions() == [(23, 199)]

    def test_a_later_install_replaces_the_active_version_and_keeps_the_old_one(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199))
        installed(store, (23, 200), {'MV-0020': '<n/>'})

        assert store.active() == (23, 200)
        assert store.definitions((23, 199)) == MASKS
        assert store.definitions((23, 200)) == {'MV-0020': '<n/>'}

    def test_the_source_gets_the_time_of_the_installation(self, tmp_path):
        before = datetime.now(timezone.utc).replace(microsecond=0)
        store = installed(store_in(tmp_path), source={'product': 'p', 'installed': 'old'})

        stamp = datetime.fromisoformat(stored_json(store, (23, 199), 'source.json')['installed'])

        assert stamp.tzinfo is not None and stamp.utcoffset().total_seconds() == 0
        assert stamp.microsecond == 0 and before <= stamp <= datetime.now(timezone.utc)

    def test_the_source_keeps_its_other_fields(self, tmp_path):
        store = installed(store_in(tmp_path), source={'product': 'p', 'sha256': 'abc'})

        assert store.source((23, 199))['product'] == 'p' and store.source((23, 199))['sha256'] == 'abc'

    def test_the_files_are_readable_sorted_json_with_unescaped_text(self, tmp_path):
        store = installed(store_in(tmp_path), masks={'b': 'Gr\u00fc\u00dfe', 'a': 'x'})

        raw = (store.root / '23' / '199' / 'masks.json').read_bytes().decode('utf-8')

        assert raw == '{\n  "a": "x",\n  "b": "Gr\u00fc\u00dfe"\n}'

    def test_the_active_pointer_is_written_as_json(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199))

        assert json.loads((store.root / 'active.json').read_text(encoding='utf-8')) == {'schema': 23, 'version': 199}


class TestFileNames:
    def names(self, folder):
        return sorted(path.name for path in folder.iterdir())

    def test_a_version_is_stored_in_three_files_and_an_active_pointer(self, tmp_path):
        store = installed(store_in(tmp_path), review={'MV-0701': 'new'})

        assert self.names(store.root) == ['23', 'active.json']
        assert self.names(store.root / '23' / '199') == ['masks.json', 'review.json', 'source.json']

    def test_accepting_keeps_the_names_of_the_files(self, tmp_path):
        store = installed(store_in(tmp_path), review={'MV-0701': 'new'})

        store.accept('MV-0701')

        assert self.names(store.root / '23' / '199') == ['masks.json', 'review.json', 'source.json']

    def test_the_journal_and_the_lock_have_their_own_files(self, tmp_path):
        store = store_in(tmp_path)

        store.journal({'n': 1})
        with store.lock():
            pass

        assert self.names(store.root) == ['.lock', 'journal.jsonl']


class TestActivate:
    def test_a_stored_version_can_be_activated_again(self, tmp_path):
        store = installed(installed(store_in(tmp_path), (23, 199)), (23, 200))

        store.activate((23, 199))

        assert store.active() == (23, 199)

    def test_a_version_that_is_not_stored_is_refused(self, tmp_path):
        store = installed(store_in(tmp_path))

        with refused() as caught:
            store.activate((23, 500))

        assert caught.value.args[0].source == 'Master data {schema}/{version} are not in the store.'
        assert store.active() == (23, 199)

    def test_a_folder_without_a_masks_file_is_not_a_version(self, tmp_path):
        store = installed(store_in(tmp_path))
        (store.root / '23' / '500').mkdir()

        with refused():
            store.activate((23, 500))

    def test_the_refusal_names_the_version(self, tmp_path):
        with refused() as caught:
            store_in(tmp_path).activate((23, 500))

        assert caught.value.args[0].values == {'schema': 23, 'version': 500}

    def test_deactivating_falls_back_to_the_base_and_keeps_the_versions(self, tmp_path):
        store = installed(store_in(tmp_path))

        store.deactivate()

        assert store.active() is None and store.versions() == [(23, 199)]

    def test_deactivating_an_empty_store_is_harmless(self, tmp_path):
        store_in(tmp_path).deactivate()


class TestAccept:
    def test_a_waiting_mask_is_marked_accepted(self, tmp_path):
        store = installed(store_in(tmp_path), review={'MV-0701': 'changed', 'MV-0020': 'new'})

        store.accept('MV-0701')

        assert store.review((23, 199)) == {'MV-0701': 'accepted', 'MV-0020': 'new'}

    def test_without_an_active_version_nothing_is_accepted(self, tmp_path):
        with refused() as caught:
            store_in(tmp_path).accept('MV-0701')

        assert caught.value.args[0].source == 'No active master data version in the store.'

    def test_a_mask_that_is_not_waiting_is_refused(self, tmp_path):
        store = installed(store_in(tmp_path), review={'MV-0020': 'new'})

        with refused() as caught:
            store.accept('MV-0701')

        assert caught.value.args[0].source == (
            '{identifier} is not waiting for review in master data {schema}/{version}.')
        assert caught.value.args[0].values == {'identifier': 'MV-0701', 'schema': 23, 'version': 199}
        assert store.review((23, 199)) == {'MV-0020': 'new'}

    def test_only_the_review_of_the_active_version_changes(self, tmp_path):
        store = installed(store_in(tmp_path), (23, 199), review={'MV-0701': 'new'})
        installed(store, (23, 200), review={'MV-0701': 'changed'})

        store.accept('MV-0701')

        assert store.review((23, 199)) == {'MV-0701': 'new'}
        assert store.review((23, 200)) == {'MV-0701': 'accepted'}


class TestJournal:
    def lines(self, store):
        return [json.loads(line) for line in (store.root / 'journal.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_an_entry_is_appended_with_the_time(self, tmp_path):
        store = store_in(tmp_path)

        store.journal({'event': 'update', 'version': [23, 199]})

        entry, = self.lines(store)
        assert entry['event'] == 'update' and entry['version'] == [23, 199]
        stamp = datetime.fromisoformat(entry['time'])
        assert stamp.tzinfo is not None and stamp.microsecond == 0

    def test_entries_follow_each_other_one_per_line(self, tmp_path):
        store = store_in(tmp_path)

        store.journal({'n': 1})
        store.journal({'n': 2})

        assert [entry['n'] for entry in self.lines(store)] == [1, 2]

    def test_the_entry_can_set_its_own_time(self, tmp_path):
        store = store_in(tmp_path)

        store.journal({'time': 'fixed', 'n': 1})

        assert self.lines(store)[0]['time'] == 'fixed'

    def test_text_is_written_unescaped_with_sorted_keys(self, tmp_path):
        store = store_in(tmp_path)

        store.journal({'b': '\u00fc', 'a': 1, 'time': 't'})

        assert (store.root / 'journal.jsonl').read_text(encoding='utf-8') == '{"a": 1, "b": "\u00fc", "time": "t"}\n'

    def test_the_store_folder_is_created(self, tmp_path):
        store = MasterStore(tmp_path / 'a' / 'b')

        store.journal({'n': 1})

        assert (tmp_path / 'a' / 'b' / 'journal.jsonl').exists()


class TestLock:
    @staticmethod
    def free(path):
        """True if another handle can take the exclusive lock at once."""
        with path.open('a') as other:
            try:
                fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            fcntl.flock(other.fileno(), fcntl.LOCK_UN)
            return True

    def test_the_lock_is_held_inside_the_block_only(self, tmp_path):
        store = store_in(tmp_path)

        with store.lock():
            assert not self.free(store.root / '.lock')

        assert self.free(store.root / '.lock')

    def test_the_lock_is_released_when_the_block_fails(self, tmp_path):
        store = store_in(tmp_path)

        with pytest.raises(RuntimeError), store.lock():
            raise RuntimeError

        assert self.free(store.root / '.lock')

    def test_the_store_folder_is_created_for_the_lock_file(self, tmp_path):
        store = MasterStore(tmp_path / 'a' / 'b')

        with store.lock():
            pass

        assert (tmp_path / 'a' / 'b' / '.lock').exists()
