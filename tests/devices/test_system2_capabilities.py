"""BCU2 capabilities: read evidence is independent of programming support."""
import pytest

from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import inventory
from knxplain.devices.masks.system2.capabilities import for_definition

BCU2 = ('MV-0020', 'MV-0021', 'MV-0025')


class TestBcu2Masks:
    @pytest.mark.parametrize('identifier', BCU2)
    def test_a_bcu2_reads_identity_tables_order_info_and_configuration(self, identifier):
        assert for_definition(identifier) == {'program_identity', 'tables', 'order_info', 'configuration'}

    def test_the_answer_is_an_immutable_set(self):
        assert isinstance(for_definition('MV-0020'), frozenset)
        assert isinstance(for_definition('MV-0001'), frozenset)


class TestOtherMasks:
    @pytest.mark.parametrize('identifier', ('', 'MV-0010', 'MV-0022', 'MV-0023', 'MV-0024', 'MV-0026', 'MV-0120',
                                            'MV-1020', 'mv-0020', 'MV-0020-01', ' MV-0020', 'MV-0025 ', None),
                             ids=safe_id)
    def test_a_mask_that_is_no_bcu2_has_no_capability(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_every_bcu2_definition_of_the_inventory_has_a_procedure(self):
        found = [i for i, definition in inventory.DEFINITIONS.items() if definition.FAMILY == 'system2']

        assert sorted(found) == sorted(BCU2)
