"""The active mask definitions: the newest activated store version, else the shipped base."""
from types import MappingProxyType

import pytest

from devices.mask_master import isolated_masks, mask_xml, stored, store_in  # noqa: F401
from knxplain.devices.masks.master_store import MasterStore
from knxplain.devices.masks import inventory, registry
from knxplain.devices.masks.registry import (BASE_REVIEW, MaskDefinition, definitions, master_data_version,
                                             removed_in)

BASE_ONLY = 'MV-0001'  # a definition of the shipped base that no test store holds unless it says so


def masks(*identifiers, **options):
    return {identifier: mask_xml(identifier, **options) for identifier in identifiers}


class TestWithoutActiveVersion:
    def test_the_shipped_base_is_returned_as_it_is(self, tmp_path):
        assert definitions(store_in(tmp_path)) is inventory.DEFINITIONS

    def test_the_default_store_is_used_without_an_argument(self):
        assert definitions() is inventory.DEFINITIONS

    def test_the_master_data_version_is_the_pinned_one(self, tmp_path):
        assert master_data_version(store_in(tmp_path)) == (23, 198) == inventory.MASTER_DATA_VERSION

    def test_the_master_data_version_of_the_default_store(self):
        assert master_data_version() == inventory.MASTER_DATA_VERSION

    def test_a_deactivated_store_falls_back_to_the_base(self, tmp_path):
        store = stored(tmp_path)
        store.deactivate()

        assert definitions(store) is inventory.DEFINITIONS


class TestActiveVersion:
    def test_the_definitions_of_the_active_version_replace_the_base(self, tmp_path):
        found = definitions(stored(tmp_path, masks=masks('MV-0701', 'MV-0799')))

        assert set(found) == {'MV-0701', 'MV-0799'}

    def test_the_active_version_is_reported(self, tmp_path):
        assert master_data_version(stored(tmp_path, version=(23, 205))) == (23, 205)

    def test_the_default_store_follows_the_catalog_variable(self, tmp_path, monkeypatch):
        store = stored(tmp_path, masks=masks('MV-0799'))
        monkeypatch.setenv('KNXPLAIN_CATALOG', str(store.root))

        assert set(definitions()) == {'MV-0799'} and master_data_version() == (23, 199)

    def test_the_definitions_cannot_be_changed(self, tmp_path):
        found = definitions(stored(tmp_path))

        assert isinstance(found, MappingProxyType)

    def test_a_definition_is_a_frozen_record(self, tmp_path):
        found = definitions(stored(tmp_path))['MV-0701']

        assert isinstance(found, MaskDefinition)
        with pytest.raises(AttributeError):
            found.MASK = 1

    def test_the_definition_carries_its_data_from_the_xml(self, tmp_path):
        text = mask_xml('MV-0701', model='BimM112', medium='MT-5', other_medium='MT-1')

        found = definitions(stored(tmp_path, masks={'MV-0701': text}))['MV-0701']

        assert (found.MASK, found.DEFINITION_ID, found.MANAGEMENT_MODEL) == (0x0701, 'MV-0701', 'BimM112')
        assert (found.MEDIUM, found.OTHER_MEDIUM) == ('MT-5', 'MT-1')
        assert found.DEFINITION_XML == text

    def test_a_missing_model_is_the_text_none(self, tmp_path):
        found = definitions(stored(tmp_path, masks={'MV-0799': mask_xml('MV-0799', model=None)}))['MV-0799']

        assert found.MANAGEMENT_MODEL == 'None' and found.FAMILY is None

    def test_missing_media_are_none(self, tmp_path):
        found = definitions(stored(tmp_path, masks={'MV-0701': mask_xml('MV-0701', medium=None)}))['MV-0701']

        assert found.MEDIUM is None and found.OTHER_MEDIUM is None

    def test_the_mask_number_is_read_as_hexadecimal(self, tmp_path):
        found = definitions(stored(tmp_path, masks=masks('MV-07B0')))['MV-07B0']

        assert found.MASK == 0x07B0

    def test_the_descriptor_of_a_variant_is_lower_case(self, tmp_path):
        text = mask_xml('MV-0300-0100AA', descriptor='0100AA')

        found = definitions(stored(tmp_path, masks={'MV-0300-0100AA': text}))['MV-0300-0100AA']

        assert found.MASK == 0x0300 and found.MANAGEMENT_DESCRIPTOR == '0100aa'

    def test_a_definition_without_a_descriptor_has_none(self, tmp_path):
        assert definitions(stored(tmp_path))['MV-0701'].MANAGEMENT_DESCRIPTOR is None


class TestFamily:
    def test_a_definition_of_the_base_keeps_the_family_of_the_base(self, tmp_path):
        found = definitions(stored(tmp_path, masks=masks('MV-0701', model='Bcu1')))['MV-0701']

        assert found.FAMILY == 'system7'

    def test_a_new_definition_takes_the_family_of_its_management_model(self, tmp_path):
        found = definitions(stored(tmp_path, masks=masks('MV-0799', model='Bcu2')))['MV-0799']

        assert found.FAMILY == 'system2'

    def test_a_new_definition_with_an_unknown_model_has_no_family(self, tmp_path):
        found = definitions(stored(tmp_path, masks=masks('MV-0799', model='NoSuchModel')))['MV-0799']

        assert found.FAMILY is None

    def test_the_model_none_has_no_family_even_though_several_base_families_use_it(self, tmp_path):
        found = definitions(stored(tmp_path, masks=masks('MV-0799', model='None')))['MV-0799']

        assert found.FAMILY is None


class TestSourceAndReview:
    def test_the_source_path_names_the_masks_file_of_the_version(self, tmp_path):
        store = stored(tmp_path, version=(23, 201))

        found = definitions(store)['MV-0701']

        assert found.SOURCE == str(store.root / '23' / '201' / 'masks.json')

    def test_the_hash_and_the_product_come_from_the_source_file(self, tmp_path):
        store = stored(tmp_path, source={'product': 'p.knxprod', 'sha256': 'abc'})

        found = definitions(store)['MV-0701']

        assert (found.SOURCE_SHA256, found.PRODUCT) == ('abc', 'p.knxprod')

    def test_a_source_without_hash_and_product_gives_an_empty_hash_and_no_product(self, tmp_path):
        found = definitions(stored(tmp_path, source={'other': 1}))['MV-0701']

        assert (found.SOURCE_SHA256, found.PRODUCT) == ('', None)

    def test_a_definition_without_a_review_mark_counts_as_accepted(self, tmp_path):
        assert definitions(stored(tmp_path))['MV-0701'].REVIEW == BASE_REVIEW == 'accepted'

    def test_a_review_mark_is_carried_per_definition(self, tmp_path):
        store = stored(tmp_path, masks=masks('MV-0701', 'MV-0799'), review={'MV-0799': 'new'})

        found = definitions(store)

        assert (found['MV-0701'].REVIEW, found['MV-0799'].REVIEW) == ('accepted', 'new')

    def test_a_version_without_a_review_file_is_fully_accepted(self, tmp_path):
        store = stored(tmp_path)
        (store.root / '23' / '199' / 'review.json').unlink()

        assert definitions(store)['MV-0701'].REVIEW == 'accepted'


class TestCache:
    def test_the_same_version_is_built_once(self, tmp_path):
        store = stored(tmp_path)

        assert definitions(store) is definitions(store)

    def test_an_accepted_review_is_seen_at_once(self, tmp_path):
        store = stored(tmp_path, review={'MV-0701': 'changed'})
        assert definitions(store)['MV-0701'].REVIEW == 'changed'

        store.accept('MV-0701')

        assert definitions(store)['MV-0701'].REVIEW == 'accepted'

    def test_another_active_version_is_seen_at_once(self, tmp_path):
        store = stored(tmp_path, version=(23, 199), masks=masks('MV-0701'))
        assert set(definitions(store)) == {'MV-0701'}

        store.install((23, 200), masks('MV-0799'), {}, {})

        assert set(definitions(store)) == {'MV-0799'}

    def test_a_reactivated_older_version_is_seen_at_once(self, tmp_path):
        store = stored(tmp_path, version=(23, 199), masks=masks('MV-0701'))
        store.install((23, 200), masks('MV-0799'), {}, {})
        assert set(definitions(store)) == {'MV-0799'}

        store.activate((23, 199))

        assert set(definitions(store)) == {'MV-0701'}

    def test_a_store_that_moved_is_read_again_from_its_new_place(self, tmp_path):
        store = stored(tmp_path / 'old')
        assert definitions(store)['MV-0701'].SOURCE.startswith(str(store.root))
        moved = tmp_path / 'new'
        store.root.rename(moved)

        found = definitions(MasterStore(moved))['MV-0701']

        assert found.SOURCE == str(moved / '23' / '199' / 'masks.json')

    def test_an_activation_is_seen_when_no_review_file_exists(self, tmp_path):
        store = stored(tmp_path, version=(23, 199), masks=masks('MV-0701'))
        store.install((23, 200), masks('MV-0799'), {}, {})
        for version in ((23, 199), (23, 200)):
            (store.root / str(version[0]) / str(version[1]) / 'review.json').unlink()
        assert set(definitions(store)) == {'MV-0799'}

        store.activate((23, 199))

        assert set(definitions(store)) == {'MV-0701'}

    def test_two_stores_do_not_share_their_definitions(self, tmp_path):
        first = stored(tmp_path / 'one', masks=masks('MV-0701'))
        second = stored(tmp_path / 'two', masks=masks('MV-0799'))

        assert set(definitions(first)) == {'MV-0701'}
        assert set(definitions(second)) == {'MV-0799'}
        assert set(definitions(first)) == {'MV-0701'}

    def test_only_the_last_version_stays_in_the_cache(self, tmp_path):
        definitions(stored(tmp_path / 'one'))
        definitions(stored(tmp_path / 'two'))

        assert len(registry._cache) == 1

    def test_a_deactivated_store_is_not_served_from_the_cache(self, tmp_path):
        store = stored(tmp_path)
        definitions(store)

        store.deactivate()

        assert definitions(store) is inventory.DEFINITIONS


class TestRemovedIn:
    def versions(self, tmp_path, *versions, active=None):
        """A store with the given (version, masks) pairs; `active` (default: the last one) is activated at the end."""
        store = store_in(tmp_path)
        for version, identifiers in versions:
            store.install(version, masks(*identifiers) if identifiers else {}, {}, {})
        store.activate(active or versions[-1][0])
        return store

    def test_without_an_active_version_nothing_is_removed(self, tmp_path):
        assert removed_in(BASE_ONLY, store_in(tmp_path)) is None

    def test_the_default_store_is_used_without_an_argument(self):
        assert removed_in(BASE_ONLY) is None

    def test_a_definition_that_the_first_version_lacks_was_removed_there(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), ['MV-0701']))

        assert removed_in(BASE_ONLY, store) == (23, 199)

    def test_a_definition_that_the_active_version_holds_is_not_removed(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), [BASE_ONLY, 'MV-0701']))

        assert removed_in(BASE_ONLY, store) is None

    def test_the_version_that_dropped_the_definition_is_named_and_not_a_later_one(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), [BASE_ONLY]), ((23, 200), ['MV-0701']), ((23, 201), ['MV-0701']))

        assert removed_in(BASE_ONLY, store) == (23, 200)

    def test_a_definition_that_came_back_is_not_removed(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), ['MV-0701']), ((23, 200), [BASE_ONLY]))

        assert removed_in(BASE_ONLY, store) is None

    def test_a_definition_that_was_dropped_again_after_its_return_is_named_by_the_last_drop(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), ['MV-0701']), ((23, 200), [BASE_ONLY]), ((23, 201), ['MV-0701']))

        assert removed_in(BASE_ONLY, store) == (23, 201)

    def test_a_definition_that_the_base_never_had_is_dropped_by_the_version_that_lacks_it_after_one_with_it(
            self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), ['MV-0799']), ((23, 200), ['MV-0701']))

        assert removed_in('MV-0799', store) == (23, 200)

    def test_a_definition_that_never_existed_was_not_removed(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), ['MV-0701']), ((23, 200), ['MV-0701']))

        assert removed_in('MV-0799', store) is None

    def test_a_later_version_than_the_active_one_is_ignored(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), [BASE_ONLY]), ((23, 200), ['MV-0701']), active=(23, 199))

        assert removed_in(BASE_ONLY, store) is None

    def test_the_active_version_itself_counts(self, tmp_path):
        store = self.versions(tmp_path, ((23, 199), [BASE_ONLY]), ((23, 200), ['MV-0701']), active=(23, 200))

        assert removed_in(BASE_ONLY, store) == (23, 200)

    def test_versions_of_another_schema_are_ignored(self, tmp_path):
        store = self.versions(tmp_path, ((22, 100), ['MV-0701']), ((24, 50), ['MV-0701']), ((23, 199), [BASE_ONLY]),
                              active=(23, 199))

        assert removed_in(BASE_ONLY, store) is None

    def test_an_older_schema_does_not_hide_a_removal_in_the_active_schema(self, tmp_path):
        store = self.versions(tmp_path, ((22, 100), [BASE_ONLY]), ((23, 199), ['MV-0701']))

        assert removed_in(BASE_ONLY, store) == (23, 199)

    def test_versions_are_compared_by_number_and_not_by_text(self, tmp_path):
        store = self.versions(tmp_path, ((23, 9), [BASE_ONLY]), ((23, 10), ['MV-0701']))

        assert removed_in(BASE_ONLY, store) == (23, 10)
