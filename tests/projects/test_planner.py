import pytest

from knxplain.projects.changes import LinkObject
from knxplain.projects.model import ProjectModel
from knxplain.projects.linking import plan_link, plan_to_dict

TASTER_LINKED, TASTER_FREE, TASTER_TEMP = "d956304dff2b56398d1da7d0929d43d1/O-1", "d956304dff2b56398d1da7d0929d43d1/O-2", "d956304dff2b56398d1da7d0929d43d1/O-3"
AKTOR_LINKED, AKTOR_FREE, AKTOR_DIM = "2917dbd20f7b5633ba519ca8077600e1/O-1", "2917dbd20f7b5633ba519ca8077600e1/O-2", "2917dbd20f7b5633ba519ca8077600e1/O-3"


def test_new_address_requires_explicit_function_workflow(model: ProjectModel) -> None:
    plan = plan_link(model, TASTER_FREE, AKTOR_FREE, name="Küche-Tischlicht")
    assert not plan.ok and not plan.changes
    assert "Funktion" in " ".join(plan.errors)


def test_reuses_the_senders_address_for_a_new_receiver(model: ProjectModel) -> None:
    plan = plan_link(model, TASTER_LINKED, AKTOR_FREE)
    assert plan.ok and plan.address == "1/1/1"
    assert plan.changes == (LinkObject(AKTOR_FREE, "1/1/1"),)
    assert any("Taster" in w and "reagieren danach mit" in w for w in plan.warnings)


def test_reuses_the_receivers_address_for_a_new_sender(model: ProjectModel) -> None:
    plan = plan_link(model, TASTER_FREE, AKTOR_LINKED)
    assert plan.ok and plan.changes == (LinkObject(TASTER_FREE, "1/1/1"),)


def test_already_connected_is_reported(model: ProjectModel) -> None:
    plan = plan_link(model, TASTER_LINKED, AKTOR_LINKED)
    assert not plan.ok and plan.changes == () and "Bereits verbunden über 1/1/1" in plan.errors[0]


def test_sender_must_be_able_to_send(model: ProjectModel) -> None:
    plan = plan_link(model, AKTOR_FREE, AKTOR_LINKED)
    assert not plan.ok and "kann nicht senden" in plan.errors[0]


def test_receiver_must_be_able_to_receive(model: ProjectModel) -> None:
    plan = plan_link(model, TASTER_FREE, TASTER_TEMP, name="x")
    assert not plan.ok and any("kann nicht empfangen" in e for e in plan.errors)


def test_reuse_rejects_incompatible_datapoint_types(model: ProjectModel) -> None:
    plan = plan_link(model, TASTER_LINKED, AKTOR_DIM)
    assert not plan.ok and "Datentyp" in plan.errors[0]


@pytest.mark.parametrize("sender, receiver, error", [
    pytest.param("nope", AKTOR_FREE, "Unbekanntes Objekt gewählt.", id="unknown-object"),
    pytest.param(TASTER_FREE, TASTER_FREE, "dasselbe Objekt", id="same-object-twice"),
])
def test_an_unknown_or_identical_object_is_refused_with_its_reason(model: ProjectModel, sender: str, receiver: str, error: str) -> None:
    plan = plan_link(model, sender, receiver)
    assert not plan.ok and len(plan.errors) == 1 and error in plan.errors[0]


@pytest.mark.parametrize("group", ["2/0", "99/9"])
def test_group_override_cannot_bypass_function_block_allocation(model: ProjectModel, group: str) -> None:
    plan = plan_link(model, TASTER_FREE, AKTOR_FREE, name="x", group=group)
    assert not plan.ok and not plan.changes


def test_plan_to_dict_is_json_ready(model: ProjectModel) -> None:
    data = plan_to_dict(plan_link(model, TASTER_LINKED, AKTOR_FREE))
    assert data["ok"] is True and data["changes"][0]["kind"] == "link_object"
