"""Dummy mask capabilities: the dummy descriptor requires no subsequent request."""
import pytest

from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import inventory
from knxplain.devices.masks.dummy.capabilities import for_definition


class TestForDefinition:
    def test_the_dummy_mask_has_the_dummy_capability(self):
        assert for_definition('MV-0001') == {'dummy'}

    @pytest.mark.parametrize('identifier', ('', 'MV-0010', 'MV-0002', 'MV-0000', 'MV-0101', 'MV-1001', 'mv-0001',
                                            'MV-0001-01', ' MV-0001', 'MV-0001 ', None), ids=safe_id)
    def test_any_other_mask_has_no_capability(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_the_answers_are_immutable_sets(self):
        assert isinstance(for_definition('MV-0001'), frozenset)
        assert isinstance(for_definition('MV-0010'), frozenset)

    def test_the_only_dummy_definition_of_the_inventory_has_the_procedure(self):
        found = [i for i, definition in inventory.DEFINITIONS.items() if definition.FAMILY == 'dummy']

        assert found == ['MV-0001']
