"""cEMI server capabilities: management of the server object is distinct from application management."""
import pytest

from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import inventory
from knxplain.devices.masks.cemi_server.capabilities import for_definition


class TestForDefinition:
    @pytest.mark.parametrize('identifier', ('MV-0310', 'MV-1310'))
    def test_a_cemi_server_mask_reports_its_server_info(self, identifier):
        assert for_definition(identifier) == {'cemi_server_info'}

    @pytest.mark.parametrize('identifier', ('', 'MV-0010', 'MV-0300', 'MV-0311', 'MV-1311', 'MV-0001', 'MV-0320',
                                            'mv-0310', 'MV-0310-01', ' MV-1310', 'MV-1310 ', None), ids=safe_id)
    def test_any_other_mask_has_no_capability(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_the_answers_are_immutable_sets(self):
        assert isinstance(for_definition('MV-0310'), frozenset)
        assert isinstance(for_definition('MV-0010'), frozenset)

    def test_every_cemi_server_definition_of_the_inventory_has_a_procedure(self):
        found = [i for i, definition in inventory.DEFINITIONS.items() if definition.FAMILY == 'cemi_server']

        assert sorted(found) == ['MV-0310', 'MV-1310']
