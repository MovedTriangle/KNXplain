"""Custom address selection and editing remain local, reviewed and collision safe."""
import copy

import pytest
from fastapi.testclient import TestClient

from knxplain.projects.addressing import allocate_block, validate_addressing
from knxplain.projects.changes import LinkObject
from knxplain.projects.draft import DraftStore
from knxplain.projects.functions import plan_function, remove_function
from knxplain.projects.linking import LinkPlan, plan_link
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

ACTOR = "2917dbd20f7b5633ba519ca8077600e1"
BUTTON = "d956304dff2b56398d1da7d0929d43d1"
RECEIVER, SENDER, OTHER_RECEIVER = f"{ACTOR}/O-2", f"{BUTTON}/O-2", f"{ACTOR}/O-4"
FUNCTION = {"template_id": "switch", "name": "Deckenlicht", "room_id": "R-1",
            "bindings": {"switch": [SENDER, RECEIVER]}}
LINK = {"sender": SENDER, "receiver": RECEIVER, "name": "Manuelle Verbindung", "custom_address": "4/0/250"}


@pytest.fixture
def project_client(model, tmp_path):
    store = ProjectStore.create(tmp_path / "project.json", model.project_data(), "Adressauswahl")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        yield client, store


def preview(client, endpoint, payload):
    response = client.post(endpoint, json=payload)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["ok"], response.text
    return plan


def confirmation_ids(plan):
    return [warning["id"] for warning in plan.get("reservation_warnings", [])]


def create_pending(client, request=FUNCTION):
    plan = preview(client, "/api/functions/preview", request)
    response = client.post("/api/draft/functions", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert response.status_code == 201, response.text
    return response.json(), plan


def saved_function_store(model, tmp_path, *, generic=False, second_floor=False):
    raw = model.project_data()
    if second_floor:  # a second address area: floor OG with the room Büro
        raw["locations"]["Haus"]["spaces"]["OG"] = {"type": "Floor", "identifier": "F-2", "devices": [],
            "spaces": {"Büro": {"type": "Room", "identifier": "R-3", "devices": [], "spaces": {}}}}
    if generic:
        for oid in (SENDER, RECEIVER):
            raw["communication_objects"][oid]["dpts"] = [{"main": 1, "sub": None}]
    model = ProjectModel(raw)
    plan = plan_function(model, **FUNCTION)
    assert plan.ok, plan.errors
    effective = model.with_changes(list(plan.changes))
    return ProjectStore.create(tmp_path / "project.json", effective.project_data(), "Adressauswahl"), plan.function["id"]


@pytest.mark.parametrize("address", ["31/7/255", "1/0/250", "0/0/1", "1/7/10"])
def test_custom_address_preview_accepts_free_canonical_addresses_without_mutation(model, address):
    before = model.project_data()
    plan = plan_link(model, SENDER, RECEIVER, name="Manuell", custom_address=address)
    assert plan.ok and plan.address == address, plan.errors
    assert model.project_data() == before


@pytest.mark.parametrize("address", ["0/0/0", "32/0/1", "1/8/1", "1/0/256", "-1/0/1", "01/0/1", "1/00/1", "1/0/001", "1/0", "1.0.1", " 1/0/10 "])
def test_custom_address_rejects_invalid_or_noncanonical_forms(model, address):
    plan = plan_link(model, SENDER, RECEIVER, name="Manuell", custom_address=address)
    assert not plan.ok and plan.errors and not plan.changes


@pytest.mark.parametrize("address", ["1/1/1", "1/1/7"])
def test_existing_address_is_occupied_even_without_participants(project_client, address):
    client, store = project_client
    before = store.path.read_bytes()
    response = client.post("/api/links/preview", json={**LINK, "custom_address": address})
    assert response.status_code == 200
    plan = response.json()
    assert not plan["ok"] and plan["errors"] and not plan["changes"]
    assert client.get("/api/draft").json() == [] and store.path.read_bytes() == before


def test_custom_pair_address_creates_additional_link_even_if_pair_is_already_connected(project_client):
    client, _ = project_client
    request = {**LINK, "sender": f"{BUTTON}/O-1", "receiver": f"{ACTOR}/O-1"}
    plan = preview(client, "/api/links/preview", request)
    assert plan["address"] == LINK["custom_address"]
    response = client.post("/api/draft/links", json={**request, "preview_token": plan["preview_token"]})
    assert response.status_code == 201, response.text
    objects = {obj["id"]: obj for obj in client.get("/api/objects").json()}
    assert objects[f"{ACTOR}/O-1"]["group_addresses"] == ["1/1/1", LINK["custom_address"]]
    assert objects[f"{BUTTON}/O-1"]["group_addresses"] == ["1/1/1", LINK["custom_address"]]


def test_unreserved_custom_address_needs_review_but_no_reservation_confirmation(project_client):
    client, _ = project_client
    plan = preview(client, "/api/links/preview", LINK)
    assert plan["reservation_warnings"] == []
    assert client.post("/api/draft/links", json=LINK).status_code == 409
    added = client.post("/api/draft/links", json={**LINK, "preview_token": plan["preview_token"]})
    assert added.status_code == 201, added.text
    saved = {group["address"] for group in client.get("/api/group-addresses").json()}
    effective = {group["address"] for group in client.get("/api/group-addresses?effective=true").json()}
    assert LINK["custom_address"] not in saved and LINK["custom_address"] in effective


def test_reserved_custom_address_requires_exact_owner_confirmation(project_client):
    client, store = project_client
    owner, _ = create_pending(client)
    request = {**LINK, "custom_address": "1/0/15", "receiver": OTHER_RECEIVER}
    plan = preview(client, "/api/links/preview", request)
    assert len(plan["reservation_warnings"]) == 1
    warning = plan["reservation_warnings"][0]
    assert warning["address"] == "1/0/15" and warning["owner_id"] == owner["function"]["id"]
    assert warning["owner_name"] == FUNCTION["name"] and warning["message"]
    before = store.path.read_bytes()
    denied_empty = client.post("/api/draft/links", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": [],
    })
    assert denied_empty.status_code == 422
    assert len(client.get("/api/draft").json()) == 1 and store.path.read_bytes() == before
    denied_wrong = client.post("/api/draft/links", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": ["wrong-owner"],
    })
    assert denied_wrong.status_code == 422
    assert len(client.get("/api/draft").json()) == 1 and store.path.read_bytes() == before
    accepted = client.post("/api/draft/links", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert accepted.status_code == 201, accepted.text
    assert "1/0/15" in {group["address"] for group in client.get("/api/group-addresses?effective=true").json()}


def test_central_reservation_has_an_explicit_distinct_confirmation_owner(project_client):
    client, _ = project_client
    request = {**LINK, "custom_address": "1/0/5"}
    plan = preview(client, "/api/links/preview", request)
    assert len(plan["reservation_warnings"]) == 1
    assert plan["reservation_warnings"][0]["owner_id"] == "central:1/0"
    denied = client.post("/api/draft/links", json={**request, "preview_token": plan["preview_token"]})
    assert denied.status_code == 422
    accepted = client.post("/api/draft/links", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert accepted.status_code == 201, accepted.text


def test_custom_link_preview_becomes_stale_after_another_allocation(project_client):
    client, _ = project_client
    plan = preview(client, "/api/links/preview", LINK)
    create_pending(client)
    denied = client.post("/api/draft/links", json={**LINK, "preview_token": plan["preview_token"]})
    assert denied.status_code == 409
    assert LINK["custom_address"] not in {group["address"] for group in client.get("/api/group-addresses?effective=true").json()}


@pytest.mark.parametrize("token", ["ä" * 64, "invalid", "A" * 64])
def test_malformed_review_tokens_are_rejected_without_mutation(project_client, token):
    client, store = project_client
    before = store.path.read_bytes()
    assert client.post("/api/draft/links", json={**LINK, "preview_token": token}).status_code == 422
    assert client.post("/api/draft/functions", json={**FUNCTION, "preview_token": token}).status_code == 422
    assert store.path.read_bytes() == before and client.get("/api/draft").json() == []


@pytest.mark.parametrize("field,value", [("custom_address", True), ("custom_address", 10), ("dpt", True)])
def test_custom_link_api_does_not_coerce_booleans_or_numbers_to_address_or_dpt(project_client, field, value):
    client, _ = project_client
    assert client.post("/api/links/preview", json={**LINK, field: value}).status_code == 422


def test_custom_dpt_rejects_same_main_but_conflicting_known_subtype(project_client):
    client, _ = project_client
    response = client.post("/api/links/preview", json={**LINK, "dpt": "1.008"})
    assert response.status_code == 200
    plan = response.json()
    assert not plan["ok"] and plan["errors"] and not plan["changes"]


def test_function_creation_accepts_custom_role_address_without_shrinking_reservation(project_client):
    client, _ = project_client
    request = {**FUNCTION, "addresses": {"switch": "4/0/250"}}
    added, plan = create_pending(client, request)
    unit = plan["function"]
    assert unit["size"] == 10 and unit["base"] == 10
    assert unit["roles"]["switch"]["address"] == "4/0/250"
    assert unit["roles"]["switch"]["custom_address"]
    assert added["function"]["roles"] == unit["roles"]
    effective = {group["address"] for group in client.get("/api/group-addresses?effective=true").json()}
    assert "4/0/250" in effective and "1/0/10" not in effective


def test_function_role_custom_address_cannot_replace_an_occupied_address(project_client):
    client, _ = project_client
    response = client.post("/api/functions/preview", json={**FUNCTION, "addresses": {"switch": "1/1/7"}})
    plan = response.json()
    assert response.status_code == 200 and not plan["ok"] and plan["errors"] and not plan["changes"]
    assert client.get("/api/draft").json() == []


def test_function_custom_address_inside_another_functions_block_requires_confirmation(project_client):
    client, _ = project_client
    owner, _ = create_pending(client)
    request = {**FUNCTION, "name": "Tischlicht", "bindings": {"switch": [OTHER_RECEIVER]},
               "addresses": {"switch": "1/0/15"}}
    plan = preview(client, "/api/functions/preview", request)
    assert plan["function"]["base"] == 20
    assert any(warning["owner_id"] == owner["function"]["id"] for warning in plan["reservation_warnings"])
    denied = client.post("/api/draft/functions", json={**request, "preview_token": plan["preview_token"]})
    assert denied.status_code == 422
    accepted = client.post("/api/draft/functions", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert accepted.status_code == 201, accepted.text


def test_pending_function_edit_replaces_its_draft_and_preserves_full_reservation(project_client):
    client, store = project_client
    added, _ = create_pending(client)
    function_id = added["function"]["id"]
    request = {"name": "Deckenlicht neu", "addresses": {"switch": "4/0/250"}}
    before = store.path.read_bytes()
    plan = preview(client, f"/api/functions/{function_id}/preview", request)
    assert client.get("/api/draft").json()[0]["function"]["name"] == FUNCTION["name"]
    patched = client.patch(f"/api/functions/{function_id}", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert patched.status_code == 200, patched.text
    drafts = client.get("/api/draft").json()
    assert len(drafts) == 1
    unit = drafts[0]["function"]
    assert unit["id"] == function_id and unit["name"] == request["name"] and unit["size"] == 10
    assert unit["roles"]["switch"]["address"] == "4/0/250"
    assert unit["roles"]["switch"]["objects"] == FUNCTION["bindings"]["switch"]
    assert store.path.read_bytes() == before
    assert client.get("/api/functions").json()[0]["planned"]
    effective = {group["address"] for group in client.get("/api/group-addresses?effective=true").json()}
    assert "4/0/250" in effective and "1/0/10" not in effective


def test_pending_name_edit_keeps_later_role_extension_as_its_own_draft(project_client):
    client, store = project_client
    created, _ = create_pending(client)
    extension = client.post("/api/draft/links", json={"sender": SENDER, "receiver": OTHER_RECEIVER})
    assert extension.status_code == 201, extension.text
    extension_id = extension.json()["id"]
    function_id = created["function"]["id"]
    proposal = {"name": "Umbenannte Funktion"}
    plan = preview(client, f"/api/functions/{function_id}/preview", proposal)
    response = client.patch(f"/api/functions/{function_id}", json={**proposal, "preview_token": plan["preview_token"]})
    assert response.status_code == 200, response.text
    records = client.get("/api/draft").json()
    assert [record["id"] for record in records] == [created["id"], extension_id]
    assert records[0]["function"]["roles"]["switch"]["objects"] == FUNCTION["bindings"]["switch"]
    assert OTHER_RECEIVER in client.get("/api/functions").json()[0]["roles"]["switch"]["objects"]
    assert client.delete(f"/api/draft/{extension_id}").status_code == 204
    assert OTHER_RECEIVER not in client.get("/api/functions").json()[0]["roles"]["switch"]["objects"]


def test_saved_function_edit_preserves_identity_links_and_history_and_survives_reload(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, generic=True)
    original = copy.deepcopy(store.data)
    request = {"name": "Lichtkreis neu", "addresses": {"switch": "4/0/250"}, "dpts": {"switch": "1.003"}}
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        before = store.path.read_bytes()
        plan = preview(client, f"/api/functions/{function_id}/preview", request)
        assert store.path.read_bytes() == before
        response = client.patch(f"/api/functions/{function_id}", json={
            **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
        })
        assert response.status_code == 200, response.text
        units = client.get("/api/functions").json()
        assert len(units) == 1 and not units[0]["planned"]
    loaded = ProjectStore.open(store.path)
    unit = loaded.data["function_units"][function_id]
    assert unit["name"] == request["name"] and unit["size"] == 10 and unit["base"] == 10
    assert unit["roles"]["switch"]["objects"] == FUNCTION["bindings"]["switch"]
    assert unit["roles"]["switch"]["address"] == "4/0/250"
    assert loaded.data["group_addresses"]["4/0/250"]["dpt"] == {"main": 1, "sub": 3}
    assert "1/0/10" not in loaded.data["group_addresses"]
    assert all("1/0/10" not in obj["group_address_links"] for obj in loaded.data["communication_objects"].values())
    assert loaded.data["communication_objects"][SENDER]["group_address_links"] == ["4/0/250"]
    assert len(loaded.meta["history"]) == len(original["knxplain"]["history"]) + 1
    assert allocate_block(loaded.data, 1, 0, 10)[0] == 20
    validate_addressing(loaded.data)


def test_saved_function_edit_rejects_conflicting_dpt_without_changing_project(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    before = store.path.read_bytes()
    with TestClient(create_app(store=store, gateway_ip=None)) as client:
        response = client.post(f"/api/functions/{function_id}/preview", json={"name": "Lichtkreis", "dpts": {"switch": "1.008"}})
        assert response.status_code == 200 and not response.json()["ok"]
        assert store.path.read_bytes() == before and client.get("/api/draft").json() == []


def test_editing_function_into_occupied_address_is_rejected_even_if_empty(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    before = store.path.read_bytes()
    with TestClient(create_app(store=store, gateway_ip=None)) as client:
        response = client.post(f"/api/functions/{function_id}/preview", json={"name": "Lichtkreis", "addresses": {"switch": "1/1/7"}})
        assert response.status_code == 200 and not response.json()["ok"]
        assert store.path.read_bytes() == before


def test_edit_review_cannot_apply_changed_name_or_address(project_client):
    client, _ = project_client
    added, _ = create_pending(client)
    function_id = added["function"]["id"]
    request = {"name": "Geprüfter Name", "addresses": {"switch": "4/0/250"}}
    plan = preview(client, f"/api/functions/{function_id}/preview", request)
    denied = client.patch(f"/api/functions/{function_id}", json={
        **request, "name": "Ungeprüfter Name", "preview_token": plan["preview_token"],
    })
    assert denied.status_code == 409
    assert client.get("/api/functions").json()[0]["name"] == FUNCTION["name"]


def test_edit_inside_existing_own_reserved_block_requires_confirmation(project_client):
    client, _ = project_client
    added, _ = create_pending(client)
    function_id = added["function"]["id"]
    request = {"name": FUNCTION["name"], "addresses": {"switch": "1/0/15"}}
    plan = preview(client, f"/api/functions/{function_id}/preview", request)
    assert any(warning["owner_id"] == function_id for warning in plan["reservation_warnings"])
    denied = client.patch(f"/api/functions/{function_id}", json={**request, "preview_token": plan["preview_token"]})
    assert denied.status_code == 422
    assert client.get("/api/functions").json()[0]["roles"]["switch"]["address"] == "1/0/10"
    accepted = client.patch(f"/api/functions/{function_id}", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert accepted.status_code == 200, accepted.text
    unit = client.get("/api/functions").json()[0]
    assert unit["size"] == 10 and unit["base"] == 10
    assert unit["roles"]["switch"]["address"] == "1/0/15"


def test_edit_cannot_take_another_roles_occupied_address_in_the_same_function(project_client):
    client, _ = project_client
    request = {**FUNCTION, "bindings": {**FUNCTION["bindings"], "switch_status": [f"{BUTTON}/O-1"]}}
    added, _ = create_pending(client, request)
    function_id = added["function"]["id"]
    response = client.post(f"/api/functions/{function_id}/preview", json={
        "name": FUNCTION["name"], "addresses": {"switch": "1/0/11"},
    })
    assert response.status_code == 200 and not response.json()["ok"]
    assert client.get("/api/functions").json()[0]["roles"]["switch"]["address"] == "1/0/10"


def test_edit_of_pending_function_cannot_silently_discard_later_role_extensions(project_client):
    client, _ = project_client
    added, _ = create_pending(client)
    function_id = added["function"]["id"]
    extension = client.post("/api/draft/links", json={"sender": SENDER, "receiver": OTHER_RECEIVER})
    assert extension.status_code == 201, extension.text
    before = client.get("/api/draft").json()
    request = {"name": FUNCTION["name"], "addresses": {"switch": "4/0/250"}}
    plan = preview(client, f"/api/functions/{function_id}/preview", request)
    denied = client.patch(f"/api/functions/{function_id}", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
    })
    assert denied.status_code == 409
    assert client.get("/api/draft").json() == before
    objects = {obj["id"]: obj for obj in client.get("/api/objects").json()}
    assert "1/0/10" in objects[OTHER_RECEIVER]["group_addresses"]


def test_name_only_edit_preserves_all_previously_added_role_participants(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    model = ProjectModel(store.data)
    extension = plan_link(model, SENDER, OTHER_RECEIVER)
    assert extension.ok
    updated = model.with_changes(list(extension.changes)).project_data()
    store.save("extend", ["third participant"], data=updated)
    with TestClient(create_app(store=store, gateway_ip=None)) as client:
        request = {"name": "Neuer Funktionsname"}
        plan = preview(client, f"/api/functions/{function_id}/preview", request)
        assert plan["reservation_warnings"] == []
        response = client.patch(f"/api/functions/{function_id}", json={**request, "preview_token": plan["preview_token"]})
        assert response.status_code == 200, response.text
    loaded = ProjectStore.open(store.path)
    binding = loaded.data["function_units"][function_id]["roles"]["switch"]
    assert binding["objects"] == [SENDER, RECEIVER, OTHER_RECEIVER]
    assert binding["address"] == "1/0/10"
    assert "1/0/10" in loaded.data["communication_objects"][OTHER_RECEIVER]["group_address_links"]
    assert loaded.data["group_addresses"]["1/0/10"]["name"].endswith("Neuer Funktionsname · Schalten")


def test_confirmed_foreign_reservation_marker_roundtrips_and_owner_deletion_preserves_borrower(model, tmp_path):
    store, owner_id = saved_function_store(model, tmp_path)
    model = ProjectModel(store.data)
    request = {**FUNCTION, "name": "Tischlicht", "bindings": {"switch": [OTHER_RECEIVER]},
               "addresses": {"switch": "1/0/15"}}
    borrowed = plan_function(model, **request)
    assert borrowed.ok, borrowed.errors
    assert any(warning["owner_id"] == owner_id for warning in borrowed.reservation_warnings)
    # The HTTP confirmation gate is covered above; persist the reviewed pure plan here.
    new = model.with_changes(list(borrowed.changes)).project_data()
    store.save("add_function", ["confirmed reservation exception"], data=new)
    loaded = ProjectStore.open(store.path)
    assert loaded.data["group_addresses"]["1/0/15"]["reservation_override"] == owner_id
    assert len(loaded.data["function_units"]) == 2
    without_owner, _ = remove_function(loaded.data, owner_id)
    assert borrowed.function["id"] in without_owner["function_units"]
    assert "1/0/15" in without_owner["group_addresses"] and "1/0/10" not in without_owner["group_addresses"]
    assert without_owner["communication_objects"][OTHER_RECEIVER]["group_address_links"] == ["1/0/15"]
    assert allocate_block(without_owner, 1, 0, 10)[0] == 30
    validate_addressing(without_owner)


@pytest.mark.parametrize("owned_first", [True, False])
@pytest.mark.parametrize("move_address", [False, True])
def test_saved_function_edit_preserves_sender_primary_link_order_after_reload(model, tmp_path, owned_first, move_address):
    store, function_id = saved_function_store(model, tmp_path)
    raw = copy.deepcopy(store.data)
    legacy = "1/1/7"
    order = ["1/0/10", legacy] if owned_first else [legacy, "1/0/10"]
    raw["communication_objects"][SENDER]["group_address_links"] = order
    raw["group_addresses"][legacy]["communication_object_ids"].append(SENDER)
    store.save("test_setup", ["sender has two ordered links"], data=raw)
    new_address = "4/0/250" if move_address else "1/0/10"
    request = {"name": "Licht neu"}
    if move_address:
        request["addresses"] = {"switch": new_address}
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", request)
        response = client.patch(f"/api/functions/{function_id}", json={
            **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
        })
        assert response.status_code == 200, response.text
        effective = {obj["id"]: obj for obj in client.get("/api/objects").json()}
        expected = [new_address, legacy] if owned_first else [legacy, new_address]
        assert effective[SENDER]["group_addresses"] == expected
    loaded = ProjectStore.open(store.path)
    assert loaded.data["communication_objects"][SENDER]["group_address_links"] == expected


LEGACY = "1/1/7"
KEEP_ADDRESS = pytest.param({}, "1/0/10", id="address-kept")
MOVE_ADDRESS = pytest.param({"addresses": {"switch": "4/0/250"}}, "4/0/250", id="address-moved")


def pending_function_draft(model, tmp_path, *, legacy_stored_first):
    raw = model.project_data()
    if legacy_stored_first:
        raw["communication_objects"][SENDER]["group_address_links"].append(LEGACY)
        raw["group_addresses"][LEGACY]["communication_object_ids"].append(SENDER)
    store = ProjectStore.create(tmp_path / "project.json", raw, "Reihenfolge")
    base = ProjectModel(store.data)
    draft = DraftStore(base, tmp_path / "draft.json")
    function = plan_function(base, **FUNCTION)
    assert function.ok
    draft.add(function)
    return store, draft, function.function["id"]


def rename_pending_function(store, draft_path, function_id, request):
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=draft_path)) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", request)
        response = client.patch(f"/api/functions/{function_id}", json={
            **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan),
        })
        assert response.status_code == 200, response.text
        effective = {obj["id"]: obj for obj in client.get("/api/objects").json()}
        return effective[SENDER]["group_addresses"], client.get("/api/draft").json()


@pytest.mark.parametrize("extra, new_address", [KEEP_ADDRESS, MOVE_ADDRESS])
def test_pending_function_edit_keeps_own_link_first_and_does_not_publish_a_later_link(model, tmp_path, extra, new_address):
    store, draft, function_id = pending_function_draft(model, tmp_path, legacy_stored_first=False)
    later = draft.add(LinkPlan(SENDER, OTHER_RECEIVER, address=LEGACY, changes=(LinkObject(SENDER, LEGACY),)))
    assert draft.model.objects[SENDER].group_addresses == ("1/0/10", LEGACY)
    before = store.path.read_bytes()
    effective, records = rename_pending_function(store, tmp_path / "draft.json", function_id, {"name": "Licht neu", **extra})
    assert effective == [new_address, LEGACY]
    assert records[-1]["id"] == later["id"]
    assert store.path.read_bytes() == before
    reloaded_draft = DraftStore(ProjectModel(ProjectStore.open(store.path).data), tmp_path / "draft.json")
    assert reloaded_draft.model.objects[SENDER].group_addresses == (new_address, LEGACY)


@pytest.mark.parametrize("extra, new_address", [KEEP_ADDRESS, MOVE_ADDRESS])
def test_pending_function_edit_keeps_a_stored_legacy_link_first(model, tmp_path, extra, new_address):
    store, draft, function_id = pending_function_draft(model, tmp_path, legacy_stored_first=True)
    assert draft.model.objects[SENDER].group_addresses == (LEGACY, "1/0/10")
    before = store.path.read_bytes()
    effective, _ = rename_pending_function(store, tmp_path / "draft.json", function_id, {"name": "Licht neu", **extra})
    assert effective == [LEGACY, new_address]
    assert store.path.read_bytes() == before
    reloaded_draft = DraftStore(ProjectModel(ProjectStore.open(store.path).data), tmp_path / "draft.json")
    assert reloaded_draft.model.objects[SENDER].group_addresses == (LEGACY, new_address)


def test_saved_name_edit_does_not_commit_an_unrelated_pending_sender_link(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    draft_path = tmp_path / "draft.json"
    draft = DraftStore(ProjectModel(store.data), draft_path)
    later_address = "1/1/7"
    later = draft.add(LinkPlan(SENDER, OTHER_RECEIVER, address=later_address, changes=(LinkObject(SENDER, later_address),)))
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=draft_path)) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", {"name": "Neuer Name"})
        response = client.patch(f"/api/functions/{function_id}", json={"name": "Neuer Name", "preview_token": plan["preview_token"]})
        assert response.status_code == 200, response.text
        assert [record["id"] for record in client.get("/api/draft").json()] == [later["id"]]
        effective = {obj["id"]: obj for obj in client.get("/api/objects").json()}
        assert effective[SENDER]["group_addresses"] == ["1/0/10", later_address]
    loaded = ProjectStore.open(store.path)
    assert loaded.data["communication_objects"][SENDER]["group_address_links"] == ["1/0/10"]
    assert SENDER not in loaded.data["group_addresses"][later_address]["communication_object_ids"]


def test_persisted_function_roles_cannot_share_one_group_address_across_units(model):
    first = plan_function(model, **FUNCTION)
    assert first.ok
    effective = model.with_changes(list(first.changes))
    second_request = {**FUNCTION, "name": "Zweiter Lichtkreis", "bindings": {"switch": [OTHER_RECEIVER]}}
    second = plan_function(effective, **second_request)
    assert second.ok
    raw = effective.with_changes(list(second.changes)).project_data()
    second_binding = raw["function_units"][second.function["id"]]["roles"]["switch"]
    old_address = second_binding["address"]
    second_binding.update(address="1/0/10", custom_address=True)
    raw["group_addresses"].pop(old_address)
    raw["group_addresses"]["1/0/10"]["communication_object_ids"].append(OTHER_RECEIVER)
    raw["communication_objects"][OTHER_RECEIVER]["group_address_links"] = ["1/0/10"]
    with pytest.raises(ValueError):
        validate_addressing(raw)


# --- D3: objects and room of a function ---------------------------------------------------------------------------

def edit(client, function_id, request, **commit):
    plan = preview(client, f"/api/functions/{function_id}/preview", request)
    return client.patch(f"/api/functions/{function_id}", json={
        **request, "preview_token": plan["preview_token"], "confirmed_reservations": confirmation_ids(plan), **commit})


def test_saved_function_edit_changes_objects_of_a_role(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        response = edit(client, function_id, {"name": FUNCTION["name"], "bindings": {"switch": [SENDER, OTHER_RECEIVER]}})
        assert response.status_code == 200, response.text
    loaded = ProjectStore.open(store.path)
    binding = loaded.data["function_units"][function_id]["roles"]["switch"]
    assert binding["objects"] == [SENDER, OTHER_RECEIVER] and binding["address"] == "1/0/10"
    assert "1/0/10" not in loaded.data["communication_objects"][RECEIVER]["group_address_links"]
    assert loaded.data["communication_objects"][OTHER_RECEIVER]["group_address_links"] == ["1/0/10"]
    assert function_id in loaded.data["function_units"]


def test_bindings_change_only_the_named_roles_and_an_empty_list_removes_an_optional_role(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    status = f"{BUTTON}/O-1"
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        assert edit(client, function_id, {"name": FUNCTION["name"], "bindings": {"switch_status": [status]}}).status_code == 200
        roles = ProjectStore.open(store.path).data["function_units"][function_id]["roles"]
        assert roles["switch"]["objects"] == FUNCTION["bindings"]["switch"] and roles["switch_status"]["objects"] == [status]
        assert edit(client, function_id, {"name": FUNCTION["name"], "bindings": {"switch_status": []}}).status_code == 200
    roles = ProjectStore.open(store.path).data["function_units"][function_id]["roles"]
    assert set(roles) == {"switch"} and roles["switch"]["address"] == "1/0/10"


def test_an_edit_does_not_warn_about_the_own_old_address_of_the_function(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", MOVE)
    assert not any("1/0/10" in warning for warning in plan["warnings"])


def test_room_change_inside_the_same_area_keeps_addresses_and_renames(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", {"name": FUNCTION["name"], "room_id": "R-2"})
        assert "address_move" not in plan
        response = edit(client, function_id, {"name": FUNCTION["name"], "room_id": "R-2"})
        assert response.status_code == 200, response.text
    loaded = ProjectStore.open(store.path)
    unit = loaded.data["function_units"][function_id]
    assert unit["room_id"] == "R-2" and unit["roles"]["switch"]["address"] == "1/0/10" and unit["base"] == 10
    assert "Bad" in loaded.data["group_addresses"]["1/0/10"]["name"]


def test_pending_function_object_edit_never_loses_a_later_role_extension(project_client):
    client, _ = project_client
    created, _ = create_pending(client)
    extension = client.post("/api/draft/links", json={"sender": SENDER, "receiver": OTHER_RECEIVER})
    assert extension.status_code == 201, extension.text
    response = edit(client, created["function"]["id"], {"name": FUNCTION["name"], "bindings": {"switch": [SENDER]}})
    assert response.status_code == 200, response.text
    assert extension.json()["id"] in [record["id"] for record in client.get("/api/draft").json()]
    objects = {obj["id"]: obj for obj in client.get("/api/objects").json()}
    assert "1/0/10" in objects[OTHER_RECEIVER]["group_addresses"]


MOVE = {"name": FUNCTION["name"], "room_id": "R-3"}


def test_room_change_into_another_area_allocates_a_new_block_and_frees_the_old(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", MOVE)
    move = plan["address_move"]
    assert move["from_area"] == "EG" and move["to_area"] == "OG"
    assert move["roles"] == [{"role": "switch", "label": "Schalten", "old": "1/0/10", "new": "1/1/10"}]
    assert [device["id"] for device in move["devices"]] == sorted({ACTOR, BUTTON}, key=lambda d: model.device_name(d))
    assert plan["function"]["roles"]["switch"]["address"] == "1/1/10" and plan["function"]["room_id"] == "R-3"
    effective = ProjectModel(store.data).with_changes([])  # the preview changed nothing
    assert "1/0/10" in effective.project_data()["group_addresses"]


def test_area_move_rejects_explicit_addresses(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        answer = client.post(f"/api/functions/{function_id}/preview", json={**MOVE, "addresses": {"switch": "4/1/250"}}).json()
    assert not answer["ok"]
    assert answer["errors"] == ["Bei einem Wechsel des Adressbereichs werden die Adressen neu vergeben. "
                                "Eigene Adressen danach in einem zweiten Schritt ändern."]


def test_area_move_falls_back_from_a_custom_address(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        assert edit(client, function_id, {"name": FUNCTION["name"], "addresses": {"switch": "1/0/15"}}).status_code == 200
        plan = preview(client, f"/api/functions/{function_id}/preview", MOVE)
    assert plan["address_move"]["roles"][0]["old"] == "1/0/15"
    binding = plan["function"]["roles"]["switch"]
    assert binding["address"] == "1/1/10" and binding["custom_address"] is False


OUTSIDE = f"{ACTOR}/O-1"  # linked with 1/1/1, not part of the function


def with_outside_link(store, address="1/0/10"):
    """An object outside the function linked with one of its addresses, as a device reading can leave it."""
    raw = copy.deepcopy(store.data)
    raw["communication_objects"][OUTSIDE]["group_address_links"].append(address)
    raw["group_addresses"][address]["communication_object_ids"].append(OUTSIDE)
    store.save("outside_link", ["test"], raw)
    return store.path.read_bytes()


def outside_refusal(client, function_id, request):
    answer = client.post(f"/api/functions/{function_id}/preview", json=request).json()
    assert not answer["ok"]
    return answer["errors"]


def test_address_edit_refuses_when_an_outside_object_uses_the_old_address(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    before = with_outside_link(store)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        errors = outside_refusal(client, function_id, {"name": FUNCTION["name"], "addresses": {"switch": "4/0/250"}})
        assert client.get("/api/draft").json() == []
    assert errors == [f"{model.device_name(ACTOR)} – {model.objects[OUTSIDE].label} ist außerhalb dieser Funktion mit 1/0/10 "
                      "verknüpft. Zuerst diese Verknüpfung lösen oder die Adresse beibehalten."]
    assert store.path.read_bytes() == before


def test_area_move_refuses_when_an_outside_object_uses_an_old_address(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with_outside_link(store)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        assert "außerhalb dieser Funktion mit 1/0/10" in outside_refusal(client, function_id, MOVE)[0]


def test_an_outside_link_does_not_block_an_edit_that_keeps_the_address(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path)
    with_outside_link(store)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        preview(client, f"/api/functions/{function_id}/preview", {"name": "Nur umbenannt"})


def test_removing_an_object_from_a_role_is_not_an_outside_link(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        plan = preview(client, f"/api/functions/{function_id}/preview", {**MOVE, "bindings": {"switch": [SENDER]}})
    assert plan["function"]["roles"]["switch"]["objects"] == [SENDER]


def test_area_move_commit_needs_the_explicit_confirmation(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        before = store.path.read_bytes()
        denied = edit(client, function_id, MOVE)
        assert denied.status_code == 422, denied.text
        assert denied.json()["detail"] == "Bitte den Wechsel aller Gruppenadressen ausdrücklich bestätigen."
        assert store.path.read_bytes() == before
        assert edit(client, function_id, MOVE, confirmed_address_move=True).status_code == 200
    loaded = ProjectStore.open(store.path)
    unit = loaded.data["function_units"][function_id]
    assert unit["room_id"] == "R-3" and unit["roles"]["switch"]["address"] == "1/1/10"
    assert "1/0/10" not in loaded.data["group_addresses"]
    assert loaded.data["communication_objects"][SENDER]["group_address_links"] == ["1/1/10"]
    assert allocate_block(loaded.data, 1, 0, 10)[0] == 10  # the old block is free again
    validate_addressing(loaded.data)


def test_a_token_without_area_move_does_not_fit_a_request_with_area_move(model, tmp_path):
    store, function_id = saved_function_store(model, tmp_path, second_floor=True)
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        token = preview(client, f"/api/functions/{function_id}/preview", {"name": FUNCTION["name"]})["preview_token"]
        before = store.path.read_bytes()
        denied = client.patch(f"/api/functions/{function_id}", json={**MOVE, "preview_token": token, "confirmed_address_move": True})
        assert denied.status_code == 409, denied.text
        assert store.path.read_bytes() == before
