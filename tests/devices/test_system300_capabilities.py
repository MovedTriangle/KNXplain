"""The read scope that the System 300 family admits for a mask definition."""
import pytest

from knxplain.devices.masks.system300.capabilities import for_definition

FULL = frozenset({'program_identity', 'tables', 'order_info', 'configuration'})


class TestForDefinition:
    @pytest.mark.parametrize('identifier', ['MV-0300-01000000000000000000', 'MV-0300-01000001000000000000'])
    def test_the_descriptor_variants_admit_the_full_scope(self, identifier):
        assert for_definition(identifier) == FULL

    def test_the_bare_mask_admits_only_the_management_descriptor(self):
        assert for_definition('MV-0300') == frozenset({'management_descriptor'})

    @pytest.mark.parametrize('identifier', ['', 'MV-0300-', 'MV-0300-01000002000000000000', 'mv-0300', 'MV-07B0',
                                            'MV-0300 ', 'MV-0300-01000000000000000000 ', None])
    def test_an_unknown_definition_admits_nothing(self, identifier):
        assert for_definition(identifier) == frozenset()

    def test_the_scopes_are_immutable_sets(self):
        assert isinstance(for_definition('MV-0300'), frozenset)
        assert isinstance(for_definition('MV-0300-01000000000000000000'), frozenset)
        assert isinstance(for_definition('x'), frozenset)
