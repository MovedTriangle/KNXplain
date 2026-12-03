import copy
from pathlib import Path

import pytest
from conftest import RAW

from knxplain.projects.draft import DraftConflict, DraftStore
from knxplain.projects.model import ProjectModel
from knxplain.projects.linking import plan_link
from knxplain.projects.functions import plan_function


def _new_plan(store: DraftStore, name: str = "Neu"):
    return plan_function(store.model, template_id="switch", name=name, room_id="R-1",
                         bindings={"switch": ["d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-2"]})


def test_add_applies_changes_to_effective_model(model: ProjectModel) -> None:
    store = DraftStore(model)
    record = store.add(_new_plan(store))
    assert "Neu" in store.model.group_addresses["1/0/10"].name
    assert "1/0/10" not in model.group_addresses
    assert store.plans()[0]["id"] == record["id"]


def test_second_plan_sees_first_and_picks_next_address(model: ProjectModel) -> None:
    store = DraftStore(model)
    store.add(_new_plan(store))
    reuse = plan_link(store.model, "d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-4")
    assert reuse.ok and reuse.address == "1/0/10"
    assert plan_link(store.model, "d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-2").errors[0].startswith("Bereits verbunden")


def test_persists_and_reloads(model: ProjectModel, tmp_path: Path) -> None:
    path = tmp_path / "draft.json"
    store = DraftStore(model, path)
    store.add(_new_plan(store))
    reloaded = DraftStore(model, path)
    assert "Neu" in reloaded.model.group_addresses["1/0/10"].name
    assert len(reloaded.plans()) == 1


def test_remove_and_clear(model: ProjectModel) -> None:
    store = DraftStore(model)
    record = store.add(_new_plan(store))
    assert store.remove(record["id"]) is True
    assert "1/0/10" not in store.model.group_addresses
    assert store.remove("missing") is False
    store.add(_new_plan(store))
    store.clear()
    assert store.plans() == []


def test_cannot_remove_plan_that_later_plans_depend_on(model: ProjectModel) -> None:
    store = DraftStore(model)
    first = store.add(_new_plan(store))
    store.add(plan_link(store.model, "d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-4"))
    with pytest.raises(DraftConflict):
        store.remove(first["id"])
    assert len(store.plans()) == 2


def test_rebase_keeps_plans_that_still_fit_and_reports_the_ones_that_do_not(model: ProjectModel) -> None:
    store = DraftStore(model)
    fits = store.add(_new_plan(store, "A"))
    follow_up = store.add(plan_link(store.model, "d956304dff2b56398d1da7d0929d43d1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-4"))  # reuses the address of the first plan
    smaller = copy.deepcopy(RAW)
    del smaller["communication_objects"]["2917dbd20f7b5633ba519ca8077600e1/O-4"]
    smaller["devices"]["2917dbd20f7b5633ba519ca8077600e1"]["communication_object_ids"].remove("2917dbd20f7b5633ba519ca8077600e1/O-4")
    dropped = store.rebase(ProjectModel(smaller))
    assert dropped == [follow_up["id"]]
    assert [p["id"] for p in store.plans()] == [fits["id"]]
    assert "A" in store.model.group_addresses["1/0/10"].name


def test_rebase_on_an_unchanged_project_drops_nothing(model: ProjectModel) -> None:
    store = DraftStore(model)
    store.add(_new_plan(store, "A"))
    assert store.rebase(ProjectModel(copy.deepcopy(RAW))) == [] and len(store.plans()) == 1


def test_rejects_plans_that_are_not_ok(model: ProjectModel) -> None:
    store = DraftStore(model)
    with pytest.raises(ValueError):
        store.add(_new_plan(store, ""))
    assert store.plans() == []


def test_broken_draft_file_is_moved_aside(model: ProjectModel, tmp_path: Path) -> None:
    path = tmp_path / "draft.json"
    path.write_text('{"format":"knxplain-link-draft","version":2,"plans": [{"id": "x", "changes": [{"kind": "link_object", "object_id": "gone", "address": "1/1/1"}]}]}')
    store = DraftStore(model, path)
    assert store.plans() == []
    assert (tmp_path / "draft.broken").exists() and not path.exists()
