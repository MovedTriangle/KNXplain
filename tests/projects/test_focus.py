"""The focus graph of one function unit: neighbours left and right, depth 1 or 2, hidden connections, candidates."""
import copy

import pytest
from fastapi.testclient import TestClient
from projects.test_app import client  # noqa: F401  (fixture `client` of the project app)

from knxplain.projects import focus
from knxplain.projects.changes import LinkObject
from knxplain.projects.focus import focus_graph
from knxplain.projects.functions import plan_function
from knxplain.projects.model import ProjectModel

ACTOR = "2917dbd20f7b5633ba519ca8077600e1"
BUTTON = "d956304dff2b56398d1da7d0929d43d1"
SWITCH_A, SWITCH_B, TEMPERATURE = (f"{BUTTON}/O-{n}" for n in (1, 2, 3))
CH1, CH2, DIMMER, CH4 = (f"{ACTOR}/O-{n}" for n in (1, 2, 3, 4))
EXTRA_SENDER, FREE_SENDER, FREE_RECEIVER = f"{BUTTON}/O-7", f"{BUTTON}/O-8", f"{ACTOR}/O-8"


def add_object(raw: dict, device: str, number: int, like: str, **flags: bool) -> str:
    """A free copy of an existing object with its own number and the given flag changes."""
    object_id = f"{device}/O-{number}"
    obj = copy.deepcopy(raw["communication_objects"][like])
    obj.update(number=number, text=f"Extra {number}", function_text="Extra", group_address_links=[])
    obj["flags"].update(flags)
    raw["communication_objects"][object_id] = obj
    raw["devices"][device]["communication_object_ids"].append(object_id)
    return object_id


def with_function(model: ProjectModel, bindings: dict[str, list[str]], name: str = "Deckenlicht") -> tuple[ProjectModel, str]:
    plan = plan_function(model, template_id="switch", name=name, room_id="R-1", bindings=bindings)
    assert plan.ok, plan.errors
    return model.with_changes(list(plan.changes)), plan.function["id"]


@pytest.fixture
def wide(model: ProjectModel) -> ProjectModel:
    """The fixture plus a third sender on the button and two free objects (one sender, one receiver)."""
    raw = model.project_data()
    add_object(raw, BUTTON, 7, SWITCH_B)
    add_object(raw, BUTTON, 8, SWITCH_B)
    add_object(raw, ACTOR, 8, CH2)
    return ProjectModel(raw)


@pytest.fixture
def unit(wide: ProjectModel) -> tuple[ProjectModel, str]:
    """A function with 3 senders (button objects) and 2 receivers (actuator channels)."""
    return with_function(wide, {"switch": [SWITCH_A, SWITCH_B, EXTRA_SENDER, CH2, CH4]})


def ids(nodes: list[dict]) -> list[str]:
    return [node["id"] for node in nodes]


# --- the graph -----------------------------------------------------------------------------------------------------

def test_a_function_with_three_senders_and_two_receivers_shows_all_of_them(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    graph = focus_graph(model, function_id, 1)
    assert len(graph["senders"]) == 3 and len(graph["receivers"]) == 2
    assert set(ids(graph["senders"])) == {SWITCH_A, SWITCH_B, EXTRA_SENDER}
    assert set(ids(graph["receivers"])) == {CH2, CH4}
    assert graph["depth"] == 1


def test_the_center_names_the_function_and_its_addresses(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    center = focus_graph(model, function_id, 1)["center"]
    assert center["id"] == function_id and center["name"] == "Deckenlicht" and center["kind"] == "function"
    assert "Licht schalten" in center["sub"] and "Küche" in center["sub"]
    assert [a["address"] for a in center["addresses"]] == ["1/0/10"]
    assert center["addresses"][0]["label"] == "Schalten"


def test_the_center_names_the_room_and_the_trade(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    center = focus_graph(model, function_id, 1)["center"]
    assert center["room"] == "Haus › EG › Küche" and center["trade"] == "Beleuchtung"


def test_a_neighbour_names_its_device_its_object_its_address_and_its_role(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    receiver = next(n for n in focus_graph(model, function_id, 1)["receivers"] if n["id"] == CH2)
    assert receiver["name"] == "Aktor" and "Objekt 2" in receiver["sub"]
    assert receiver["address"] == "1/0/10" and receiver["role"] == "Schalten" and receiver["kind"] == "actuator"
    sender = next(n for n in focus_graph(model, function_id, 1)["senders"] if n["id"] == SWITCH_B)
    assert sender["name"] == "Taster" and sender["kind"] == "sensor"


def test_the_neighbours_are_sorted_by_device_and_object_number(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    graph = focus_graph(model, function_id, 1)
    assert ids(graph["senders"]) == [SWITCH_A, SWITCH_B, EXTRA_SENDER]
    assert ids(graph["receivers"]) == [CH2, CH4]


def test_hidden_counts_the_connections_outside_the_view(unit: tuple[ProjectModel, str]) -> None:
    """Project links: ch1 and switch A on 1/1/1 (2) plus the 5 of the function. Depth 1 shows the 5 of the function."""
    model, function_id = unit
    assert focus_graph(model, function_id, 1)["hidden"] == 2


def test_depth_two_adds_the_other_addresses_of_the_neighbours(unit: tuple[ProjectModel, str]) -> None:
    """Switch A also sits on 1/1/1 (shared with ch1): that is a neighbour of a neighbour."""
    model, function_id = unit
    shallow = focus_graph(model, function_id, 1)
    deep = focus_graph(model, function_id, 2)
    assert all(node["also"] == [] for node in shallow["senders"] + shallow["receivers"])
    switch_a = next(n for n in deep["senders"] if n["id"] == SWITCH_A)
    ch1 = model.objects[CH1]
    assert switch_a["also"] == [{"address": "1/1/1", "name": "Küche-Licht", "function_id": "", "function_name": "",
                                 "neighbours": [{"id": CH1, "name": "Aktor", "sub": ch1.label}], "others": 0}]
    assert all(node["also"] == [] for node in deep["senders"] + deep["receivers"] if node["id"] != SWITCH_A)
    assert deep["hidden"] == 0  # ch1 on 1/1/1 is listed by name now, so no link is left out


SHARED = "1/1/7"  # a group address of the fixture without members


def share(model: ProjectModel, *object_ids: str) -> ProjectModel:
    return model.with_changes([LinkObject(object_id, SHARED) for object_id in object_ids])


def also_of(graph: dict, object_id: str) -> dict:
    node = next(n for n in graph["senders"] + graph["receivers"] if n["id"] == object_id)
    return next(entry for entry in node["also"] if entry["address"] == SHARED)


def test_the_neighbours_of_a_neighbour_are_listed_by_name_without_the_nodes_of_the_graph(unit: tuple[ProjectModel, str]) -> None:
    """Switch B and ch2 are nodes and share 1/1/7 with a free sender: B's list holds the sender, neither B itself nor ch2."""
    model, function_id = unit
    linked = share(model, SWITCH_B, CH2, FREE_SENDER)
    entry = also_of(focus_graph(linked, function_id, 2), SWITCH_B)
    assert [other["id"] for other in entry["neighbours"]] == [FREE_SENDER]
    assert entry["neighbours"][0]["name"] == "Taster" and "Objekt 8" in entry["neighbours"][0]["sub"]
    assert entry["others"] == 0


def test_the_name_list_per_address_is_capped_sorted_and_the_rest_is_counted(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    raw = model.project_data()
    extra = [add_object(raw, ACTOR, number, CH2) for number in range(20, 28)]
    linked = share(ProjectModel(raw), SWITCH_B, *extra)
    entry = also_of(focus_graph(linked, function_id, 2), SWITCH_B)
    names = [other["id"] for other in entry["neighbours"]]
    assert names == extra[:focus.MAX_NEIGHBOURS] and len(set(names)) == len(names)
    assert entry["others"] == len(extra) - focus.MAX_NEIGHBOURS
    assert focus_graph(linked, function_id, 2) == focus_graph(linked, function_id, 2)


def test_the_name_list_of_one_answer_is_bounded_and_the_remainder_is_counted(unit: tuple[ProjectModel, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Budget 3: switch A's list takes ch1 (1 name), switch B's list gets the other 2 of its 10 and counts the rest."""
    model, function_id = unit
    raw = model.project_data()
    extra = [add_object(raw, ACTOR, number, CH2) for number in range(20, 30)]
    linked = share(ProjectModel(raw), SWITCH_B, *extra)
    monkeypatch.setattr(focus, "MAX_NEIGHBOUR_TOTAL", 3)
    graph = focus_graph(linked, function_id, 2)
    entries = [e for n in graph["senders"] + graph["receivers"] for e in n["also"]]
    assert sum(len(e["neighbours"]) for e in entries) == 3
    entry = also_of(graph, SWITCH_B)
    assert len(entry["neighbours"]) == 2 and len(entry["neighbours"]) + entry["others"] == len(extra)


def test_hidden_at_depth_two_counts_the_links_of_the_listed_names_as_shown(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    linked = share(model, SWITCH_B, FREE_SENDER)
    total = sum(len(o.group_addresses) for o in linked.objects.values())
    deep = focus_graph(linked, function_id, 2)
    assert deep["hidden"] == total - 9  # unit 5 links, (A, 1/1/1), (ch1, 1/1/1), (B, shared), (free sender, shared)
    shallow = focus_graph(linked, function_id, 1)
    assert shallow["hidden"] == total - 5  # unit 5 links


def test_an_other_address_of_a_neighbour_names_the_function_that_owns_it(unit: tuple[ProjectModel, str]) -> None:
    model, first = unit
    second_model, second = with_function(model, {"switch": [FREE_SENDER, SWITCH_B]}, "Zweites Licht")
    switch_b = next(n for n in focus_graph(second_model, first, 2)["senders"] if n["id"] == SWITCH_B)
    assert [(a["function_id"], a["function_name"]) for a in switch_b["also"]] == [(second, "Zweites Licht")]


def test_a_dual_direction_object_stands_on_the_side_of_its_role(wide: ProjectModel) -> None:
    """A switching actuator that also sends is a receiver of a command role but a sender of a status role."""
    raw = wide.project_data()
    for object_id in (CH2, CH4):
        raw["communication_objects"][object_id]["flags"].update(transmit=True)
    model, function_id = with_function(ProjectModel(raw), {"switch": [SWITCH_B, CH2], "switch_status": [CH4]})
    graph = focus_graph(model, function_id, 1)
    assert set(ids(graph["senders"])) == {SWITCH_B, CH4}
    assert ids(graph["receivers"]) == [CH2]
    assert next(n for n in graph["senders"] if n["id"] == CH4)["role"] == "Schaltstatus"


def test_the_graph_follows_the_draft_links_not_only_the_stored_bindings(unit: tuple[ProjectModel, str]) -> None:
    """An object linked to the address of the function later (matrix commit) appears as a neighbour."""
    model, function_id = unit
    linked = model.with_changes([LinkObject(FREE_SENDER, "1/0/10")])
    assert FREE_SENDER in ids(focus_graph(linked, function_id, 1)["senders"])
    assert focus_graph(linked, function_id, 1)["hidden"] == 2


# --- errors --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("depth", [0, 3, -1, 10])
def test_a_depth_other_than_one_or_two_is_refused(unit: tuple[ProjectModel, str], depth: int) -> None:
    model, function_id = unit
    with pytest.raises(ValueError, match="Tiefe"):
        focus_graph(model, function_id, depth)


def test_an_unknown_function_is_refused_with_a_german_text(model: ProjectModel) -> None:
    with pytest.raises(LookupError, match="Diese Funktion gibt es nicht"):
        focus_graph(model, "0" * 32, 1)


# --- candidates ----------------------------------------------------------------------------------------------------

def test_candidates_are_the_free_objects_that_fit_the_function(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    graph = focus_graph(model, function_id, 1)
    assert ids(graph["candidates"]["senders"]) == [FREE_SENDER]
    assert ids(graph["candidates"]["receivers"]) == [FREE_RECEIVER]
    assert graph["candidates_total"] == {"senders": 1, "receivers": 1}
    candidate = graph["candidates"]["receivers"][0]
    assert candidate["name"] == "Aktor" and "Objekt 8" in candidate["sub"] and candidate["tag"] == "1.001"


def test_candidates_come_with_the_partner_the_connection_preview_needs(unit: tuple[ProjectModel, str]) -> None:
    """A new sender is linked with a receiver of the function, a new receiver with a sender; both sit on the function address."""
    model, function_id = unit
    candidates = focus_graph(model, function_id, 1)["candidates"]
    assert candidates["partner_of_senders"] in {CH2, CH4}
    assert candidates["partner_of_receivers"] in {SWITCH_A, SWITCH_B, EXTRA_SENDER}
    assert model.objects[candidates["partner_of_senders"]].group_addresses[0] == "1/0/10"


def test_candidates_never_include_objects_that_cannot_work(unit: tuple[ProjectModel, str]) -> None:
    """The temperature sensor sends 9.001 into a 1.001 address, the dimmer takes 3.007, the linked ch1 already has an address."""
    model, function_id = unit
    candidates = focus_graph(model, function_id, 1)["candidates"]
    offered = ids(candidates["senders"]) + ids(candidates["receivers"])
    assert TEMPERATURE not in offered and DIMMER not in offered and CH1 not in offered
    assert not set(offered) & set(ids(focus_graph(model, function_id, 1)["senders"]))


def test_candidates_are_capped_and_the_total_tells_how_many_there_are(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    raw = model.project_data()
    for number in range(20, 20 + focus.MAX_CANDIDATES + 5):
        add_object(raw, ACTOR, number, CH2)
    graph = focus_graph(ProjectModel(raw), function_id, 1)
    assert len(graph["candidates"]["receivers"]) == focus.MAX_CANDIDATES
    assert graph["candidates_total"]["receivers"] == focus.MAX_CANDIDATES + 5 + 1


def test_a_function_without_receivers_has_no_sender_candidates(wide: ProjectModel) -> None:
    """A new sender needs a receiver of the function to link with: without one, nothing can be offered."""
    raw = wide.project_data()
    raw["communication_objects"][CH2]["flags"].update(transmit=True)
    model, function_id = with_function(ProjectModel(raw), {"switch_status": [CH2], "switch": [SWITCH_B]})
    graph = focus_graph(model, function_id, 1)
    assert graph["candidates"]["partner_of_receivers"] is not None
    assert graph["receivers"] == [] and graph["candidates"]["partner_of_senders"] is None
    assert graph["candidates"]["senders"] == []


def test_receivers_with_the_function_address_as_a_later_address_give_no_sender_partner(wide: ProjectModel) -> None:
    """plan_link joins the FIRST address of the partner. ch2 and ch4 sit on 1/1/7 first, so no receiver qualifies,
    although two receivers are listed: the view must not say that the function has no receiver."""
    first = share(wide, CH2, CH4)
    model, function_id = with_function(first, {"switch": [SWITCH_B, CH2, CH4]})
    assert model.objects[CH2].group_addresses == (SHARED, "1/0/10")
    graph = focus_graph(model, function_id, 1)
    assert ids(graph["receivers"]) == [CH2, CH4]
    assert graph["candidates"]["partner_of_senders"] is None and graph["candidates"]["senders"] == []
    assert graph["candidates"]["partner_of_receivers"] == SWITCH_B  # the sender still qualifies
    assert ids(graph["candidates"]["receivers"]) == [FREE_RECEIVER]


def test_the_anchor_is_the_first_neighbour_whose_first_address_belongs_to_the_function(wide: ProjectModel) -> None:
    first = share(wide, CH2)
    model, function_id = with_function(first, {"switch": [SWITCH_B, CH2, CH4]})
    assert focus_graph(model, function_id, 1)["candidates"]["partner_of_senders"] == CH4  # ch2 has 1/1/7 first


def test_a_function_with_two_roles_offers_candidates_only_for_the_address_of_the_partner(wide: ProjectModel) -> None:
    """The preview joins one address. The address of the other role is not reachable here (the matrix links it)."""
    raw = wide.project_data()
    raw["communication_objects"][CH4]["flags"].update(transmit=True)
    model, function_id = with_function(ProjectModel(raw), {"switch": [SWITCH_B, CH2], "switch_status": [CH4]})
    graph = focus_graph(model, function_id, 1)
    assert [a["address"] for a in graph["center"]["addresses"]] == ["1/0/10", "1/0/11"]
    assert ids(graph["candidates"]["receivers"]) == [FREE_RECEIVER]


def two_roles(wide: ProjectModel) -> tuple[ProjectModel, str]:
    """Schalten + Status: the button (command, 1/0/10) and ch2 are the switch role, the actuator's ch4 reports on 1/0/11."""
    raw = wide.project_data()
    raw["communication_objects"][CH4]["flags"].update(transmit=True)
    return with_function(ProjectModel(raw), {"switch": [SWITCH_B, CH2], "switch_status": [CH4]})


def test_the_center_names_the_direction_of_every_address(wide: ProjectModel) -> None:
    model, function_id = two_roles(wide)
    addresses = focus_graph(model, function_id, 1)["center"]["addresses"]
    assert [(a["address"], a["label"], a["direction"]) for a in addresses] == [("1/0/10", "Schalten", "command"), ("1/0/11", "Schaltstatus", "status")]


def test_a_new_receiver_never_defaults_onto_the_feedback_address(wide: ProjectModel) -> None:
    """Senders sort [ch4 (status, 1/0/11), button (command, 1/0/10)]: the anchor is the button, not the actuator's status object."""
    model, function_id = two_roles(wide)
    graph = focus_graph(model, function_id, 1)
    assert ids(graph["senders"]) == [CH4, SWITCH_B]
    assert graph["candidates"]["partner_of_receivers"] == SWITCH_B
    assert model.objects[SWITCH_B].group_addresses[0] == "1/0/10"


def test_a_new_sender_never_defaults_onto_the_feedback_address_either(wide: ProjectModel) -> None:
    """A sender joins the first address of a receiver neighbour. A receiver of the status role sorts first here and is skipped:
    a new sender belongs on the command address (command roles are the ones senders drive)."""
    raw = wide.project_data()
    raw["communication_objects"][CH4]["flags"].update(transmit=True)
    early = add_object(raw, ACTOR, 0, CH2)  # number 0: sorts before ch2
    model, function_id = with_function(ProjectModel(raw), {"switch": [SWITCH_B, CH2], "switch_status": [CH4, early]})
    graph = focus_graph(model, function_id, 1)
    assert ids(graph["receivers"]) == [early, CH2]
    assert model.objects[early].group_addresses[0] == "1/0/11"
    assert graph["candidates"]["partner_of_senders"] == CH2


def test_when_only_a_status_object_can_anchor_it_is_still_offered_and_the_center_marks_the_address_as_status(wide: ProjectModel) -> None:
    """The button sits on another address first, so only ch4 (feedback address 1/0/11) qualifies: offered, but flagged by the
    direction of its address in the center, which the view turns into a visible warning."""
    raw = wide.project_data()
    raw["communication_objects"][CH4]["flags"].update(transmit=True)
    first = share(ProjectModel(raw), SWITCH_B)
    model, function_id = with_function(first, {"switch": [SWITCH_B, CH2], "switch_status": [CH4]})
    graph = focus_graph(model, function_id, 1)
    partner = graph["candidates"]["partner_of_receivers"]
    assert partner == CH4 and model.objects[CH4].group_addresses[0] == "1/0/11"
    directions = {a["address"]: a["direction"] for a in graph["center"]["addresses"]}
    assert directions[model.objects[partner].group_addresses[0]] == "status"
    assert ids(graph["candidates"]["receivers"]) == [FREE_RECEIVER]


def test_the_model_never_puts_one_object_on_two_roles_of_a_function(wide: ProjectModel) -> None:
    """Why a node has one unit address in practice: linking an object to a second role address of the same function is refused."""
    raw = wide.project_data()
    raw["communication_objects"][CH4]["flags"].update(transmit=True)
    model, _ = with_function(ProjectModel(raw), {"switch": [SWITCH_B, CH2], "switch_status": [CH4]})
    with pytest.raises(ValueError, match="nur eine Rolle"):
        model.with_changes([LinkObject(FREE_SENDER, "1/0/10"), LinkObject(FREE_SENDER, "1/0/11")])


def test_hidden_counts_the_link_of_a_node_to_the_address_of_another_function(unit: tuple[ProjectModel, str]) -> None:
    """Switch B sits on the address of a second function: depth 1 does not show that link, depth 2 does."""
    model, first = unit
    both, _ = with_function(model, {"switch": [FREE_SENDER, SWITCH_B]}, "Zweites Licht")
    total = sum(len(o.group_addresses) for o in both.objects.values())
    on_first = 5
    assert focus_graph(both, first, 1)["hidden"] == total - on_first
    deep = focus_graph(both, first, 2)
    assert deep["hidden"] == total - on_first - 1 - 2 - 1 and deep["hidden"] >= 0  # (B, second) and A/ch1 on 1/1/1; the free sender is listed


# --- the text filter of the candidates -----------------------------------------------------------------------------

def candidate_ids(graph: dict, side: str) -> list[str]:
    return ids(graph["candidates"][side])


def test_the_filter_narrows_the_candidates_by_device_and_object_text(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    assert candidate_ids(focus_graph(model, function_id, 1, "aktor"), "receivers") == [FREE_RECEIVER]
    assert candidate_ids(focus_graph(model, function_id, 1, "aktor"), "senders") == []
    assert candidate_ids(focus_graph(model, function_id, 1, "TASTER"), "senders") == [FREE_SENDER]
    assert candidate_ids(focus_graph(model, function_id, 1, "objekt 8"), "senders") == [FREE_SENDER]


@pytest.mark.parametrize("text", ["kuche", "KÜCHE", "  küche  ", "eg › küche"])
def test_the_filter_folds_case_and_umlauts_and_reads_the_room(unit: tuple[ProjectModel, str], text: str) -> None:
    model, function_id = unit
    graph = focus_graph(model, function_id, 1, text)
    assert candidate_ids(graph, "senders") == [FREE_SENDER] and candidate_ids(graph, "receivers") == [FREE_RECEIVER]


def test_a_filter_without_a_match_gives_no_candidates_and_a_zero_total(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    graph = focus_graph(model, function_id, 1, "zzz")
    assert graph["candidates"]["senders"] == [] and graph["candidates"]["receivers"] == []
    assert graph["candidates_total"] == {"senders": 0, "receivers": 0}
    assert focus_graph(model, function_id, 1, "   ")["candidates_total"] == {"senders": 1, "receivers": 1}  # blank = no filter


def test_the_cap_applies_after_the_filter_and_the_total_counts_the_matches(unit: tuple[ProjectModel, str]) -> None:
    """55 more receivers. Without a filter the list is cut at 50 of 56; a filter reaches a candidate behind the cut."""
    model, function_id = unit
    raw = model.project_data()
    numbers = list(range(20, 75))
    for number in numbers:
        add_object(raw, ACTOR, number, CH2)
    big = ProjectModel(raw)
    plain = focus_graph(big, function_id, 1)
    last = f"{ACTOR}/O-{numbers[-1]}"
    assert len(plain["candidates"]["receivers"]) == focus.MAX_CANDIDATES and last not in candidate_ids(plain, "receivers")
    narrowed = focus_graph(big, function_id, 1, "extra 74")
    assert candidate_ids(narrowed, "receivers") == [last] and narrowed["candidates_total"]["receivers"] == 1
    some = focus_graph(big, function_id, 1, "extra 5")
    assert some["candidates_total"]["receivers"] == 10 and len(some["candidates"]["receivers"]) == 10


def test_an_over_long_filter_is_refused_and_the_limit_itself_is_fine(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    focus_graph(model, function_id, 1, "a" * focus.MAX_FILTER)
    with pytest.raises(ValueError, match="höchstens 80 Zeichen"):
        focus_graph(model, function_id, 1, "a" * (focus.MAX_FILTER + 1))
    focus_graph(model, function_id, 1, " " * 200 + "aktor")  # the length counts after trimming


def test_the_filter_does_not_touch_the_graph_itself(unit: tuple[ProjectModel, str]) -> None:
    model, function_id = unit
    plain, filtered = focus_graph(model, function_id, 2), focus_graph(model, function_id, 2, "zzz")
    for key in ("center", "senders", "receivers", "hidden", "depth"):
        assert plain[key] == filtered[key], key


# --- the route -----------------------------------------------------------------------------------------------------

def planned_function(client: TestClient) -> str:
    from projects.test_app import add_function
    assert add_function(client).status_code == 201
    return next(f["id"] for f in client.get("/api/functions").json())


def test_the_route_answers_with_the_graph(client: TestClient) -> None:  # noqa: F811
    function_id = planned_function(client)
    body = client.get(f"/api/focus/{function_id}").json()
    assert body["center"]["id"] == function_id and body["depth"] == 1
    assert {n["id"] for n in body["senders"]} == {SWITCH_B} and {n["id"] for n in body["receivers"]} == {CH2}
    assert client.get(f"/api/focus/{function_id}", params={"depth": 2}).json()["depth"] == 2


def test_the_route_answers_an_unknown_function_with_a_404_text(client: TestClient) -> None:  # noqa: F811
    response = client.get(f"/api/focus/{'0' * 32}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Diese Funktion gibt es nicht."}


@pytest.mark.parametrize("depth", ["3", "0"])
def test_the_route_refuses_a_bad_depth_with_a_422_text(client: TestClient, depth: str) -> None:  # noqa: F811
    response = client.get(f"/api/focus/{planned_function(client)}", params={"depth": depth})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str) and "Tiefe" in response.json()["detail"]


def test_the_route_refuses_a_depth_that_is_no_number_with_a_422_list(client: TestClient) -> None:  # noqa: F811
    response = client.get(f"/api/focus/{planned_function(client)}", params={"depth": "abc"})
    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_the_route_filters_the_candidates_with_q(client: TestClient) -> None:  # noqa: F811
    function_id = planned_function(client)
    everything = client.get(f"/api/focus/{function_id}").json()["candidates_total"]
    body = client.get(f"/api/focus/{function_id}", params={"q": "zzz"}).json()
    assert body["candidates"]["senders"] == [] and body["candidates"]["receivers"] == []
    assert body["candidates_total"] == {"senders": 0, "receivers": 0} and sum(everything.values()) > 0
    kitchen = client.get(f"/api/focus/{function_id}", params={"q": "KÜCHE"}).json()
    assert kitchen["candidates_total"] == everything


def test_the_route_refuses_an_over_long_q_with_a_422_text(client: TestClient) -> None:  # noqa: F811
    response = client.get(f"/api/focus/{planned_function(client)}", params={"q": "a" * 81})
    assert response.status_code == 422
    assert response.json() == {"detail": "Der Filter darf höchstens 80 Zeichen lang sein."}
