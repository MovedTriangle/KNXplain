"""Synthetic offline programming archives, one per mask family, for scripts/verification/verify_offline_programming.py.

Built from the synthetic products and protocol peers of the family tests; no hardware evidence and no bus access.
Writing the fixtures: `PYTHONPATH=src .venv/bin/python tests/family_evidence.py --output <new folder>`.
"""
import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path

from coupler_fixtures import MASK_FILE, coupler_archive
from family_archives import archive, m112, property_system_b
from family_products import LINKED, legacy, linked_bcu, property_tables, static_bcu

FLAGS = ('update', 'transmit', 'read_on_init', 'write', 'read', 'communication')
CHANGED = {'links': LINKED, 'flags': {'2': dict.fromkeys(FLAGS, False) | {'communication': True, 'write': True,
                                                                           'transmit': True}}}
SYSTEM7_LINKS = {'links': [[4, '1/1/1'], [8, '1/1/1']], 'flags': {}}


def pl_responder(mask):
    """linked_bcu with bit 15 set on the address table entry 1/0/1 (0x0801) of a PL mask."""
    app, peer = linked_bcu(mask)
    peer.patch(281, b'\x88')
    return app, peer


def system300(variant):
    return legacy() if variant == 'legacy' else property_tables()


# name -> (family, model, mask, builder, table configuration)
CASES = {
    'system1-tp-0012': ('System 1 TP', 'Bcu1', 'MV-0012', lambda: linked_bcu('MV-0012'), CHANGED),
    'system1-pl-1012': ('System 1 PL', 'Bcu1', 'MV-1012', lambda: pl_responder('MV-1012'), CHANGED),
    'system2-static-0020': ('System 2 static tables', 'Bcu2', 'MV-0020', lambda: static_bcu('MV-0020'), CHANGED),
    'system2-dynamic-0021': ('System 2 dynamic tables', 'Bcu2', 'MV-0021', lambda: linked_bcu('MV-0021'), CHANGED),
    'system7-0701': ('System 7 memory load controls', 'BimM112', 'MV-0701',
                     lambda: m112('MV-0701', com_objects=range(1, 9)), SYSTEM7_LINKS),
    'systemb-27b0': ('System B sister, mask procedure', 'SystemB', 'MV-27B0',
                     lambda: property_system_b('MV-27B0', ''), None),
    'system300-legacy': ('System 300 legacy memory tables', 'PropertyBased', 'MV-0300-01000000000000000000',
                         lambda: system300('legacy'), CHANGED),
    'system300-property': ('System 300 property tables', 'PropertyBased', 'MV-0300-01000001000000000000',
                           lambda: system300('property'), CHANGED),
    # Synthetic mask 0910 (coupler-0910-mask.xml); the builder makes the whole archive, see coupler_fixtures.py
    'coupler-0910': ('Line coupler filter table', 'Router', 'MV-0910', None, {'filter': ['1/0/1', '1/0/2']}),
}
# Cases whose mask is a synthetic fixture file next to the archives; it never enters the real master data store
MASK_FILES = {'coupler-0910': MASK_FILE.name}


def build(name):
    _, _, _, builder, configuration = CASES[name]
    if name in MASK_FILES:
        return coupler_archive(configuration)
    return archive(*builder(), table_configuration=configuration)


def _row(name, raw):
    row = {'source': f'{name}.zip', 'family': CASES[name][0], 'model': CASES[name][1], 'mask': CASES[name][2],
           'table_change': CASES[name][4] is not None, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
    if name in MASK_FILES:
        row.update(mask_file=MASK_FILES[name], mask_sha256=hashlib.sha256(MASK_FILE.read_bytes()).hexdigest())
    return row


def manifest(archives):
    rows = [_row(name, raw) for name, raw in archives.items()]
    return {'format': 'knxplain-synthetic-family-evidence', 'version': 1, 'synthetic': True,
            'hardware_verified': False, 'bus_accessed': False, 'generator': 'tests/family_evidence.py',
            'files': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    # Own empty master data store like tests/conftest.py: synthetic masks never reach the real store
    os.environ['KNXPLAIN_CATALOG'] = tempfile.mkdtemp(prefix='knxplain-family-catalog-')
    archives = {name: build(name) for name in CASES}
    for name, raw in archives.items():
        (args.output / f'{name}.zip').write_bytes(raw)
    for mask_file in MASK_FILES.values():
        (args.output / mask_file).write_bytes(MASK_FILE.read_bytes())
    (args.output / 'manifest.json').write_text(json.dumps(manifest(archives), indent=2) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
