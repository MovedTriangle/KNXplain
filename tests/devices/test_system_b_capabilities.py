"""The read scope that the System B family admits for a mask definition."""
import pytest

from knxplain.devices.masks.system_b.capabilities import for_definition

FULL = frozenset({'program_identity', 'tables', 'order_info', 'configuration'})


class TestForDefinition:
    @pytest.mark.parametrize('identifier', ['MV-07B0', 'MV-17B0', 'MV-27B0', 'MV-57B0'])
    def test_the_medium_definitions_admit_the_full_scope(self, identifier):
        assert for_definition(identifier) == FULL

    def test_the_coupler_admits_only_the_filter_table_and_the_order_info(self):
        assert for_definition('MV-2920') == frozenset({'filter_table', 'order_info'})

    @pytest.mark.parametrize('identifier', ['', 'MV-0300', 'MV-07B1', 'mv-07b0', 'MV-07B0 ', 'MV-2921', 'MV-0701',
                                            'MV-2920-01', None])
    def test_an_unknown_definition_admits_nothing(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_the_scopes_are_immutable_sets(self):
        assert isinstance(for_definition('MV-07B0'), frozenset)
        assert isinstance(for_definition('MV-2920'), frozenset)
        assert isinstance(for_definition('MV-0000'), frozenset)
