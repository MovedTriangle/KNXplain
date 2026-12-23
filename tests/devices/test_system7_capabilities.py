"""The read scope that each System 7 mask definition declares."""
import pytest

from knxplain.devices.masks.system7.capabilities import for_definition

DEFAULT_SCOPE = frozenset({'program_identity', 'tables', 'order_info', 'configuration'})


class TestForDefinition:
    def test_the_coupler_reads_a_filter_table_and_no_application_tables(self):
        scope = for_definition('MV-1900')

        assert scope == frozenset({'program_identity', 'filter_table', 'serial_identity', 'coupler_address'})

    def test_only_mask_0705_proves_its_table_allocations(self):
        assert for_definition('MV-0705') == DEFAULT_SCOPE | {'table_allocations'}

    @pytest.mark.parametrize('identifier', ['MV-0700', 'MV-0701', 'MV-2705', 'MV-5705'])
    def test_the_other_application_masks_read_programs_tables_order_and_configuration(self, identifier):
        assert for_definition(identifier) == DEFAULT_SCOPE

    @pytest.mark.parametrize('identifier', ['', 'MV-07B0', 'MV-0010', 'mv-0705', 'MV-1900 ', None, 0x0705])
    def test_an_unknown_definition_reads_nothing(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_the_scope_is_an_immutable_set(self):
        assert isinstance(for_definition('MV-0705'), frozenset)
        assert isinstance(for_definition('MV-1900'), frozenset)
        assert isinstance(for_definition('MV-0701'), frozenset)
        assert for_definition('MV-9999') == frozenset()
