import json
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from knxplain.devices.masks import master_update, registry
from knxplain.devices.masks.master_store import MasterStore
from knxplain.devices.masks.master_update import MaskChange, compare, consider
from xml.etree import ElementTree as E

from master_data_fixtures import base_masks, master_xml, product, updated_masks


def _journal():
    path = MasterStore().root / 'journal.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize('schema,version,mutate,status,installed,active', [
    (23, 198, True, 'not_newer', [], (23, 198)), (23, 150, True, 'not_newer', [], (23, 198)),
    (20, 999, True, 'other_schema', [], (23, 198)), (23, 319, False, 'no_difference', [], (23, 198)),
    (23, 319, True, 'updated', [(23, 319)], (23, 319))])
def test_only_newer_differing_master_data_of_schema_23_is_installed(tmp_path, schema, version, mutate, status, installed, active):
    masks = updated_masks(new=False, remove=()) if mutate else base_masks()
    result = consider(product(tmp_path / 'p.knxprod', masks, schema=schema, version=version))
    assert result.status == status
    assert MasterStore().versions() == installed
    assert registry.master_data_version() == active


def test_master_data_without_a_difference_is_journaled(tmp_path):
    consider(product(tmp_path / 'p.knxprod', base_masks(), schema=23, version=319))
    assert _journal()[-1]['status'] == 'no_difference' and _journal()[-1]['version'] == [23, 319]


def test_update_reports_changed_new_and_removed(tmp_path):
    path = product(tmp_path / 'p.knxprod', updated_masks())
    result = consider(path, allow_removed=True)
    assert result.status == 'updated' and result.version == (23, 319)
    assert result.changes == (MaskChange('MV-0705', 'changed'), MaskChange('MV-1900', 'removed'),
                              MaskChange('MV-ABCD', 'new'))
    assert result.message == 'Stammdaten 23/319 übernommen, 1 Maske geändert, 1 neu, 1 entfallen.'
    store = MasterStore()
    assert store.review((23, 319)) == {'MV-0705': 'changed', 'MV-ABCD': 'new'}
    assert 'MV-1900' not in store.definitions((23, 319)) and 'MV-0700' in store.definitions((23, 319))
    assert store.source((23, 319))['product'] == str(path) and len(store.source((23, 319))['sha256']) == 64
    assert _journal()[-1]['status'] == 'updated'


def test_stored_definitions_compare_equal_to_their_source(tmp_path):
    consider(product(tmp_path / 'p.knxprod', updated_masks()), allow_removed=True)
    root = E.fromstring(master_xml(updated_masks(), version=320))
    assert compare(root) == ()


def test_only_removed_masks_is_no_difference(tmp_path):
    result = consider(product(tmp_path / 'p.knxprod', updated_masks(change=False, new=False)))
    assert result.status == 'no_difference' and MasterStore().active() is None


def test_newer_version_after_an_update(tmp_path):
    consider(product(tmp_path / 'a.knxprod', updated_masks()), allow_removed=True)
    masks = updated_masks()
    masks['MV-0700'] = masks['MV-0700'].replace('MediumTypeRefId="MT-0"', 'MediumTypeRefId="MT-5"')
    result = consider(product(tmp_path / 'b.knxprod', masks, version=320))
    assert result.status == 'updated' and result.changes == (MaskChange('MV-0700', 'changed'),)
    assert MasterStore().versions() == [(23, 319), (23, 320)]
    assert consider(tmp_path / 'a.knxprod').status == 'not_newer'


@pytest.mark.parametrize('master_file', [
    pytest.param(lambda: master_xml(updated_masks(), master_data=False), id='no_master_data'),
    pytest.param(lambda: master_xml(updated_masks()).replace(b'http://knx.org/xml/project/23',
                                                             b'http://example.org/fremd/23'), id='foreign_schema')])
def test_missing_master_data_or_version_is_not_checkable(tmp_path, master_file):
    with zipfile.ZipFile(tmp_path / 'p.knxprod', 'w') as archive:
        archive.writestr('knx_master.xml', master_file())
    result = consider(tmp_path / 'p.knxprod')
    assert result.status == 'not_checkable' and 'nicht prüfbar' in result.message
    assert MasterStore().active() is None


def test_product_without_master_data_file_is_not_checkable(tmp_path):
    with zipfile.ZipFile(tmp_path / 'p.knxprod', 'w') as archive:
        archive.writestr('M-0001/M-0001.xml', '<KNX/>')
    assert consider(tmp_path / 'p.knxprod').status == 'not_checkable'


def test_parallel_consider_installs_once(tmp_path):
    path = product(tmp_path / 'p.knxprod', updated_masks())
    with ThreadPoolExecutor(2) as pool:
        statuses = {r.status for r in pool.map(lambda _: consider(path, allow_removed=True), range(2))}
    assert statuses == {'updated', 'already_active'}
    assert MasterStore().versions() == [(23, 319)]


def test_unreadable_archive_returns_failed(tmp_path):
    (tmp_path / 'p.knxprod').write_bytes(b'kein zip')
    result = consider(tmp_path / 'p.knxprod')
    assert result.status == 'failed' and result.message.startswith('Stammdatenprüfung fehlgeschlagen')


def test_unwritable_store_returns_failed(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise PermissionError('Zugriff verweigert')
    monkeypatch.setattr(MasterStore, 'install', broken)
    result = consider(product(tmp_path / 'p.knxprod', updated_masks()), allow_removed=True)
    assert result.status == 'failed' and 'Zugriff verweigert' in result.message
    assert MasterStore().active() is None


def test_explicit_store_is_used(tmp_path):
    store = MasterStore(tmp_path / 'eigener-speicher')
    assert consider(product(tmp_path / 'p.knxprod', updated_masks()), store, allow_removed=True).status == 'updated'
    assert store.active() == (23, 319) and MasterStore().active() is None
    assert master_update.consider(tmp_path / 'p.knxprod', store, allow_removed=True).status == 'already_active'


def test_removed_masks_need_confirmation(tmp_path):
    path = product(tmp_path / 'p.knxprod', updated_masks())
    result = consider(path)
    assert result.status == 'removal_unconfirmed' and 'MV-1900' in result.message and '--allow-removed' in result.message
    assert MaskChange('MV-1900', 'removed') in result.changes
    assert MasterStore().versions() == [] and _journal() == []
    assert consider(path, allow_removed=True).status == 'updated'


def test_removal_check_is_not_needed_without_removed_masks(tmp_path):
    assert consider(product(tmp_path / 'p.knxprod', updated_masks(remove=()))).status == 'updated'


def test_partial_master_data_is_refused(tmp_path):
    masks = {i: t for i, t in updated_masks(remove=()).items() if i in {'MV-0705', 'MV-ABCD'}}
    result = consider(product(tmp_path / 'p.knxprod', masks))
    assert result.status == 'removal_unconfirmed' and MasterStore().active() is None
    assert sum(c.kind == 'removed' for c in result.changes) == len(base_masks()) - 1
