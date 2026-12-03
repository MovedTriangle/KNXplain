import json

import pytest

from knxplain.devices.masks import registry
from knxplain.devices.masks.cli import main
from knxplain.devices.masks.master_store import MasterStore

from master_data_fixtures import base_masks, install, product, updated_masks


def _journal():
    path = MasterStore().root / 'journal.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_status_of_the_base(capsys):
    assert main(['status']) == 0
    assert 'base 23/198' in capsys.readouterr().out


def test_status_names_source_and_pending_masks(capsys):
    install()
    assert main(['status']) == 0
    out = capsys.readouterr().out
    assert 'master data 23/319' in out and 'synthetisch.knxprod' in out
    assert 'MV-0705: changed' in out and 'MV-ABCD: new' in out


def test_check_writes_nothing(tmp_path, capsys):
    path = product(tmp_path / 'p.knxprod', updated_masks())
    assert main(['check', str(path), '--allow-removed']) == 0
    out = capsys.readouterr().out
    assert 'MV-0705: changed' in out and 'MV-1900: removed' in out and 'MV-ABCD: new' in out
    assert MasterStore().versions() == [] and _journal() == []


def test_check_without_difference(tmp_path, capsys):
    assert main(['check', str(product(tmp_path / 'p.knxprod', base_masks()))]) == 0
    assert 'unverändert' in capsys.readouterr().out


def test_check_of_a_broken_file_fails(tmp_path, capsys):
    (tmp_path / 'p.knxprod').write_bytes(b'kein zip')
    assert main(['check', str(tmp_path / 'p.knxprod')]) == 1


def test_update_installs(tmp_path, capsys):
    assert main(['update', str(product(tmp_path / 'p.knxprod', updated_masks())), '--allow-removed']) == 0
    assert 'Stammdaten 23/319 übernommen' in capsys.readouterr().out
    assert MasterStore().active() == (23, 319)


def test_review_shows_diff_and_accepts(capsys):
    install()
    assert main(['review', 'mv-0705']) == 0
    out = capsys.readouterr().out
    assert '-' in out and 'VerifyMode' in out and 'Value="0"' in out and 'changed' in out
    assert registry.definitions()['MV-0705'].REVIEW == 'changed'
    assert main(['review', 'MV-0705', '--accept']) == 0
    assert registry.definitions()['MV-0705'].REVIEW == 'accepted'
    assert _journal()[-1] == {**_journal()[-1], 'event': 'review', 'mask': 'MV-0705', 'version': [23, 319]}


def test_review_of_an_unknown_mask_fails(capsys):
    install()
    assert main(['review', 'MV-EEEE', '--accept']) == 1


def test_accepting_a_known_mask_without_a_pending_review_fails(capsys):
    install()
    assert main(['review', 'MV-0700', '--accept']) == 1


def test_rollback_activates_the_previous_version_and_then_the_base(capsys):
    store = install(version=(23, 250), masks=updated_masks(remove=()))
    install(store)
    assert main(['rollback']) == 0
    assert store.active() == (23, 250) and store.versions() == [(23, 250), (23, 319)]
    assert main(['rollback']) == 0
    assert store.active() is None and registry.master_data_version() == (23, 198)
    assert main(['rollback']) == 1
    assert 'No store version is active' in capsys.readouterr().err


def test_update_with_removed_masks_needs_the_flag(tmp_path, capsys):
    path = str(product(tmp_path / 'p.knxprod', updated_masks()))
    assert main(['check', path]) == 1
    assert main(['update', path]) == 1
    assert '--allow-removed' in capsys.readouterr().out and MasterStore().active() is None
    assert main(['check', path, '--allow-removed']) == 0 and MasterStore().active() is None
