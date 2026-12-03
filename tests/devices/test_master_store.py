import fcntl
import json

import pytest

from knxplain.devices.masks import master_store
from knxplain.devices.masks.master_store import MasterStore, default_root

XML = '<MaskVersion Id="MV-0705"/>'
SOURCE = {'product': 'a.knxprod', 'sha256': 'a' * 64}


def test_empty_store_has_no_active_version(tmp_path):
    assert MasterStore(tmp_path).active() is None and MasterStore(tmp_path).versions() == []


def test_install_writes_version_and_activates_last(tmp_path):
    store = MasterStore(tmp_path)
    store.install((23, 319), {'MV-0705': XML}, SOURCE, {'MV-0705': 'changed'})
    assert store.active() == (23, 319) and store.definitions((23, 319)) == {'MV-0705': XML}
    assert store.review((23, 319)) == {'MV-0705': 'changed'}
    assert store.versions() == [(23, 319)]
    assert store.source((23, 319))['product'] == 'a.knxprod' and store.source((23, 319))['installed']


def test_failed_install_keeps_previous_active(tmp_path, monkeypatch):
    store = MasterStore(tmp_path)
    store.install((23, 300), {'MV-0705': XML}, SOURCE, {})
    original = master_store.durable_write

    def failing(path, raw):
        if path.name == 'review.json':
            raise OSError('Datenträger voll')
        original(path, raw)
    monkeypatch.setattr(master_store, 'durable_write', failing)
    with pytest.raises(OSError):
        store.install((23, 319), {'MV-0705': XML}, SOURCE, {'MV-0705': 'changed'})
    assert store.active() == (23, 300)


@pytest.fixture
def store_with_two_versions(tmp_path):
    store = MasterStore(tmp_path)
    store.install((23, 300), {'MV-0705': XML}, SOURCE, {})
    store.install((23, 319), {'MV-0705': XML}, SOURCE, {'MV-0705': 'changed'})
    return store


def test_accept_marks_the_review_of_the_active_version_as_accepted(store_with_two_versions):
    store_with_two_versions.accept('MV-0705')
    assert store_with_two_versions.review((23, 319)) == {'MV-0705': 'accepted'}


def test_activating_an_older_version_keeps_all_versions_listed(store_with_two_versions):
    store_with_two_versions.activate((23, 300))
    assert store_with_two_versions.active() == (23, 300)
    assert store_with_two_versions.versions() == [(23, 300), (23, 319)]


def test_the_journal_appends_events_in_order(tmp_path):
    store = MasterStore(tmp_path)
    store.journal({'event': 'test', 'version': [23, 319]})
    store.journal({'event': 'test2'})
    lines = (tmp_path / 'journal.jsonl').read_text().splitlines()
    assert [json.loads(line)['event'] for line in lines] == ['test', 'test2']


def test_activate_unknown_version_fails(tmp_path):
    with pytest.raises(ValueError):
        MasterStore(tmp_path).activate((23, 999))


def test_accept_without_active_version_fails(tmp_path):
    with pytest.raises(ValueError):
        MasterStore(tmp_path).accept('MV-0705')


def test_the_lock_keeps_a_second_holder_out_until_it_is_released(tmp_path):
    store = MasterStore(tmp_path)
    with store.lock():
        with (tmp_path / '.lock').open('a') as other:
            with pytest.raises(BlockingIOError):
                fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    with (tmp_path / '.lock').open('a') as other:
        fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_default_root_uses_env(monkeypatch, tmp_path):
    monkeypatch.setenv('KNXPLAIN_CATALOG', str(tmp_path))
    assert default_root() == tmp_path


def test_default_root_next_to_projects(monkeypatch, tmp_path):
    monkeypatch.delenv('KNXPLAIN_CATALOG')
    monkeypatch.setenv('KNXPLAIN_PROJECTS', str(tmp_path / 'projects'))
    assert default_root() == tmp_path.resolve() / 'catalog'
