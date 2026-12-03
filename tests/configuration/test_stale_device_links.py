"""After a new start with new links ("Neu verknüpfen", "Neu beginnen") a link the device holds but the project does not is stale: the
job of the device rewrites its tables with the links of the project. Without such a start the device keeps precedence."""
from pathlib import Path

from cross_cutting.test_configuration import database, project_raw

from knxplain.configuration.service import ConfigurationDraft
from knxplain.projects.model import ProjectModel

DEVICE = "2917dbd20f7b5633ba519ca8077600e1"
READING = {"snapshot": {"tables": {"links": [[1, "1/1/1"], [2, "1/1/9"], [3, "1/2/3"]]}}}


def draft(tmp_path: Path, new_start: bool, reading=READING) -> ConfigurationDraft:
    database(tmp_path)
    base = ProjectModel(project_raw())  # the project links object 1 of the device to 1/1/1
    service = ConfigurationDraft(lambda: base, [tmp_path / "product-data"], rewrite_stale_links=lambda: new_start)
    service.reading = lambda device_id: reading
    return service


def test_a_link_only_the_device_holds_is_stale_after_a_new_start(tmp_path):
    assert draft(tmp_path, True).stale_links(DEVICE) == [[2, "1/1/9"], [3, "1/2/3"]]


def test_without_a_new_start_the_device_keeps_precedence(tmp_path):
    assert draft(tmp_path, False).stale_links(DEVICE) == []


def test_without_a_reading_nothing_is_stale(tmp_path):
    assert draft(tmp_path, True, reading=None).stale_links(DEVICE) == []


def test_stale_links_make_a_link_draft_and_list_the_device(tmp_path):
    service = draft(tmp_path, True)
    assert service.describe(DEVICE)["link_draft"] is True
    assert service.describe(DEVICE)["stale_links"] == [[2, "1/1/9"], [3, "1/2/3"]]
    assert DEVICE in [row["device"] for row in service.plans()]


def test_a_device_whose_reading_matches_the_project_has_nothing_stale(tmp_path):
    service = draft(tmp_path, True, reading={"snapshot": {"tables": {"links": [[1, "1/1/1"]]}}})
    assert service.stale_links(DEVICE) == [] and service.describe(DEVICE)["link_draft"] is False
