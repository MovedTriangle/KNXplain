"""Point API capabilities: it uses an explicitly supplied CoAP resource transport."""
import pytest

from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import inventory
from knxplain.devices.masks.iot_point_api.capabilities import for_definition


class TestForDefinition:
    def test_the_point_api_mask_reads_iot_resources(self):
        assert for_definition('MV-6800') == {'iot_resources'}

    @pytest.mark.parametrize('identifier', ('', 'MV-6900', 'MV-0010', 'MV-6801', 'MV-6799', 'MV-0800', 'mv-6800',
                                            'MV-6800-01', ' MV-6800', 'MV-6800 ', None), ids=safe_id)
    def test_any_other_mask_has_no_capability(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_the_answers_are_immutable_sets(self):
        assert isinstance(for_definition('MV-6800'), frozenset)
        assert isinstance(for_definition('MV-6900'), frozenset)

    def test_the_only_point_api_definition_of_the_inventory_has_the_procedure(self):
        found = [i for i, definition in inventory.DEFINITIONS.items() if definition.FAMILY == 'iot_point_api']

        assert found == ['MV-6800']
