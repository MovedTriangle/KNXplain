"""The shipped base of mask definitions: every family lists its definitions, no definition is lost or doubled."""
import pytest

from knxplain.devices.masks.inventory import DEFINITIONS, FAMILIES, MASTER_DATA_VERSION

FAMILY_SIZES = {'dummy': 1, 'system1': 12, 'system2': 3, 'system300': 3, 'cemi_server': 2, 'system7': 6,
                'system_b': 5, 'iot_point_api': 1, 'iot_router': 1}


class TestFamilies:
    def test_the_nine_families_are_listed(self):
        assert set(FAMILIES) == set(FAMILY_SIZES)

    @pytest.mark.parametrize('family', sorted(FAMILY_SIZES))
    def test_each_family_lists_its_definitions(self, family):
        assert len(FAMILIES[family]) == FAMILY_SIZES[family]

    @pytest.mark.parametrize('family', sorted(FAMILY_SIZES))
    def test_a_definition_names_the_family_that_lists_it(self, family):
        assert {definition.FAMILY for definition in FAMILIES[family]} == {family}


class TestDefinitions:
    def test_all_definitions_of_the_pinned_master_data_are_listed(self):
        assert len(DEFINITIONS) == sum(FAMILY_SIZES.values()) == 34

    def test_a_definition_is_found_by_its_identifier(self):
        assert all(identifier == definition.DEFINITION_ID for identifier, definition in DEFINITIONS.items())

    def test_every_listed_definition_is_in_the_index(self):
        listed = {definition.DEFINITION_ID for definitions in FAMILIES.values() for definition in definitions}

        assert listed == set(DEFINITIONS)

    def test_a_definition_carries_the_mask_number_of_its_identifier(self):
        assert DEFINITIONS['MV-0701'].MASK == 0x0701

    def test_the_variants_of_one_mask_are_listed_apart_from_the_plain_mask(self):
        variants = [i for i in DEFINITIONS if i.startswith('MV-0300')]

        assert len(variants) == 3 and 'MV-0300' in DEFINITIONS


class TestMasterDataVersion:
    def test_the_base_is_the_pinned_schema_and_version(self):
        assert MASTER_DATA_VERSION == (23, 198)
