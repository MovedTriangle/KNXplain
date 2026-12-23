"""Taking over newer product master data: same schema, a higher version and at least one changed or new mask."""
import fcntl
import hashlib
import json
import re
from contextlib import contextmanager
from xml.etree import ElementTree as E

import pytest

from configuration.conftest import refused, translated
from devices.mask_master import (NS, default_store, isolated_masks, mask_xml, master_xml,  # noqa: F401
                                 product_file, resource_xml, store_in, stored)
from downloads.ids import safe_id
from knxplain.devices.masks import master_update, registry
from knxplain.devices.masks.inventory import DEFINITIONS as BASE
from knxplain.devices.masks.master_store import MasterStore
from knxplain.devices.masks.master_update import MaskChange, UpdateResult, compare, consider
from knxplain.i18n import using_language

ACTIVE = (23, 199)


def mask(identifier, variant=0):
    """A mask definition; another `variant` gives another content."""
    return mask_xml(identifier, resources=[resource_xml(f'Resource{variant}')] if variant else ())


def active_store(tmp_path, **masks):
    """A store whose active version 23/199 holds MV-0701, MV-0020 and the given masks (identifier -> text)."""
    held = {'MV-0701': mask('MV-0701'), 'MV-0020': mask('MV-0020'), **masks}
    return stored(tmp_path, version=ACTIVE, masks=held)


def product(tmp_path, *masks, version=200, schema=23, name='product.knxprod'):
    return product_file(tmp_path, master_xml(masks, version=version, schema=schema), name=name)


def journal(store):
    path = store.root / 'journal.jsonl'
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []


class TestCompare:
    def root(self, *masks):
        return E.fromstring(master_xml(masks))

    def test_masks_that_are_equal_give_no_change(self, tmp_path):
        store = active_store(tmp_path)

        assert compare(self.root(mask('MV-0701'), mask('MV-0020')), store) == ()

    def test_a_mask_with_other_content_is_changed(self, tmp_path):
        store = active_store(tmp_path)

        found = compare(self.root(mask('MV-0701', 1), mask('MV-0020')), store)

        assert found == (MaskChange('MV-0701', 'changed'),)

    def test_a_mask_that_the_active_data_lack_is_new(self, tmp_path):
        found = compare(self.root(mask('MV-0701'), mask('MV-0020'), mask('MV-0799')), active_store(tmp_path))

        assert found == (MaskChange('MV-0799', 'new'),)

    def test_a_mask_that_the_product_lacks_is_removed(self, tmp_path):
        found = compare(self.root(mask('MV-0701')), active_store(tmp_path))

        assert found == (MaskChange('MV-0020', 'removed'),)

    def test_the_changes_are_sorted_by_identifier(self, tmp_path):
        store = active_store(tmp_path)

        found = compare(self.root(mask('MV-0800'), mask('MV-0701', 1), mask('MV-0799')), store)

        assert [(c.identifier, c.kind) for c in found] == [('MV-0020', 'removed'), ('MV-0701', 'changed'),
                                                          ('MV-0799', 'new'), ('MV-0800', 'new')]

    def test_the_formatting_of_the_xml_does_not_count(self, tmp_path):
        store = active_store(tmp_path)
        spaced = mask('MV-0701').replace('<HawkConfigurationData>', '\n  <HawkConfigurationData>')

        assert compare(self.root(spaced, mask('MV-0020')), store) == ()

    def test_the_prefix_of_the_namespace_does_not_count(self, tmp_path):
        store = active_store(tmp_path)
        text = E.tostring(E.fromstring(mask('MV-0701')), encoding='unicode')

        assert 'ns0:' in text
        assert compare(self.root(text, mask('MV-0020')), store) == ()

    def test_an_identifier_in_lower_case_is_the_same_mask(self, tmp_path):
        store = active_store(tmp_path)
        lower = mask('MV-0701').replace('Id="MV-0701"', 'Id="mv-0701"')

        assert compare(self.root(lower, mask('MV-0020')), store) == (MaskChange('MV-0701', 'changed'),)

    def test_without_an_active_version_the_base_is_compared(self, tmp_path):
        found = compare(self.root(BASE['MV-0701'].DEFINITION_XML), store_in(tmp_path))

        assert len(found) == len(BASE) - 1 and {c.kind for c in found} == {'removed'}
        assert 'MV-0701' not in {c.identifier for c in found}

    def test_the_default_store_is_compared_without_a_store(self):
        found = compare(self.root(BASE['MV-0701'].DEFINITION_XML))

        assert len(found) == len(BASE) - 1

    @pytest.mark.parametrize('text', [f'<MaskVersion xmlns="{NS}"/>', f'<MaskVersion xmlns="{NS}" Id=""/>',
                                      f'<MaskVersion xmlns="{NS}" Id="XX-0701"/>',
                                      f'<MaskVersion xmlns="{NS}" Id="M-0701"/>'], ids=safe_id)
    def test_a_mask_without_a_valid_identifier_is_refused(self, tmp_path, text):
        with refused() as caught:
            compare(self.root(text), active_store(tmp_path))

        assert caught.value.args[0].source == 'Invalid or duplicate mask identifier {identifier}.'

    def test_a_missing_identifier_is_named_as_such(self, tmp_path):
        with refused() as caught:
            compare(self.root(f'<MaskVersion xmlns="{NS}"/>'), active_store(tmp_path))

        assert caught.value.args[0].values['identifier'].source == 'without Id'

    def test_the_invalid_identifier_is_named(self, tmp_path):
        with refused() as caught:
            compare(self.root(f'<MaskVersion xmlns="{NS}" Id="XX-0701"/>'), active_store(tmp_path))

        assert caught.value.args[0].values == {'identifier': 'XX-0701'}

    @pytest.mark.parametrize('second', ['MV-0701', 'mv-0701'])
    def test_a_mask_listed_twice_is_refused(self, tmp_path, second):
        twice = (mask('MV-0701'), mask('MV-0701').replace('Id="MV-0701"', f'Id="{second}"'))

        with refused() as caught:
            compare(self.root(*twice), active_store(tmp_path))

        assert caught.value.args[0].values == {'identifier': 'MV-0701'}

    def test_a_mask_element_anywhere_in_the_tree_counts(self, tmp_path):
        nested = (f'<KNX xmlns="http://knx.org/xml/project/23"><A><B>{mask("MV-0701")}</B></A>'
                  f'<C>{mask("MV-0020")}</C></KNX>')

        assert compare(E.fromstring(nested), active_store(tmp_path)) == ()

    def test_other_elements_are_no_masks(self, tmp_path):
        found = compare(E.fromstring(f'<KNX xmlns="{NS}"><Other Id="MV-0701"/></KNX>'), active_store(tmp_path))

        assert {c.kind for c in found} == {'removed'}


class TestRules:
    def update(self, tmp_path, version, schema=23, **options):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'), version=version, schema=schema)
        return consider(path, store, **options)

    def test_a_newer_version_of_the_same_schema_with_a_change_is_taken_over(self, tmp_path):
        found = self.update(tmp_path, 200)

        assert (found.status, found.version) == ('updated', (23, 200))

    def test_another_schema_is_not_adopted(self, tmp_path):
        found = self.update(tmp_path, 300, schema=24)

        assert (found.status, found.version, found.changes) == ('other_schema', (24, 300), ())
        assert found.message.source == 'Master data {v}: other schema than the active master data {a}, not adopted.'
        assert found.message.values == {'v': '24/300', 'a': '23/199'}

    def test_the_active_version_is_already_active(self, tmp_path):
        found = self.update(tmp_path, 199)

        assert (found.status, found.changes) == ('already_active', ())
        assert found.message.source == 'Master data {v} are already active.'
        assert found.message.values == {'v': '23/199'}

    @pytest.mark.parametrize('version', [198, 1])
    def test_an_older_version_is_not_newer(self, tmp_path, version):
        found = self.update(tmp_path, version)

        assert found.status == 'not_newer'
        assert found.message.source == 'Master data {v} are not newer than the active master data {a}.'
        assert found.message.values == {'v': f'23/{version}', 'a': '23/199'}

    def test_the_version_is_compared_with_the_active_version_of_the_given_store(self, tmp_path):
        store = stored(tmp_path, version=(23, 205), masks={'MV-0701': mask('MV-0701')})
        path = product(tmp_path, mask('MV-0701', 1), version=200)

        found = consider(path, store)

        assert found.status == 'not_newer' and found.message.values == {'v': '23/200', 'a': '23/205'}

    def test_the_next_version_is_newer(self, tmp_path):
        assert self.update(tmp_path, 200).status == 'updated'

    def test_the_base_version_is_not_newer_than_itself_without_an_active_store_version(self, tmp_path):
        path = product(tmp_path, mask('MV-0701'), version=198)

        found = consider(path, store_in(tmp_path))

        assert (found.status, found.message.values) == ('not_newer', {'v': '23/198', 'a': '23/198'})

    def test_a_version_above_the_base_is_newer_without_an_active_store_version(self, tmp_path):
        path = product(tmp_path, mask('MV-0701'), version=199)

        found = consider(path, store_in(tmp_path), allow_removed=True)

        assert found.status == 'updated'

    def test_the_rule_stops_before_any_mask_is_compared(self, tmp_path):
        store = active_store(tmp_path)
        broken = product(tmp_path, f'<MaskVersion xmlns="{NS}"/>', version=199)

        assert consider(broken, store).status == 'already_active'

    def test_nothing_is_written_when_the_rule_refuses(self, tmp_path):
        store = active_store(tmp_path)
        before = journal(store)

        consider(product(tmp_path, mask('MV-0701', 1), version=198), store)

        assert journal(store) == before and store.active() == ACTIVE


class TestCheckWithoutApply:
    def test_a_due_update_is_reported_and_not_written(self, tmp_path):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'), mask('MV-0799'))

        found = consider(path, store, apply=False)

        assert found.status == 'update_required' and found.version == (23, 200)
        assert found.message.values == {'version': '23/200', 'changed': 1, 'new': 1, 'removed': 0, 'count': 1}
        assert found.changes == (MaskChange('MV-0701', 'changed'), MaskChange('MV-0799', 'new'))
        assert store.active() == ACTIVE and store.versions() == [ACTIVE] and journal(store) == []
        assert found.message.source == ('Master data {version} would be adopted, {changed} mask changed, {new} new, '
                                        '{removed} removed.')

    def test_several_changed_masks_use_the_plural_in_the_preview(self, tmp_path):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020', 2), mask('MV-0799'))

        found = consider(path, store, apply=False)

        assert found.message.source == ('Master data {version} would be adopted, {changed} masks changed, {new} new, '
                                        '{removed} removed.')
        assert found.message.values['changed'] == 2 and found.message.values['count'] == 2

    def test_a_removal_is_counted_in_the_preview(self, tmp_path):
        store = active_store(tmp_path)

        found = consider(product(tmp_path, mask('MV-0701', 1)), store, apply=False, allow_removed=True)

        assert found.status == 'update_required' and found.message.values['removed'] == 1

    def test_masks_without_a_difference_are_reported_and_not_journaled(self, tmp_path):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701'), mask('MV-0020'))

        found = consider(path, store, apply=False)

        assert (found.status, found.changes) == ('no_difference', ())
        assert journal(store) == []

    def test_an_unconfirmed_removal_is_reported(self, tmp_path):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701', 1))

        found = consider(path, store, apply=False)

        assert found.status == 'removal_unconfirmed' and journal(store) == []

    def test_a_rule_refusal_is_returned_as_it_is(self, tmp_path):
        store = active_store(tmp_path)

        found = consider(product(tmp_path, mask('MV-0701'), version=100), store, apply=False)

        assert found.status == 'not_newer'


class TestNoDifference:
    def test_a_checked_product_without_a_difference_is_journaled_and_changes_nothing(self, tmp_path):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701'), mask('MV-0020'), version=201)

        found = consider(path, store)

        assert (found.status, found.version) == ('no_difference', (23, 201))
        assert found.message.source == 'Master data {v} checked, masks unchanged.'
        assert found.message.values == {'v': '23/201'}
        assert store.active() == ACTIVE and store.versions() == [ACTIVE]
        entry, = journal(store)
        assert (entry['event'], entry['status'], entry['version']) == ('check', 'no_difference', [23, 201])
        assert entry['product'] == str(path) and len(entry['sha256']) == 64 and 'time' in entry

    def test_the_journal_names_the_digest_of_the_master_file(self, tmp_path):
        store = active_store(tmp_path)
        text = master_xml([mask('MV-0701'), mask('MV-0020')], version=201)

        consider(product_file(tmp_path, text), store)

        assert journal(store)[0]['sha256'] == hashlib.sha256(text.encode()).hexdigest()


class TestUpdate:
    def run_update(self, tmp_path, *masks, **options):
        store = active_store(tmp_path)
        path = product(tmp_path, *masks)
        return store, path, consider(path, store, **options)

    def test_the_new_version_is_stored_and_active(self, tmp_path):
        store, _, found = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'), mask('MV-0799'))

        assert found.status == 'updated' and store.active() == (23, 200)
        assert store.versions() == [ACTIVE, (23, 200)]
        assert set(registry.definitions(store)) == {'MV-0701', 'MV-0020', 'MV-0799'}

    def test_the_new_version_holds_every_mask_of_the_product(self, tmp_path):
        store, _, _ = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'), mask('MV-0799'))

        assert set(store.definitions((23, 200))) == {'MV-0701', 'MV-0020', 'MV-0799'}

    def test_the_stored_masks_are_the_product_masks_without_their_tail_text(self, tmp_path):
        store, _, _ = self.run_update(tmp_path, mask('MV-0701', 1) + '\n   ', mask('MV-0020') + '\n   ')

        for text in store.definitions((23, 200)).values():
            assert text.startswith('<ns0:MaskVersion') and text.endswith('</ns0:MaskVersion>')

    def test_the_old_version_stays_for_rollback(self, tmp_path):
        store, _, _ = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        assert set(store.definitions(ACTIVE)) == {'MV-0701', 'MV-0020'}

    def test_the_changed_and_new_masks_wait_for_review(self, tmp_path):
        store, _, _ = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'), mask('MV-0799'))

        assert store.review((23, 200)) == {'MV-0701': 'changed', 'MV-0799': 'new'}
        definitions = registry.definitions(store)
        assert (definitions['MV-0701'].REVIEW, definitions['MV-0020'].REVIEW,
                definitions['MV-0799'].REVIEW) == ('changed', 'accepted', 'new')

    def test_the_source_names_the_product_and_its_digest(self, tmp_path):
        store, path, _ = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        source = store.source((23, 200))
        assert source['product'] == str(path) and len(source['sha256']) == 64

    def test_the_result_names_the_changes_and_the_new_version(self, tmp_path):
        _, _, found = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'), mask('MV-0799'))

        assert found.version == (23, 200)
        assert found.changes == (MaskChange('MV-0701', 'changed'), MaskChange('MV-0799', 'new'))
        assert found.message.source == ('Master data {version} adopted, {changed} mask changed, {new} new, '
                                        '{removed} removed.')
        assert found.message.values == {'version': '23/200', 'changed': 1, 'new': 1, 'removed': 0, 'count': 1}

    def test_the_update_is_journaled(self, tmp_path):
        store, path, _ = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'), mask('MV-0799'))

        entry, = journal(store)
        assert (entry['event'], entry['status'], entry['version']) == ('update', 'updated', [23, 200])
        assert entry['product'] == str(path) and len(entry['sha256']) == 64
        assert entry['changes'] == [['MV-0701', 'changed'], ['MV-0799', 'new']]

    def test_a_removal_that_the_user_confirmed_is_taken_over_without_a_review_mark(self, tmp_path):
        store, _, found = self.run_update(tmp_path, mask('MV-0701', 1), allow_removed=True)

        assert found.status == 'updated'
        assert found.message.values == {'version': '23/200', 'changed': 1, 'new': 0, 'removed': 1, 'count': 1}
        assert found.changes == (MaskChange('MV-0020', 'removed'), MaskChange('MV-0701', 'changed'))
        assert store.review((23, 200)) == {'MV-0701': 'changed'}
        assert set(store.definitions((23, 200))) == {'MV-0701'}
        assert journal(store)[0]['changes'] == [['MV-0020', 'removed'], ['MV-0701', 'changed']]

    def test_only_a_removal_is_no_reason_for_an_update(self, tmp_path):
        store, _, found = self.run_update(tmp_path, mask('MV-0701'), allow_removed=True)

        assert found.status == 'no_difference' and store.active() == ACTIVE
        assert found.changes == (MaskChange('MV-0020', 'removed'),)

    def test_a_new_mask_alone_is_a_reason_for_an_update(self, tmp_path):
        _, _, found = self.run_update(tmp_path, mask('MV-0701'), mask('MV-0020'), mask('MV-0799'))

        assert found.status == 'updated'

    def test_a_path_given_as_text_is_accepted(self, tmp_path):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        assert consider(str(path), store).status == 'updated'

    def test_the_default_store_is_used_without_a_store(self, tmp_path):
        default = default_store(tmp_path)
        default.install(ACTIVE, {'MV-0701': mask('MV-0701')}, {}, {})
        path = product(tmp_path, mask('MV-0701', 1))

        found = consider(path)

        assert found.status == 'updated' and default.active() == (23, 200)

    def test_the_summary_for_one_changed_mask_uses_the_singular(self, tmp_path):
        _, _, found = self.run_update(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        assert found.message.source.startswith('Master data {version} adopted, {changed} mask changed')

    def test_the_summary_without_a_changed_mask_uses_the_plural(self, tmp_path):
        _, _, found = self.run_update(tmp_path, mask('MV-0701'), mask('MV-0020'), mask('MV-0799'))

        assert found.message.source.startswith('Master data {version} adopted, {changed} masks changed')
        assert found.message.values['changed'] == 0


class StoreWithRace(MasterStore):
    """A store where another process takes over the same version just before this one holds the lock."""

    def __init__(self, root, version, masks):
        super().__init__(root)
        self.race = (version, masks)

    @contextmanager
    def lock(self):
        version, masks = self.race
        MasterStore(self.root).install(version, masks, {}, {})
        with super().lock():
            yield


class TestInstallUnderTheLock:
    def test_the_rule_is_checked_again_when_the_lock_is_held(self, tmp_path):
        store = active_store(tmp_path)
        racing = StoreWithRace(store.root, (23, 200), {'MV-0701': mask('MV-0701', 1)})
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        found = consider(path, racing)

        assert found.status == 'already_active'
        assert racing.versions() == [ACTIVE, (23, 200)]
        assert journal(racing) == []

    def test_the_masks_are_compared_again_when_the_lock_is_held(self, tmp_path):
        store = active_store(tmp_path)
        same = {'MV-0701': mask('MV-0701', 1), 'MV-0020': mask('MV-0020')}
        racing = StoreWithRace(store.root, (23, 150), same)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        found = consider(path, racing)

        assert found.status == 'no_difference'
        assert racing.versions() == [(23, 150), ACTIVE] and racing.active() == (23, 150)
        assert [entry['event'] for entry in journal(racing)] == ['check']

    def test_the_lock_is_free_after_the_update(self, tmp_path):
        store = active_store(tmp_path)

        consider(product(tmp_path, mask('MV-0701', 1), mask('MV-0020')), store)

        with (store.root / '.lock').open('a') as other:
            fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


class TestRemovalUnconfirmed:
    def removal(self, tmp_path, count):
        masks = {f'MV-1{n:03X}': mask(f'MV-1{n:03X}') for n in range(count)}
        store = active_store(tmp_path, **masks)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'))
        return consider(path, store), store

    def test_a_product_that_drops_masks_needs_a_confirmation(self, tmp_path):
        found, store = self.removal(tmp_path, 2)

        assert found.status == 'removal_unconfirmed' and found.version == (23, 200)
        assert store.active() == ACTIVE and journal(store) == []

    def test_the_result_lists_all_changes_with_the_removed_masks(self, tmp_path):
        found, _ = self.removal(tmp_path, 2)

        assert found.changes == (MaskChange('MV-0701', 'changed'), MaskChange('MV-1000', 'removed'),
                                 MaskChange('MV-1001', 'removed'))

    def test_the_message_names_the_removed_masks_and_their_number(self, tmp_path):
        found, _ = self.removal(tmp_path, 2)

        assert isinstance(found.message, str)
        assert 'MV-1000, MV-1001' in found.message and '2' in found.message and '23/200' in found.message

    def numbers(self, message):
        """The standalone numbers of the message: the count of removed masks and the count that is left out."""
        return re.findall(r'(?<![\w/-])\d+(?![\w/])', message)

    @pytest.mark.parametrize('count, shown, others', [(5, 5, None), (6, 5, '1'), (7, 5, '2'), (12, 5, '7')])
    def test_at_most_five_masks_are_listed_and_the_rest_is_counted(self, tmp_path, count, shown, others):
        found, _ = self.removal(tmp_path, count)

        listed = [name for name in (f'MV-1{n:03X}' for n in range(count)) if name in found.message]
        assert listed == [f'MV-1{n:03X}' for n in range(shown)]
        assert self.numbers(found.message) == [str(count)] + ([others] if others else [])

    def test_the_names_are_separated_by_commas_inside_the_brackets(self, tmp_path):
        found, _ = self.removal(tmp_path, 5)

        assert '(MV-1000, MV-1001, MV-1002, MV-1003, MV-1004)' in found.message

    def test_the_two_sentences_are_joined_by_a_single_space(self, tmp_path):
        found, _ = self.removal(tmp_path, 2)

        assert '  ' not in found.message and 'XX' not in found.message

    def test_every_part_of_the_message_is_translated(self, tmp_path):
        with using_language('de'):
            found, _ = self.removal(tmp_path, 7)

        english = ('would be removed', 'more', 'may be incomplete', 'Adopt it', 'Master data')
        assert not [text for text in english if text.lower() in found.message.lower()]
        assert 'None' not in found.message and 'XX' not in found.message

    def test_the_message_is_in_the_language_of_the_user(self, tmp_path):
        with using_language('de'):
            german, _ = self.removal(tmp_path, 2)
        with using_language('en'):
            english, _ = self.removal(tmp_path / 'again', 2)

        assert german.message != english.message

    def test_the_confirmation_lets_the_update_pass(self, tmp_path):
        masks = {'MV-1000': mask('MV-1000')}
        store = active_store(tmp_path, **masks)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        assert consider(path, store, allow_removed=True).status == 'updated'


class TestNotCheckable:
    def result(self, tmp_path, path):
        found = consider(path, active_store(tmp_path))
        assert found.status == 'not_checkable'
        return found

    def test_a_product_without_a_master_file_cannot_be_checked(self, tmp_path):
        path = product_file(tmp_path, None, members={'other.xml': b'<x/>'})

        found = self.result(tmp_path, path)

        assert (found.version, found.changes) == (None, ())
        assert found.message.source == '{name}: master data cannot be checked (no KNX master data version).'
        assert found.message.values == {'name': 'product.knxprod'}

    def test_a_master_file_of_another_namespace_cannot_be_checked(self, tmp_path):
        text = master_xml([mask('MV-0701')]).replace('http://knx.org/xml/project/23', 'http://example.org/other/23')

        self.result(tmp_path, product_file(tmp_path, text))

    def test_a_master_file_without_a_version_cannot_be_checked(self, tmp_path):
        text = master_xml([mask('MV-0701')]).replace(' Version="198"', '')

        self.result(tmp_path, product_file(tmp_path, text))

    def test_a_master_file_without_master_data_cannot_be_checked(self, tmp_path):
        text = f'<KNX xmlns="http://knx.org/xml/project/23">{mask("MV-0701")}</KNX>'

        self.result(tmp_path, product_file(tmp_path, text))

    def test_the_namespace_of_a_prefixed_root_is_recognized(self, tmp_path):
        text = (f'<k:KNX xmlns:k="http://knx.org/xml/project/23"><k:MasterData Version="200"/></k:KNX>')
        store = active_store(tmp_path)

        found = consider(product_file(tmp_path, text), store, apply=False)

        assert found.status != 'not_checkable'


def not_a_zip(folder):
    path = folder / 'plain.knxprod'
    path.write_bytes(b'no zip')
    return path


class TestNeverRaises:
    @pytest.mark.parametrize('make', [
        lambda folder: folder / 'missing.knxprod',
        lambda folder: not_a_zip(folder),
        lambda folder: product_file(folder, 'not xml'),
        lambda folder: product_file(folder, master_xml([f'<MaskVersion xmlns="{NS}"/>'], version=200)),
        lambda folder: product_file(folder, master_xml([mask('MV-0701'), mask('MV-0701')], version=200)),
    ], ids=['missing', 'no-zip', 'no-xml', 'no-identifier', 'duplicate'])
    def test_a_failure_is_reported_as_a_result(self, tmp_path, make):
        store = active_store(tmp_path)

        found = consider(make(tmp_path), store)

        assert (found.status, found.version, found.changes) == ('failed', None, ())
        assert isinstance(found.message.values['name'], str) and 'error' in found.message.values
        assert found.message.source == 'Master data check failed for {name}: {error}'

    def test_the_result_names_the_product(self, tmp_path):
        found = consider(tmp_path / 'gone.knxprod', active_store(tmp_path))

        assert found.message.values['name'] == 'gone.knxprod'

    def test_a_failure_while_installing_is_reported_too(self, tmp_path, monkeypatch):
        store = active_store(tmp_path)
        path = product(tmp_path, mask('MV-0701', 1), mask('MV-0020'))

        def broken(*args):
            raise OSError('disk full')

        monkeypatch.setattr(MasterStore, 'install', broken)

        found = consider(path, store)

        assert found.status == 'failed' and str(found.message.values['error']) == 'disk full'
        assert store.active() == ACTIVE


class TestHelpers:
    def test_the_text_of_a_mask_has_no_tail_and_the_element_keeps_its_own(self):
        element = E.fromstring('<root><m a="1"><c/></m>\n  tail</root>')[0]

        text = master_update._text(element)

        assert text == '<m a="1"><c /></m>'
        assert element.tail == '\n  tail'

    def test_the_master_file_of_a_product_is_read_with_its_digest(self, tmp_path):
        text = master_xml([mask('MV-0701')])

        root, digest = master_update._read(product_file(tmp_path, text))

        assert root.tag.endswith('KNX') and digest == hashlib.sha256(text.encode()).hexdigest()

    def test_a_product_without_a_master_file_reads_as_nothing(self, tmp_path):
        assert master_update._read(product_file(tmp_path, None, members={'a.xml': b'<x/>'})) == (None, None)

    def test_the_label_of_a_version_joins_schema_and_version(self):
        assert master_update._label((23, 198)) == '23/198'

    def test_the_result_is_a_record(self):
        result = UpdateResult('updated', (23, 1), (MaskChange('MV-1', 'new'),), 'text')

        assert (result.status, result.version, result.changes[0].kind, result.message) == (
            'updated', (23, 1), 'new', 'text')
        with pytest.raises(AttributeError):
            result.status = 'other'

    def test_the_triggers_of_an_update_are_changed_and_new_masks(self):
        assert master_update.TRIGGERS == ('changed', 'new')

    def test_every_status_message_is_translated(self, tmp_path):
        store = active_store(tmp_path)
        results = [consider(product(tmp_path, mask('MV-0701', 1), version=v, schema=s), store, apply=False)
                   for v, s in ((300, 24), (199, 23), (100, 23), (200, 23))]
        results.append(consider(product(tmp_path, mask('MV-0701'), mask('MV-0020'), version=201), store,
                                apply=False))

        assert [r.status for r in results] == ['other_schema', 'already_active', 'not_newer', 'removal_unconfirmed',
                                               'no_difference']
        assert all(translated(r.message) for r in results if r.status != 'removal_unconfirmed')
