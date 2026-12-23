"""BCU1 capabilities: which concrete application and coupler masks have a verified procedure."""
import pytest

from devices.mask_master import isolated_masks  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks import inventory
from knxplain.devices.masks.system1.capabilities import for_definition

APPLICATIONS = ('MV-0010', 'MV-0011', 'MV-0012', 'MV-0013', 'MV-1011', 'MV-1012', 'MV-1013')
COUPLERS = ('MV-0900', 'MV-0910', 'MV-0911', 'MV-0912', 'MV-091A')


class TestApplicationMasks:
    @pytest.mark.parametrize('identifier', APPLICATIONS)
    def test_an_application_mask_reads_identity_tables_and_configuration(self, identifier):
        assert for_definition(identifier) == {'program_identity', 'tables', 'configuration'}

    @pytest.mark.parametrize('identifier', APPLICATIONS)
    def test_an_application_mask_has_no_coupler_procedure(self, identifier):
        assert not for_definition(identifier) & {'filter_table', 'coupler_address', 'serial_identity'}


class TestCouplerMasks:
    @pytest.mark.parametrize('identifier', COUPLERS)
    def test_a_coupler_reads_its_filter_table_and_can_be_addressed_by_serial_number(self, identifier):
        assert for_definition(identifier) == {'filter_table', 'serial_identity', 'coupler_address'}

    @pytest.mark.parametrize('identifier', COUPLERS)
    def test_a_coupler_has_no_program_identity(self, identifier):
        """09xx couplers use the router memory and have no application tables."""
        assert not for_definition(identifier) & {'program_identity', 'tables', 'configuration'}


class TestOtherMasks:
    @pytest.mark.parametrize('identifier', ('', 'MV-0020', 'MV-0001', 'MV-0014', 'MV-0901', 'MV-1010', 'MV-1014',
                                            'MV-091B', 'mv-0010', 'MV-0010-01', ' MV-0010', 'MV-0900 ', 'XX', None),
                             ids=safe_id)
    def test_a_mask_that_is_no_bcu1_has_no_capability(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_every_answer_is_an_immutable_set(self):
        assert isinstance(for_definition('MV-0010'), frozenset)
        assert isinstance(for_definition('MV-0900'), frozenset)
        assert isinstance(for_definition('MV-0020'), frozenset)

    def test_every_bcu1_definition_of_the_inventory_has_a_procedure(self):
        bcu1 = [i for i, definition in inventory.DEFINITIONS.items() if definition.FAMILY == 'system1']

        assert sorted(bcu1) == sorted(APPLICATIONS + COUPLERS)
        assert all(for_definition(identifier) for identifier in bcu1)
