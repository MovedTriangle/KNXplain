"""One registry of execution models by ManagementModel of the mask file.

Each model names its local simulation, its offline job execution and its real execution. A model without an
entry has no execution and is never run with another model's executor. Real execution additionally needs
hardware evidence (`execution_policy`).
"""
from importlib import import_module

from knxplain.i18n import t

# model -> (simulation, offline job, real) as 'module:Class'; imported on use to keep the package graph acyclic
_MODELS = {
    'BimM112': ('knxplain.simulation.system7:System7Execution', 'knxplain.programming.offline:OfflineSystem7Execution',
                'knxplain.programming.adapter.system7:RealSystem7Execution'),
    'SystemB': ('knxplain.simulation.system_b:SystemBExecution', 'knxplain.programming.offline:OfflineSystemBExecution',
                'knxplain.programming.adapter.system_b:RealSystemBExecution'),
    # No real System 2 execution exists; real jobs are refused before by the hardware evidence policy as well
    'Bcu2': ('knxplain.simulation.system2:System2Execution', 'knxplain.programming.offline:OfflineSystem2Execution',
             None),
    'Bcu1': ('knxplain.simulation.system1:System1Execution', 'knxplain.programming.offline:OfflineSystem1Execution',
             None),
    'PropertyBased': ('knxplain.simulation.system300:System300Execution',
                      'knxplain.programming.offline:OfflineSystem300Execution', None),
    # Couplers (downloads.execution_profile.ROUTER): group filter table offline only, real stays refused (E6)
    'Router': ('knxplain.simulation.coupler:CouplerExecution', 'knxplain.programming.offline:OfflineCouplerExecution',
               None),
}


# model -> real hardware adapter of its real execution; each real execution validates only its own adapter
_ADAPTERS = {
    'BimM112': 'knxplain.programming.adapter.system7:RealSystem7Adapter',
    'SystemB': 'knxplain.programming.adapter.system_b:RealSystemBAdapter',
}


def _load(path):
    module, name = path.split(':')
    return getattr(import_module(module), name)


def execution_for(model, *, real):
    """Execution class of the management model: real or offline job execution."""
    entry = _MODELS.get(model)
    if entry is None:
        raise ValueError(t("Management model {model} has no execution model of its own yet.", model=model))
    if real and entry[2] is None:
        raise ValueError(t("Management model {model} has no real execution.", model=model))
    return _load(entry[2] if real else entry[1])


def real_adapter_for(context):
    """Hardware adapter class of a real execution context, chosen by its exact execution type."""
    for model, path in _ADAPTERS.items():
        if type(context) is _load(_MODELS[model][2]):
            return _load(path)
    raise ValueError(t("There is no real device adapter for this execution."))


def native_executions():
    """Every registered execution class the download engine accepts as archive context."""
    return frozenset(_load(path) for entry in _MODELS.values() for path in entry if path is not None)


def management_models():
    """Management models with an offline execution, in registry order."""
    return tuple(_MODELS)


def offline_executions():
    return frozenset(_load(entry[1]) for entry in _MODELS.values())


def real_executions():
    return frozenset(_load(entry[2]) for entry in _MODELS.values() if entry[2] is not None)


def simulation_profiles():
    """Masks with an offline download in the mask files whose management model has a registered execution."""
    from knxplain.devices.masks import registry
    from knxplain.devices.masks.catalog import MaskCatalog
    from knxplain.devices.masks.errors import UnsupportedMask
    catalog, masks = MaskCatalog(), set()
    for definition in registry.definitions().values():
        try:
            profile = catalog.resolve(definition.MASK, management_descriptor=definition.MANAGEMENT_DESCRIPTOR)
        except UnsupportedMask:
            continue
        if profile.management_model in _MODELS and profile.supports('offline_download'):
            masks.add(f'0x{definition.MASK:04X}')
    return sorted(masks)
