"""Plan C10: every file a specification catalog names by path keeps its exact bytes (git attribute text unset).

The catalogs under docs/specs/knx-specifications/data/ carry hashes of these files. A line-ending conversion would change
the bytes and break the hashes on another checkout.
"""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOGS = ROOT / 'docs/specs/knx-specifications/data'


def _paths(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'path' and isinstance(value, str):
                yield value
            else:
                yield from _paths(value)
    elif isinstance(node, list):
        for value in node:
            yield from _paths(value)


def cataloged_paths() -> list[str]:
    return sorted({path for catalog in CATALOGS.glob('*.json') for path in _paths(json.loads(catalog.read_text()))})


def test_the_catalogs_name_files():
    assert len(cataloged_paths()) > 10


def test_every_cataloged_file_keeps_its_exact_bytes():
    paths = cataloged_paths()
    result = subprocess.run(['git', 'check-attr', 'text', '--', *paths], cwd=ROOT, capture_output=True, text=True, check=True)
    states = dict(line.rsplit(': text: ', 1) for line in result.stdout.splitlines())
    converted = sorted(path for path in paths if states.get(path) != 'unset')
    assert not converted, f'Ohne "-text" in .gitattributes: {converted}'
