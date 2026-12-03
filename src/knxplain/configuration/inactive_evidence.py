"""Memory parameters that were inactive at the last download (spec ADR-005-inactive-parameters-memory-evidence).

It writes a valid value into every active parameter (ParameterFormatter.ApplyParameter, deobfuscated). An invalid
read value therefore proves an inactive parameter, but only when its bits are explained: equal to the manufacturer
background under the Background behavior, or held by an overlapping field that reads valid (Background or None).
With DefaultValue it also writes inactive overlapping fields in an unproven order, so nothing is concluded. A bit
without explanation (for example a flag the firmware sets) proves nothing.
"""
from collections import defaultdict

from knxplain.configuration.object_activation import program_contexts
from knxplain.downloads.plan import manufacturer_background
from knxplain.products.application import _child

ETS5 = 5
OVERLAP_BEHAVIORS = {'Background', 'None'}


def inactive_behavior(app) -> str | None:
    """What ETS writes for an inactive parameter: Background before ETS 5 or without Options, else
    Options/@DownloadInvisibleParameters (ParameterFormatter.cs:209-556). None: not decidable."""
    try:
        major = int(app.program.get('MinEtsVersion', '0').split('.')[0])
    except ValueError:
        return None
    options = _child(_child(app.program, 'Static'), 'Options')
    if major < ETS5 or options is None:
        return 'Background'
    behavior = options.get('DownloadInvisibleParameters')
    return behavior if behavior in {'None', 'Background', 'DefaultValue'} else None


def inactive_references(app, rows, snapshot) -> frozenset[str]:
    """Reference ids of every parameter that the read values prove inactive."""
    return frozenset().union(*_inactive_groups(app, rows, snapshot))


def confirmed_inactive(app, rows, snapshot, known) -> tuple[frozenset[str], frozenset[str]]:
    """(kept, contradicted): a parameter that the known values place for certain is active, so its proof falls away."""
    from knxplain.configuration.object_activation import parameter_activation
    groups = _inactive_groups(app, rows, snapshot)
    if not groups:
        return frozenset(), frozenset()
    placed = parameter_activation(app, known)
    kept = [group for group in groups if not any(placed.get(ref) is True for ref in group)]
    contradicted = [group for group in groups if group not in kept]
    return frozenset().union(*kept), frozenset().union(*contradicted)


def _inactive_groups(app, rows, snapshot) -> list[frozenset[str]]:
    """The reference ids of each parameter that the read values prove inactive."""
    behavior = inactive_behavior(app)
    if behavior not in OVERLAP_BEHAVIORS:
        return []
    status = {row['id']: row['status'] for row in rows}
    read = {s.get('id'): bytes.fromhex(s.get('data_hex', '')) for s in snapshot.get('segments', [])}
    ground = _background(app) if behavior == 'Background' else {}
    fields = [f for scope in program_contexts(app) for f in scope['fields']
              if f.get('target', ('',))[0] == 'segment' and 'layout_error' not in f]
    covered = _valid_bits(fields, status)
    return [frozenset(field['id'] for field in refs) for refs in _parameters(fields).values()
            if _proven(refs, status, read, ground, covered)]


def _background(app) -> dict[str, bytes]:
    try:
        return {s['id']: bytes.fromhex(s['data_hex']) for s in manufacturer_background(app)['segments']}
    except ValueError:
        return {}


def _parameters(fields) -> dict:
    """The references of each parameter per scope. Module instances share the declaration of their ModuleDef, so the
    instance marker separates them (each instance has its own BaseOffset and its own bytes)."""
    groups = defaultdict(list)
    for field in fields:
        groups[(field.get('module_marker'), id(field['parameter']))].append(field)
    return groups


def _span(field) -> range:
    start = field['offset'] * 8 + field['bit_offset']
    return range(start, start + field['bits'])


def _valid_bits(fields, status) -> dict[str, set[int]]:
    """Per segment the bit positions of fields read with a valid value."""
    covered = defaultdict(set)
    for field in fields:
        if status.get(field['id']) == 'decoded' and field['memory_backed']:
            covered[field['target'][1]].update(_span(field))
    return covered


def _bit(data: bytes, index: int) -> int | None:
    return (data[index // 8] >> (7 - index % 8)) & 1 if index // 8 < len(data) else None


def _proven(refs, status, read, ground, covered) -> bool:
    field = refs[0]
    if any(status.get(f['id']) != 'invalid' for f in refs) or field['parameter'].get('LegacyPatchAlways') == 'true':
        return False
    segment = field['target'][1]
    data, background = read.get(segment), ground.get(segment)
    if data is None:
        return False
    for index in _span(field):
        value = _bit(data, index)
        if value is None:
            return False
        if index not in covered[segment] and (background is None or _bit(background, index) != value):
            return False
    return True
