import json
from pathlib import Path

import pytest

from knxplain.projects import storage as store_module
from knxplain.projects.storage import SCHEMA_VERSION, ProjectExists, ProjectStore

RAW = {"info": {"name": "Haus"}, "devices": {}}


def test_create_writes_the_file_with_meta_and_history(tmp_path: Path) -> None:
    path = tmp_path / "haus" / "project.json"
    store = ProjectStore.create(path, RAW, name="Haus", source="home.knxproj")
    written = json.loads(path.read_text())
    assert written["info"] == {"name": "Haus"}
    assert written["schema_version"] == SCHEMA_VERSION and written["metadata"]["sources"] == ["home.knxproj"]
    assert written["metadata"]["history"][0]["action"] == "create"
    assert store.meta["name"] == "Haus" and not list(path.parent.glob("*.tmp"))


def test_create_never_overwrites_without_force(tmp_path: Path) -> None:
    path = tmp_path / "project.json"
    ProjectStore.create(path, RAW, name="one")
    with pytest.raises(ProjectExists):
        ProjectStore.create(path, RAW, name="two")
    assert json.loads(path.read_text())["metadata"]["name"] == "one"
    ProjectStore.create(path, RAW, name="two", force=True)
    assert json.loads(path.read_text())["metadata"]["name"] == "two"


def test_open_reads_the_current_format(tmp_path: Path) -> None:
    path = tmp_path / "project.json"
    ProjectStore.create(path, RAW, name="Haus")
    assert ProjectStore.open(path).data["info"]["name"] == "Haus"


def test_open_refuses_a_newer_schema(tmp_path: Path) -> None:
    path = tmp_path / "project.json"
    ProjectStore.create(path, RAW, name="Haus")
    newer = json.loads(path.read_text()) | {"schema_version": SCHEMA_VERSION + 1}
    path.write_text(json.dumps(newer))
    with pytest.raises(ValueError, match="neueren Version"):
        ProjectStore.open(path)
    assert json.loads(path.read_text()) == newer


def test_save_joins_the_messages_in_english_and_refuses_one_text(tmp_path: Path) -> None:
    from knxplain.i18n import t
    store = ProjectStore.create(tmp_path / "project.json", RAW, name="Haus")
    with pytest.raises(TypeError):
        store.save("edit", "abc")
    store.save("edit", [t("Devices"), "1.1.1"])
    assert store.meta["history"][-1]["detail"] == "Devices; 1.1.1"


def test_save_keeps_meta_logs_the_action_and_backs_up_the_old_file(tmp_path: Path) -> None:
    path = tmp_path / "project.json"
    store = ProjectStore.create(path, RAW, name="Haus")
    before = path.read_text()
    store.save("adopt_device", ["19c68e1e973052da9bdeb3f428c1f05f"], data={"info": {"name": "Haus"}, "devices": {"19c68e1e973052da9bdeb3f428c1f05f": {"device_id": "19c68e1e973052da9bdeb3f428c1f05f", "individual_address": "1.1.28", "name": "Schaltuhr", "manufacturer_name": "MDT", "hardware_name": "Schaltuhr", "order_number": "RTC", "communication_object_ids": []}}})
    saved = json.loads(path.read_text())
    assert "19c68e1e973052da9bdeb3f428c1f05f" in saved["devices"] and saved["metadata"]["name"] == "Haus"
    assert [h["action"] for h in saved["metadata"]["history"]] == ["create", "adopt_device"]
    (backup,) = list((tmp_path / "backups").glob("project-*.json"))
    assert backup.read_text() == before


def test_product_directories_are_resolved_relative_to_the_project_folder(tmp_path: Path) -> None:
    store = ProjectStore.create(tmp_path / "haus" / "project.json", RAW, name="Haus")
    assert store.product_directories() == [store.folder / "product-data"]
    store.meta["settings"] = {"product_directories": ["products", "/elsewhere/uploads", ""]}
    assert store.product_directories() == [store.folder / "product-data"]


def test_only_the_newest_backups_are_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "BACKUPS_TO_KEEP", 2)
    store = ProjectStore.create(tmp_path / "project.json", RAW, name="Haus")
    for number in range(5):
        store.save("edit", [str(number)])
    assert len(list((tmp_path / "backups").glob("project-*.json"))) == 2
