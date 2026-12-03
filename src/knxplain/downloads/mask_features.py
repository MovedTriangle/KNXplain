"""Load-plan gates taken from the mask file instead of mask numbers.

The mask file declares how a device manages its loads: `*LoadControl` resources mean load state machines,
the `ManagementStyle` resource selects the procedure access (`local1` simple, `local2` LSM), and the location of
the table resources (or the memory formatter of the management model) tells where the tables live.
"""
from knxplain.configuration.communication_capture import memory_format
from knxplain.downloads.load_rules import resources
from knxplain.i18n import t
from knxplain.products.application import _child, _children, _local_name

# ETS ResourceMgmtStyle: Constant 1 is the simple style, Constant 2 the LSM style (InternalCreateImage 06000b8f)
_CONSTANT_STYLES = {'1': 'simple', '2': 'lsm'}
ACCESS = {'simple': 'local1', 'lsm': 'local2'}
_PROPERTY_SPACES = {'RelativeMemory': 'relative', 'Property': 'property', 'SystemProperty': 'property'}


M112_STATUS_BASE = 0xB6E9  # Management Procedures §3.31.2: M112 load state of LSM type n at B6E9h+n
M112_CONTROL = 0x104  # ... and the eleven control bytes of every M112 LSM at 0104h


def m112_status_type(resource) -> int | None:
    """LSM type 1..4 of a memory-mapped `LoadControl_M112` status resource, from its address; else None."""
    location, typ = _child(resource, 'Location'), _child(resource, 'ResourceType')
    if (location is None or typ is None or typ.get('Flavour') != 'LoadControl_M112'
            or location.get('AddressSpace') != 'StandardMemory'):
        return None
    kind = int(location.get('StartAddress')) - M112_STATUS_BASE
    return kind if kind in {1, 2, 3, 4} else None


def _remote(app, name=None):
    return [r for r in resources(app) or [] if 'remote' in r.get('Access', '').split()
            and (name is None or r.get('Name') == name)]


def load_controls(app) -> list[str]:
    """Names of the remote load state machine controls; empty for masks without LSMs (System 1)."""
    return sorted({r.get('Name') for r in _remote(app) if r.get('Name', '').endswith('LoadControl')})


def table_storage(app) -> str | None:
    """'memory' for absolute memory tables, 'relative' for System B relative memory, 'property' for
    property tables; None without communication tables."""
    if memory_format(app):
        return 'memory'
    tables = _remote(app, 'GroupAddressTable')
    location = _child(tables[0], 'Location') if len(tables) == 1 else None
    return None if location is None else _PROPERTY_SPACES.get(location.get('AddressSpace'))


_IMAGE_WRITES = {'LdCtrlWriteMem', 'LdCtrlLoadImageMem'}


def procedure_image_ranges(app, snapshot) -> list[tuple[int, int]]:
    """(address, size) runs of standard memory that the chosen mask Load procedure writes from the image or
    loads into it (no InlineData) and that no product code segment covers. The mask file is the source of
    these addresses; empty for product procedures or without a unique mask procedure."""
    if app.program.get('LoadProcedureStyle', 'DefaultProcedure') not in {'DefaultProcedure', 'MergedProcedure'}:
        return []
    procedure = profile_procedure(app, {'source_snapshot': snapshot}, 'full', [])
    if procedure is None:
        return []
    wanted = set()
    for node in procedure.iter():
        if (_local_name(node.tag) in _IMAGE_WRITES and 'InlineData' not in node.attrib
                and node.get('AddressSpace', 'Standard') == 'Standard'):
            start = int(node.get('Address'))
            wanted.update(range(start, start + int(node.get('Size'))))
    for segment in _children(_child(_child(app.program, 'Static'), 'Code'), 'AbsoluteSegment'):
        start = int(segment.get('Address'))
        wanted.difference_update(range(start, start + int(segment.get('Size'))))
    return _runs(sorted(wanted))


def profile_procedure(app, image: dict, mode: str, blockers: list):
    """The unique remote mask procedure of the mode for the device's management style (ETS GetLoadProcedure).

    A procedure limited to `local1` (simple) or `local2` (LSM) access serves only devices in that style; a BCU2 in
    simple style therefore never gets the LSM procedure."""
    configs = [e for e in _children(app.mask_definition, 'HawkConfigurationData') if e.get('LegacyVersion') is None]
    subtype = 'all' if mode == 'full' else mode
    remote = [p for c in configs for p in _children(_child(c, 'Procedures'), 'Procedure')
              if p.get('ProcedureType') == 'Load' and p.get('ProcedureSubType') == subtype
              and 'remote' in p.get('Access', '').split()]
    try:
        device_style = management_style(app, image.get('source_snapshot'))
    except StyleUnresolved:
        blockers.append({'code': 'management_style_unresolved'})
        return None
    candidates = [p for p in remote if _serves(p.get('Access', '').split(), ACCESS.get(device_style))]
    if len(configs) == 1 and not any(p.get('ProcedureType') == 'Load'
                                     for p in _children(_child(configs[0], 'Procedures'), 'Procedure')):
        # System 7 and System 300 masks: ETS loads with the product procedure only
        blockers.append({'code': 'mask_without_load_procedure'})
    elif remote and not candidates:
        blockers.append({'code': 'load_procedure_unavailable_for_management_style', 'management_style': device_style})
    elif len(configs) != 1 or len(candidates) != 1:
        blockers.append({'code': 'profile_load_procedure_missing_or_ambiguous'})
    else:
        return candidates[0]
    return None


def _serves(access: list[str], wanted: str | None) -> bool:
    styles = [token for token in access if token.startswith('local')]
    return wanted is None or not styles or wanted in styles


def _runs(addresses: list[int]) -> list[tuple[int, int]]:
    runs = []
    for address in addresses:
        if runs and runs[-1][0] + runs[-1][1] == address:
            runs[-1] = (runs[-1][0], runs[-1][1] + 1)
        else:
            runs.append((address, 1))
    return runs


def property_table_location(app, name) -> tuple[int, int] | None:
    """(object type, PID) of a table resource in the `Property` address space (System 300); None otherwise."""
    tables = _remote(app, name)
    location = _child(tables[0], 'Location') if len(tables) == 1 else None
    if location is None or location.get('AddressSpace') != 'Property':
        return None
    return int(location.get('InterfaceObjectRef')), int(location.get('PropertyID'))


class StyleUnresolved(ValueError):
    """The device style lives in device memory and the snapshot does not record it."""


def management_style(app, snapshot) -> str | None:
    """'simple' or 'lsm'; None when the mask declares no remote ManagementStyle resource.

    A constant resource gives the style of the mask. A memory resource (BCU2) is selected by the device, so the
    capture records it (configuration/reader.py)."""
    styles = _remote(app, 'ManagementStyle')
    if len(styles) != 1:
        return None
    location = _child(styles[0], 'Location')
    if location is not None and location.get('AddressSpace') == 'Constant':
        return _CONSTANT_STYLES.get(location.get('StartAddress'))
    recorded = (snapshot or {}).get('management_style')
    if recorded not in ACCESS:
        raise StyleUnresolved(t("The reading does not name the management style of the device."))
    return recorded
