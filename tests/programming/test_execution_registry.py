"""The registry of execution models: which management model runs which class, and which have none."""
import pytest

from configuration.conftest import refused
from knxplain.devices.masks import registry
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.programming import execution_registry as reg
from knxplain.programming.adapter.system7 import RealSystem7Adapter, RealSystem7Execution
from knxplain.programming.adapter.system_b import RealSystemBAdapter, RealSystemBExecution
from knxplain.programming.offline import (OfflineCouplerExecution, OfflineSystem1Execution, OfflineSystem2Execution,
                                          OfflineSystem7Execution, OfflineSystem300Execution,
                                          OfflineSystemBExecution)
from knxplain.simulation.coupler import CouplerExecution
from knxplain.simulation.system1 import System1Execution
from knxplain.simulation.system2 import System2Execution
from knxplain.simulation.system300 import System300Execution
from knxplain.simulation.system7 import System7Execution
from knxplain.simulation.system_b import SystemBExecution

OFFLINE = {'BimM112': OfflineSystem7Execution, 'SystemB': OfflineSystemBExecution, 'Bcu2': OfflineSystem2Execution,
           'Bcu1': OfflineSystem1Execution, 'PropertyBased': OfflineSystem300Execution,
           'Router': OfflineCouplerExecution}
REAL = {'BimM112': RealSystem7Execution, 'SystemB': RealSystemBExecution}


@pytest.fixture(autouse=True)
def fresh_masks():
    registry._cache.clear()


class TestExecutionFor:
    @pytest.mark.parametrize('model', sorted(OFFLINE))
    def test_offline_class_of_each_model(self, model):
        assert reg.execution_for(model, real=False) is OFFLINE[model]

    @pytest.mark.parametrize('model', sorted(REAL))
    def test_real_class_of_the_models_with_hardware_execution(self, model):
        assert reg.execution_for(model, real=True) is REAL[model]

    @pytest.mark.parametrize('model', ['Bcu1', 'Bcu2', 'PropertyBased', 'Router'])
    def test_a_model_without_hardware_execution_is_never_run_for_real(self, model):
        with refused() as caught:
            reg.execution_for(model, real=True)
        assert model in str(caught.value)

    @pytest.mark.parametrize('real', [False, True])
    def test_an_unknown_model_is_refused_with_its_name(self, real):
        with refused() as caught:
            reg.execution_for('Unheard', real=real)
        assert 'Unheard' in str(caught.value)


class TestRealAdapter:
    @pytest.mark.parametrize('execution, adapter', [(RealSystem7Execution, RealSystem7Adapter),
                                                    (RealSystemBExecution, RealSystemBAdapter)],
                             ids=['system7', 'systemb'])
    def test_the_adapter_follows_the_exact_execution_type(self, execution, adapter):
        context = object.__new__(execution)
        assert reg.real_adapter_for(context) is adapter

    @pytest.mark.parametrize('execution', [OfflineSystem7Execution, System7Execution, object],
                             ids=['offline', 'simulation', 'other'])
    def test_any_other_context_has_no_adapter(self, execution):
        context = object.__new__(execution)
        with refused():
            reg.real_adapter_for(context)


class TestRegistrySets:
    def test_native_executions_are_every_registered_class(self):
        simulations = {System7Execution, SystemBExecution, System2Execution, System1Execution, System300Execution,
                       CouplerExecution}
        assert reg.native_executions() == simulations | set(OFFLINE.values()) | set(REAL.values())

    def test_offline_and_real_executions(self):
        assert reg.offline_executions() == frozenset(OFFLINE.values())
        assert reg.real_executions() == frozenset(REAL.values())

    def test_management_models_keep_the_registry_order(self):
        assert reg.management_models() == ('BimM112', 'SystemB', 'Bcu2', 'Bcu1', 'PropertyBased', 'Router')


class TestSimulationProfiles:
    def test_masks_with_offline_download_in_ascending_order(self):
        profiles = reg.simulation_profiles()
        assert profiles == sorted(profiles) and {'0x0705', '0x07B0'} <= set(profiles)

    def test_only_resolvable_masks_with_a_registered_model_and_offline_download_count(self, monkeypatch):
        rows = {name: type(name, (), {'MASK': mask, 'MANAGEMENT_DESCRIPTOR': name})
                for name, mask in [('unsupported', 0x0001), ('unknown', 0x0002), ('nodownload', 0x0003),
                                   ('later', 0x0B00), ('earlier', 0x0004)]}

        class Catalog:
            def resolve(self, mask, *, management_descriptor):
                assert rows[management_descriptor].MASK == mask
                if management_descriptor == 'unsupported':
                    raise UnsupportedMask('no')
                model = 'Unheard' if management_descriptor == 'unknown' else 'SystemB'
                wanted = management_descriptor != 'nodownload'
                return type('Profile', (), {'management_model': model,
                                            'supports': lambda self, what: what == 'offline_download' and wanted})()

        monkeypatch.setattr(registry, 'definitions', lambda: rows)
        monkeypatch.setattr('knxplain.devices.masks.catalog.MaskCatalog', Catalog)
        assert reg.simulation_profiles() == ['0x0004', '0x0B00']
