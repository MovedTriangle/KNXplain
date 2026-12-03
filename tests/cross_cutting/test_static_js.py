"""Runs the plain Node tests of the static frontend (`node --test tests/js/*.test.mjs`) with Node 24.

The Node 24 binary is the `node` on PATH if it is 24 or newer, else the highest v24 under ~/.nvm. Without it the test
is skipped. Explicit file arguments are needed: `node --test <directory>` fails on Node 22 and later.
"""
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_MAJOR = 24


def probe_version(node: str) -> tuple[int, int, int] | None:
    """Version of a node binary, None if it does not run or answers something else."""
    try:
        answer = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)\s*", answer)
    return (int(found[1]), int(found[2]), int(found[3])) if found else None


def resolve_node(path_node: str | None, candidates: Sequence[str], probe: Callable[[str], tuple[int, int, int] | None]) -> str | None:
    """`node` on PATH if its major version is >= 24, else the highest v24.* candidate, else None."""
    if path_node:
        version = probe(path_node)
        if version and version[0] >= REQUIRED_MAJOR:
            return path_node
    found = [(version, candidate) for candidate in candidates if (version := probe(candidate)) and version[0] == REQUIRED_MAJOR]
    return max(found)[1] if found else None


def find_node() -> str | None:
    nvm = sorted(str(path) for path in (Path.home() / ".nvm/versions/node").glob(f"v{REQUIRED_MAJOR}.*/bin/node"))
    return resolve_node(shutil.which("node"), nvm, probe_version)


def test_node_24_is_taken_from_path_when_it_is_new_enough() -> None:
    versions = {"/usr/bin/node": (24, 1, 0), "/nvm/v24.20.0/bin/node": (24, 20, 0)}
    assert resolve_node("/usr/bin/node", ["/nvm/v24.20.0/bin/node"], versions.get) == "/usr/bin/node"


def test_an_old_node_on_path_gives_way_to_the_highest_nvm_node_24() -> None:
    versions = {"/usr/bin/node": (22, 21, 1), "/nvm/v24.2.0/bin/node": (24, 2, 0), "/nvm/v24.20.0/bin/node": (24, 20, 0)}
    assert resolve_node("/usr/bin/node", ["/nvm/v24.2.0/bin/node", "/nvm/v24.20.0/bin/node"], versions.get) == "/nvm/v24.20.0/bin/node"


def test_without_node_on_path_the_nvm_node_24_is_used() -> None:
    assert resolve_node(None, ["/nvm/v24.20.0/bin/node"], {"/nvm/v24.20.0/bin/node": (24, 20, 0)}.get) == "/nvm/v24.20.0/bin/node"


def test_no_node_24_anywhere_resolves_to_none() -> None:
    versions = {"/usr/bin/node": (22, 21, 1), "/nvm/v22.1.0/bin/node": (22, 1, 0), "/nvm/broken/bin/node": None}
    assert resolve_node("/usr/bin/node", ["/nvm/v22.1.0/bin/node", "/nvm/broken/bin/node"], versions.get) is None
    assert resolve_node(None, [], versions.get) is None


def test_the_static_javascript_tests_pass() -> None:
    node = find_node()
    if node is None:
        pytest.skip(f"Node {REQUIRED_MAJOR} is neither on PATH nor under ~/.nvm/versions/node")
    files = [str(path.relative_to(ROOT)) for path in sorted((ROOT / "tests/js").glob("*.test.mjs"))]
    assert files
    result = subprocess.run([node, "--test", *files], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1000:]
