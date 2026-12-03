"""Fixture projects survive open and save byte for byte, and a function plan keeps its change record."""
import json
import shutil
from pathlib import Path

import pytest
from conftest import RAW

from knxplain.projects.changes import AddFunctionUnit, change_to_dict
from knxplain.projects.format import ProjectFormatError, read_project
from knxplain.projects.functions import plan_function
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures"
ADDRESSING = FIXTURES / "function-addressing/project.json"
ACTOR, BUTTON = "2917dbd20f7b5633ba519ca8077600e1", "d956304dff2b56398d1da7d0929d43d1"
CEILING = {"template_id": "switch", "name": "Deckenlicht", "room_id": "R-1",
           "bindings": {"switch": [f"{BUTTON}/O-2", f"{ACTOR}/O-2"]}}
ADD_CEILING = {"kind": "add_function_unit", "function": {
    "id": "54666a763020593fbc714d0ec4bcb754", "name": "Deckenlicht", "template_id": "switch", "template_version": 1,
    "trade": 1, "room_id": "R-1", "area_id": "F-1", "scope": "area", "base": 10, "size": 10,
    "roles": {"switch": {"address": "1/0/10", "objects": [f"{BUTTON}/O-2", f"{ACTOR}/O-2"], "dpt": "1.001",
                         "custom_address": False}}}, "area": {"space_id": "F-1", "middle": 0}}


def _project_files() -> list[Path]:
    skip = {"device-profiles", "device-readings", "product-data", "products"}
    return sorted(p for p in FIXTURES.rglob("*.json") if not skip & set(p.parts)
                  and '"format": "knxplain-project"' in p.read_text(encoding="utf-8")[:200])


def test_the_add_function_unit_change_of_an_existing_plan_is_unchanged():
    plan = plan_function(ProjectModel(RAW), **CEILING)
    added = [change for change in plan.changes if isinstance(change, AddFunctionUnit)]
    assert [change_to_dict(change) for change in added] == [ADD_CEILING]


def test_the_fixtures_contain_a_current_project():
    assert ADDRESSING in _project_files()


def _is_current(path: Path) -> bool:
    return json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 6


CURRENT_FIXTURES = [p for p in _project_files() if _is_current(p)]
OLDER_FIXTURES = [p for p in _project_files() if not _is_current(p)]


@pytest.mark.parametrize("path", OLDER_FIXTURES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_an_older_fixture_project_stays_refused_and_untouched(path: Path, tmp_path: Path):
    original = path.read_bytes()
    target = tmp_path / path.name
    target.write_bytes(original)
    with pytest.raises(ProjectFormatError):
        ProjectStore.open(target)
    assert target.read_bytes() == original


@pytest.mark.parametrize("path", CURRENT_FIXTURES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_every_current_fixture_project_opens_and_saves_byte_identically(path: Path, tmp_path: Path):
    """Format 6 projects survive open and save. `save()` appends a history entry, so only `_write` is the byte-for-byte serialization contract."""
    original = path.read_bytes()
    target = tmp_path / "project" / path.name
    shutil.copytree(path.parent, target.parent)
    first = ProjectStore.open(target)
    assert first.data == read_project(path)
    first._write(first.data)
    saved = target.read_bytes()
    assert json.loads(saved) == json.loads(original)
    second = ProjectStore.open(target)
    second._write(second.data)
    assert target.read_bytes() == saved
    assert "room_templates" not in json.loads(saved)
