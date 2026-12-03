"""Intents from the product file and the channel copy of the board "Geräteparameter" (proposals only, never written)."""
from pathlib import Path
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters, validate_parameters
from knxplain.projects.parameter_channels import apply_intent, copy_channel, intent_options

A = "M-0001_A-2"
FUNC, CMD, ON_DELAY, STEP, DIM_TIME, TRAVEL, SLAT = range(1, 8)
NAMES = {FUNC: ("func", "PT-Func", "0", "Funktion der Wippe"), CMD: ("cmd", "PT-Cmd", "2", "Schaltbefehl"),
         ON_DELAY: ("ondelay", "PT-Sec", "0", "Einschaltverzögerung"), STEP: ("step", "PT-Cmd", "0", "Dimmschritt"),
         DIM_TIME: ("dimtime", "PT-Time", "5", "Dimmzeit"), TRAVEL: ("travel", "PT-Sec", "60", "Fahrweg"),
         SLAT: ("slat", "PT-Small", "0", "Lamellenstellung")}  # the manufacturer default of slat lies outside its range


def pid(channel: int, kind: int) -> str:
    return f"{A}_P-{channel}{kind}_R-{channel}{kind}"


def _parameters() -> str:
    return "".join(f'<Parameter Id="{A}_P-{c}{k}" Name="{name}_{c}" ParameterType="{A}_{kind}" Value="{default}" Text="{text} {c}"/>'
                   for c in (1, 2, 3) for k, (name, kind, default, text) in NAMES.items())


def _channel(c: int, cmd_access: str = "") -> str:
    ref = lambda k, extra="": f'<ParameterRefRef RefId="{pid(c, k)}"{extra}/>'
    return (f'<Channel Id="CH-{c}" Name="W{c}" Text="Wippe {c}"><ParameterBlock Name="B{c}">{ref(FUNC)}<choose ParamRefId="{pid(c, FUNC)}">'
            f'<when test="0">{ref(CMD, cmd_access)}{ref(ON_DELAY)}</when><when test="1">{ref(STEP)}{ref(DIM_TIME)}</when>'
            f'<when test="2">{ref(TRAVEL)}{ref(SLAT)}</when></choose></ParameterBlock></Channel>')


APPLICATION = f"""<KNX><ApplicationProgram Id="{A}" Name="Taster" MaskVersion="MV-07B0"><Static>
<ParameterTypes>
  <ParameterType Id="{A}_PT-Func"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Value="0" Text="Schalten"/>
    <Enumeration Value="1" Text="Dimmen"/><Enumeration Value="2" Text="Jalousie"/></TypeRestriction></ParameterType>
  <ParameterType Id="{A}_PT-Cmd"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Value="0" Text="Ein"/>
    <Enumeration Value="1" Text="Aus"/><Enumeration Value="2" Text="Um"/></TypeRestriction></ParameterType>
  <ParameterType Id="{A}_PT-Sec"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="250"/></ParameterType>
  <ParameterType Id="{A}_PT-Small"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="1" maxInclusive="10"/></ParameterType>
  <ParameterType Id="{A}_PT-Time"><TypeTime SizeInBit="16" Unit="Seconds" minInclusive="0" maxInclusive="600"/></ParameterType>
</ParameterTypes>
<Parameters>{_parameters()}<Parameter Id="{A}_P-99" Name="misc" ParameterType="{A}_PT-Sec" Value="1" Text="Sendeverhalten"/></Parameters>
<ParameterRefs>{"".join(f'<ParameterRef Id="{pid(c, k)}" RefId="{A}_P-{c}{k}"/>' for c in (1, 2, 3) for k in NAMES)}
  <ParameterRef Id="{A}_P-99_R-99" RefId="{A}_P-99"/></ParameterRefs>
</Static><Dynamic>{_channel(1)}{_channel(2, ' Access="Read"')}{_channel(3)}
<ParameterBlock Id="PB-MISC" Text="Sonstiges"><ParameterRefRef RefId="{A}_P-99_R-99"/></ParameterBlock>
</Dynamic></ApplicationProgram></KNX>"""
WIPPE = {c: [f"CH-{c}"] for c in (1, 2, 3)}
MISC = ["PB-MISC"]


def channel(application: Application, *labels: str) -> list[str]:
    """The path ids of the channel the texts name, read from the rows: the API takes ids, the tests read better with texts."""
    found = next((row["group_ids"][:len(labels)] for row in describe_parameters(application)
                  if row["group_labels"][:len(labels)] == list(labels)), None)
    assert found is not None, labels
    return found


@pytest.fixture(scope="module")
def application() -> Application:
    return Application(ElementTree.fromstring(APPLICATION))


def rows_of(application, overrides=None, baseline=None):
    return describe_parameters(application, overrides, baseline=baseline)


def intent(c: int, value: str) -> dict:
    return next(option for option in intent_options(Application(ElementTree.fromstring(APPLICATION)), WIPPE[c]) if option["value"] == value)


# --- intents --------------------------------------------------------------------------------------------------------

def test_the_intents_of_a_channel_are_the_options_of_its_driver_with_the_texts_of_the_product_file(application) -> None:
    assert intent_options(application, WIPPE[1]) == [{"parameter_id": pid(1, FUNC), "value": "0", "label": "Schalten"},
                                                     {"parameter_id": pid(1, FUNC), "value": "1", "label": "Dimmen"},
                                                     {"parameter_id": pid(1, FUNC), "value": "2", "label": "Jalousie"}]


def test_a_channel_is_also_named_by_one_id_as_text(application) -> None:
    assert intent_options(application, "CH-1") == intent_options(application, ["CH-1"])


def test_a_text_path_names_no_channel(application) -> None:
    assert intent_options(application, ["Wippe 1"]) == [] and intent_options(application, "Wippe 1") == []


def test_a_channel_without_a_driver_or_an_unknown_channel_offers_no_intent(application) -> None:
    assert intent_options(application, MISC) == []
    assert intent_options(application, ["Gibt es nicht"]) == [] and intent_options(application, []) == []


def test_the_driver_follows_the_values_the_rows_were_built_with(application) -> None:
    rows = rows_of(application, baseline={pid(2, FUNC): "1"})
    with_rows = [option["label"] for option in intent_options(application, WIPPE[2], rows)]
    without_rows = [option["label"] for option in intent_options(application, WIPPE[2])]
    assert with_rows == without_rows == ["Schalten", "Dimmen", "Jalousie"]


def test_an_intent_sets_the_driver_and_the_defaults_of_the_newly_visible_parameters(application) -> None:
    rows = rows_of(application)
    result = apply_intent(application, rows, WIPPE[1], intent(1, "1"), {})
    assert result["set"] == {pid(1, FUNC): "1", pid(1, STEP): "0", pid(1, DIM_TIME): "5"}
    after = {row["id"]: row for row in rows_of(application, result["set"])}
    assert sorted(result["defaults_applied"]) == sorted([pid(1, STEP), pid(1, DIM_TIME)])
    assert all(after[key]["value"] == after[key]["default"] for key in result["defaults_applied"])
    assert result["kept"] == [] and result["rejected"] == []


def test_a_parameter_changed_before_is_kept_with_its_value(application) -> None:
    baseline = {pid(1, STEP): "1"}  # the device holds a value that differs from the manufacturer default
    result = apply_intent(application, rows_of(application, {pid(1, ON_DELAY): "9"}, baseline), WIPPE[1], intent(1, "1"), baseline)
    assert pid(1, STEP) in result["kept"] and pid(1, STEP) not in result["set"]
    assert pid(1, ON_DELAY) not in result["set"]
    assert result["set"] == {pid(1, FUNC): "1", pid(1, DIM_TIME): "5"}
    assert result["removed"] == [pid(1, ON_DELAY)]  # its draft value would no longer be editable: it leaves the draft


def test_a_draft_value_that_the_intent_hides_leaves_the_draft_and_the_rest_validates(application) -> None:
    draft = {pid(1, ON_DELAY): "9", pid(2, ON_DELAY): "4"}
    result = apply_intent(application, rows_of(application, draft), WIPPE[1], intent(1, "2"), {})
    assert result["removed"] == [pid(1, ON_DELAY)]
    merged = {**{k: v for k, v in draft.items() if k not in result["removed"]}, **result["set"]}
    validate_parameters(application, merged)


def test_a_draft_value_of_a_newly_visible_parameter_is_kept_too(application) -> None:
    rows = rows_of(application, {pid(1, STEP): "2"})
    result = apply_intent(application, rows, WIPPE[1], intent(1, "1"), {})
    assert pid(1, STEP) in result["kept"] and pid(1, STEP) not in result["set"]


def test_choosing_the_current_function_proposes_nothing(application) -> None:
    result = apply_intent(application, rows_of(application), WIPPE[1], intent(1, "0"), {})
    assert result["set"] == {} and result["defaults_applied"] == []


def test_an_intent_the_product_file_does_not_offer_is_refused_with_a_german_text(application) -> None:
    rows = rows_of(application)
    with pytest.raises(ValueError, match="bietet die Produktdatei"):
        apply_intent(application, rows, WIPPE[1], {"parameter_id": pid(1, FUNC), "value": "7", "label": "?"}, {})
    with pytest.raises(ValueError, match="bietet die Produktdatei"):
        apply_intent(application, rows, WIPPE[1], {"parameter_id": pid(2, FUNC), "value": "1", "label": "Dimmen"}, {})
    with pytest.raises(ValueError, match="keine Absicht"):
        apply_intent(application, rows, MISC, {"parameter_id": pid(1, FUNC), "value": "1", "label": "Dimmen"}, {})


def test_a_default_that_violates_the_validation_is_never_proposed(application) -> None:
    result = apply_intent(application, rows_of(application), WIPPE[1], intent(1, "2"), {})
    assert pid(1, SLAT) not in result["set"] and pid(1, SLAT) not in result["defaults_applied"]
    assert [(entry["id"], "ganze Zahl von 1 bis 10" in entry["reason"]) for entry in result["rejected"]] == [(pid(1, SLAT), True)]
    validate_parameters(application, result["set"])  # the rest is valid as a whole


# --- channel copy ---------------------------------------------------------------------------------------------------

COPY_BASELINE = {pid(1, CMD): "0", pid(1, ON_DELAY): "30", pid(2, CMD): "2", pid(3, FUNC): "1", pid(3, CMD): "0"}


def copied(application, include_delays: bool, targets=(2, 3)):
    return copy_channel(rows_of(application, baseline=COPY_BASELINE), WIPPE[1], [WIPPE[c] for c in targets], include_delays)


def skipped_ids(result: dict) -> set[str]:
    return {entry["id"] for entry in result["skipped"]}


def test_only_the_values_that_differ_move_to_the_channel_with_the_same_definition(application) -> None:
    rows = rows_of(application, baseline={**COPY_BASELINE, pid(3, FUNC): "0"})
    result = copy_channel(rows, WIPPE[1], [WIPPE[3]], True)
    assert result["values"] == {pid(3, ON_DELAY): "30"}  # cmd_3 already holds "0", func_3 equals func_1


def test_without_delays_a_delay_is_skipped_with_its_reason(application) -> None:
    rows = rows_of(application, baseline={**COPY_BASELINE, pid(3, FUNC): "0"})
    result = copy_channel(rows, WIPPE[1], [WIPPE[3]], False)
    assert result["values"] == {}
    assert [entry["reason"] for entry in result["skipped"] if entry["id"] == pid(1, ON_DELAY)] == [
        "Verzögerung: nicht übernommen, weil „Auch Verzögerungen übernehmen“ aus ist."]


def test_a_parameter_without_a_counterpart_is_skipped(application) -> None:
    result = copied(application, True, targets=(3,))  # Wippe 3 dims: no switching command, no on delay
    assert {pid(1, CMD), pid(1, ON_DELAY)} <= skipped_ids(result)
    assert all(entry["reason"] == "Im Zielkanal gibt es keinen gleich definierten Parameter." for entry in result["skipped"]
               if entry["id"] in {pid(1, CMD), pid(1, ON_DELAY)})
    assert result["values"] == {pid(3, FUNC): "0"}  # the function itself is copied: Wippe 3 switches like Wippe 1


def test_a_copy_proposal_never_holds_a_value_the_validation_refuses(application) -> None:
    from knxplain.projects.parameter_channels import copy_proposal
    rows = rows_of(application, baseline=COPY_BASELINE)
    proposal = copy_proposal(application, rows, COPY_BASELINE, WIPPE[1], [WIPPE[2]], True)
    assert pid(2, CMD) not in proposal["values"] and proposal["values"] == {pid(2, ON_DELAY): "30"}
    refused = [entry for entry in proposal["skipped"] if entry["id"] == pid(2, CMD)]
    assert len(refused) == 1 and "nicht bearbeitbar" in refused[0]["reason"]
    assert proposal["changes"] == [{"id": pid(2, ON_DELAY), "label": "Einschaltverzögerung 2", "path": ["Wippe 2"], "path_ids": ["CH-2"],
                                    "from": "0", "to": "30"}]
    validate_parameters(application, proposal["values"], baseline=COPY_BASELINE)


def test_a_copied_function_takes_the_draft_values_it_hides_out_of_the_draft(application) -> None:
    from knxplain.projects.parameter_channels import copy_proposal
    rows = rows_of(application, {pid(3, STEP): "2"}, COPY_BASELINE)
    proposal = copy_proposal(application, rows, COPY_BASELINE, WIPPE[1], [WIPPE[3]], True)
    assert proposal["values"] == {pid(3, FUNC): "0"}
    assert proposal["removed"] == [{"id": pid(3, STEP), "label": "Dimmschritt 3",
                                    "reason": "wird aus dem Entwurf entfernt, weil der Parameter dann ausgeblendet ist."}]


def test_the_copy_matches_by_definition_not_by_position(application) -> None:
    rows = [row for row in rows_of(application, baseline={**COPY_BASELINE, pid(3, FUNC): "0"})]
    rows.sort(key=lambda row: row["id"], reverse=True)
    assert copy_channel(rows, WIPPE[1], [WIPPE[3]], True)["values"] == {pid(3, ON_DELAY): "30"}


def in_channel(key: str) -> dict:
    return {"group": f"Kanal {key}", "group_ids": [key], "group_labels": [f"Kanal {key}"]}


def test_a_target_with_another_value_range_is_skipped() -> None:
    source = {"id": "a", "name": "level_0", "text": "Stufe", **in_channel("K1"), "kind": "integer", "min": "0", "max": "9",
              "value": "5", "default": "0", "device_value": "5", "visible": True, "editable": True}
    target = {**source, "id": "b", "name": "level_1", **in_channel("K2"), "max": "3", "value": "0", "device_value": "0"}
    result = copy_channel([source, target], ["K1"], [["K2"]], True)
    assert result["values"] == {} and [entry["reason"] for entry in result["skipped"]] == ["Im Zielkanal hat der Parameter einen anderen Wertebereich."]
    assert [(entry["channel"], entry["channel_ids"]) for entry in result["skipped"]] == [(["Kanal K2"], ["K2"])]


def test_labels_of_a_channel_are_not_copied() -> None:
    source = {"id": "a", "name": "label_0", "text": "Beschriftung", **in_channel("K1"), "kind": "text", "value": "Flur",
              "default": "", "device_value": "Flur", "visible": True, "editable": True}
    target = {**source, "id": "b", "name": "label_1", **in_channel("K2"), "value": "", "device_value": ""}
    result = copy_channel([source, target], ["K1"], [["K2"]], True)
    assert result["values"] == {} and [entry["reason"] for entry in result["skipped"]] == ["Beschriftung des Kanals: wird nicht kopiert."]


def test_two_candidates_in_the_target_are_not_guessed() -> None:
    source = {"id": "a", "name": "mode_0", "text": "Modus", **in_channel("K1"), "kind": "integer", "min": "0", "max": "9",
              "value": "5", "default": "0", "device_value": "5", "visible": True, "editable": True}
    targets = [{**source, "id": key, "name": "mode_1", **in_channel("K2"), "value": "0", "device_value": "0"} for key in ("b", "c")]
    result = copy_channel([source, *targets], ["K1"], [["K2"]], True)
    assert result["values"] == {} and [entry["reason"] for entry in result["skipped"]] == ["Im Zielkanal passen mehrere Parameter, keiner wird geraten."]


def test_odd_rows_and_input_never_raise() -> None:
    assert copy_channel(None, ["K1"], [["K2"]], True) == {"values": {}, "skipped": [], "reset": []}
    assert copy_channel([1, "x", {}], "K1", "K2", False)["values"] == {}
    assert copy_channel([{"id": "a", **in_channel("K1"), "visible": True, "editable": True}], ["K1"], [["K1"]], True)["values"] == {}


# --- real product data ----------------------------------------------------------------------------------------------

PRODUCTS = Path(__file__).resolve().parents[1] / "fixtures/evidence/projects/haus/products"


def test_the_mdt_switch_actuator_offers_the_function_of_a_channel_from_its_channel_selection() -> None:
    application = Application.load(PRODUCTS / "MDT_KP_AKI_AKS_03_Switch_Actuator_V32d.knxprod", "M-0083_A-0016-32-22F5")
    for texts in (["Channel A"], ["Channel B", "Switching"]):
        labels = [option["label"] for option in intent_options(application, channel(application, *texts))]
        assert labels[:4] == ["not active", "switching", "staircase light", "switch impulse"], texts
    assert intent_options(application, channel(application, "General")) == []


def test_the_mdt_switch_actuator_copies_channel_b_to_c_and_d_by_definition() -> None:
    application = Application.load(PRODUCTS / "MDT_KP_AKI_AKS_03_Switch_Actuator_V32d.knxprod", "M-0083_A-0016-32-22F5")
    rows = describe_parameters(application, {})
    by_text = {(row["group"], row["text"].strip()): row for row in rows if row["visible"]}
    on_delay, cyclic = by_text[("Channel B › Switching", "On delay")], by_text[("Channel B › Switching", "Send state cyclic (0 = not active)")]
    rows = describe_parameters(application, {}, baseline={on_delay["id"]: "7", cyclic["id"]: "30"})
    source, targets_cd = channel(application, "Channel B"), [channel(application, f"Channel {c}") for c in "CD"]
    result = copy_channel(rows, source, targets_cd, False)
    targets = {by_text[(f"Channel {c} › Switching", "Send state cyclic (0 = not active)")]["id"] for c in "CD"}
    assert result["values"] == {key: "30" for key in targets}
    assert on_delay["id"] in skipped_ids(result)
    with_delays = copy_channel(rows, source, targets_cd, True)["values"]
    assert {by_text[(f"Channel {c} › Switching", "On delay")]["id"] for c in "CD"} <= set(with_delays)


# --- routes: proposals only, same accessor and errors as GET .../configuration --------------------------------------

DEVICE = "e853ca55d7c359e0963e1b093bc4ecef"  # MDT motion detector with a stored reading (tests/programming/test_programming.py)
LIGHT = ["M-0083_A-006E-43-AEDC_PB-22", "M-0083_A-006E-43-AEDC_PB-1"]  # "Channel selection › Light channel 1"
LIGHT_TEXT = ["Channel selection", "Light channel 1"]
GENERAL = ["M-0083_A-006E-43-AEDC_PB-21"]  # "General setting"
BASE = f"/api/devices/{DEVICE}/parameters"


@pytest.fixture(scope="module")
def device_client(tmp_path_factory):
    from programming.test_programming import setup
    folder = tmp_path_factory.mktemp("parameter-channels")
    app, _ = setup(folder)
    with TestClient(app) as test_client:
        test_client.folder = folder
        yield test_client


def test_the_intents_route_lists_the_driver_of_the_real_light_channel(device_client) -> None:
    answer = device_client.get(f"{BASE}/intents", params={"channel": LIGHT}).json()
    assert [option["label"] for option in answer["options"]] == ["not active", "active"]
    assert answer["parameter"]["id"].endswith("_P-138_R-256") and answer["current"] == "1"
    general = device_client.get(f"{BASE}/intents", params={"channel": GENERAL}).json()
    assert general["options"] == [] and general["parameter"] is None and general["current"] is None


def test_the_intent_route_only_computes_a_proposal(device_client) -> None:
    option = device_client.get(f"{BASE}/intents", params={"channel": LIGHT}).json()["options"][0]
    response = device_client.post(f"{BASE}/intent", json={"channel": LIGHT, "parameter_id": option["parameter_id"], "value": option["value"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["values"] == {option["parameter_id"]: "0"}
    assert body["changes"] == [{"id": option["parameter_id"], "label": "Light channel 1", "path": ["Channel selection"],
                                "path_ids": LIGHT[:1], "from": "active", "to": "not active"}]
    assert device_client.get(f"/api/devices/{DEVICE}/configuration").json()["proposals"] == {}
    assert not (device_client.folder / "configuration-draft.json").exists()


def test_the_intent_route_names_the_current_choice(device_client) -> None:
    option = device_client.get(f"{BASE}/intents", params={"channel": LIGHT}).json()["options"][1]
    body = device_client.post(f"{BASE}/intent", json={"channel": LIGHT, "parameter_id": option["parameter_id"], "value": option["value"]}).json()
    assert body["values"] == {} and body["notes"] == ["Der Kanal ist bereits so eingestellt."]


def test_the_copy_route_proposes_and_lists_what_it_skipped(device_client) -> None:
    response = device_client.post(f"{BASE}/copy", json={"source": LIGHT, "targets": [GENERAL], "include_delays": False})
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) >= {"values", "changes", "skipped", "kept", "notes"} and body["skipped"]
    assert all(set(entry) >= {"id", "label", "reason"} for entry in body["skipped"])


@pytest.mark.parametrize("path, payload, detail", [
    ("/intent", {"channel": LIGHT, "parameter_id": "x", "value": "1"}, "Diese Auswahl bietet die Produktdatei für den Kanal nicht an."),
    ("/intent", {"channel": GENERAL, "parameter_id": "x", "value": "1"}, "Für diesen Kanal bietet die Produktdatei keine Absicht an."),
    ("/intent", {"channel": [], "parameter_id": "x", "value": "1"}, "Bitte einen Kanal wählen."),
    ("/copy", {"source": LIGHT, "targets": []}, "Bitte mindestens einen Zielkanal wählen."),
    ("/copy", {"source": LIGHT, "targets": [["x"]] * 65}, "Höchstens 64 Zielkanäle auf einmal."),
    ("/copy", {"source": ["x" * 201], "targets": [["y"]]},
     "Die Gruppe darf höchstens 10 Teile mit je höchstens 200 Zeichen haben.")])
def test_the_routes_refuse_with_a_german_text(device_client, path, payload, detail) -> None:
    response = device_client.post(f"{BASE}{path}", json=payload)
    assert (response.status_code, response.json()["detail"]) == (422, detail)


def test_an_intent_for_a_text_path_is_refused(device_client) -> None:
    response = device_client.post(f"{BASE}/intent", json={"channel": LIGHT_TEXT, "parameter_id": "M-0083_A-006E-43-AEDC_P-138_R-256", "value": "0"})
    assert (response.status_code, response.json()["detail"]) == (422, "Für diesen Kanal bietet die Produktdatei keine Absicht an.")
    assert device_client.get(f"{BASE}/intents", params={"channel": LIGHT_TEXT}).json()["options"] == []


def test_the_routes_refuse_a_bad_body_with_a_list_and_an_unknown_device_with_404(device_client) -> None:
    bad = device_client.post(f"{BASE}/copy", json={"source": LIGHT})
    assert bad.status_code == 422 and isinstance(bad.json()["detail"], list)
    unknown = device_client.get("/api/devices/" + "0" * 32 + "/parameters/intents", params={"channel": LIGHT})
    assert (unknown.status_code, unknown.json()["detail"]) == (404, "Gerät nicht gefunden.")


def test_the_routes_refuse_while_a_device_job_runs(device_client) -> None:
    programming = device_client.app.state.programming
    programming.busy = True
    try:
        responses = [device_client.get(f"{BASE}/intents", params={"channel": LIGHT}),
                     device_client.post(f"{BASE}/copy", json={"source": LIGHT, "targets": [GENERAL]})]
    finally:
        programming.busy = False
    assert [response.status_code for response in responses] == [409, 409]


# --- fix round 1: driver scope, determinism, stale target drafts, the basis of a proposal ----------------------------

B = "M-0001_A-3"
SCOPES = f"""<KNX><ApplicationProgram Id="{B}" Name="Scopes" MaskVersion="MV-07B0"><Static>
<ParameterTypes><ParameterType Id="{B}_PT-E"><TypeRestriction Base="Value" SizeInBit="8"><Enumeration Value="0" Text="aus"/>
  <Enumeration Value="1" Text="ein"/></TypeRestriction></ParameterType></ParameterTypes>
<Parameters>{"".join(f'<Parameter Id="{B}_P-{n}" Name="p{n}" ParameterType="{B}_PT-E" Value="1" Text="Parameter {n}"/>' for n in range(1, 13))}</Parameters>
<ParameterRefs>{"".join(f'<ParameterRef Id="{B}_P-{n}_R-{n}" RefId="{B}_P-{n}"/>' for n in range(1, 13))}</ParameterRefs>
</Static><Dynamic>
<ParameterBlock Text="Auswahl"><ParameterRefRef RefId="{B}_P-1_R-1"/><ParameterRefRef RefId="{B}_P-5_R-5"/></ParameterBlock>
<choose ParamRefId="{B}_P-1_R-1"><when test="1"><Channel Name="N" Text="Verschachtelt"><ParameterBlock Name="n">
  <ParameterRefRef RefId="{B}_P-2_R-2"/><choose ParamRefId="{B}_P-2_R-2"><when test="1"><ParameterRefRef RefId="{B}_P-3_R-3"/>
  <ParameterRefRef RefId="{B}_P-4_R-4"/></when></choose></ParameterBlock></Channel></when></choose>
<choose ParamRefId="{B}_P-5_R-5"><when test="1">
  <Channel Name="G1" Text="Global 1"><ParameterBlock Name="g1"><ParameterRefRef RefId="{B}_P-6_R-6"/></ParameterBlock></Channel>
  <Channel Name="G2" Text="Global 2"><ParameterBlock Name="g2"><ParameterRefRef RefId="{B}_P-7_R-7"/></ParameterBlock></Channel>
</when></choose>
<Channel Name="S" Text="Geschwister"><ParameterBlock Name="s"><ParameterRefRef RefId="{B}_P-8_R-8"/><ParameterRefRef RefId="{B}_P-9_R-9"/>
  <choose ParamRefId="{B}_P-8_R-8"><when test="1"><ParameterRefRef RefId="{B}_P-10_R-10"/></when></choose>
  <choose ParamRefId="{B}_P-9_R-9"><when test="1"><ParameterRefRef RefId="{B}_P-11_R-11"/></when></choose>
</ParameterBlock></Channel>
</Dynamic></ApplicationProgram></KNX>"""


@pytest.fixture(scope="module")
def scopes() -> Application:
    return Application(ElementTree.fromstring(SCOPES))


def test_the_innermost_enclosing_choose_is_the_driver(scopes) -> None:
    assert {option["parameter_id"] for option in intent_options(scopes, channel(scopes, "Verschachtelt"))} == {f"{B}_P-2_R-2"}


def test_a_choose_that_also_encloses_other_groups_is_no_driver(scopes) -> None:
    assert intent_options(scopes, channel(scopes, "Global 1")) == [] and intent_options(scopes, channel(scopes, "Global 2")) == []


def test_two_sibling_candidates_are_ambiguous(scopes) -> None:
    assert intent_options(scopes, channel(scopes, "Geschwister")) == []


def test_the_driver_does_not_depend_on_the_order_of_the_candidates(scopes) -> None:
    rows, nested = rows_of(scopes), channel(scopes, "Verschachtelt")
    assert all(intent_options(scopes, nested, list(order)) == intent_options(scopes, nested, rows) for order in (rows, rows[::-1]))


def test_the_mtn_proximity_group_offers_no_device_wide_driver() -> None:
    application = Application.load(PRODUCTS / "MTN6185-xxxx_10_ETS5_2021_12_ALL9.knxprod", "M-0064_A-1841-10-47E1")
    assert intent_options(application, channel(application, "General settings", "Proximity sensor sensitivity")) == []
    assert intent_options(application, channel(application, "General settings", "Proximity function")) == []


def test_a_stale_target_draft_value_that_the_source_shares_with_the_device_is_reset(application) -> None:
    baseline = {**COPY_BASELINE, pid(3, FUNC): "0", pid(3, CMD): "0"}
    rows = rows_of(application, {pid(3, CMD): "1"}, baseline)
    result = copy_channel(rows, WIPPE[1], [WIPPE[3]], True)
    assert pid(3, CMD) not in result["values"] and result["reset"] == [pid(3, CMD)]
    from knxplain.projects.parameter_channels import copy_proposal
    proposal = copy_proposal(application, rows, baseline, WIPPE[1], [WIPPE[3]], True)
    assert [(entry["id"], entry["reason"]) for entry in proposal["removed"]] == [(pid(3, CMD), "wird auf den Gerätewert zurückgesetzt.")]


def test_a_copy_that_shows_new_parameters_in_the_target_says_to_compute_again(application) -> None:
    from knxplain.projects.parameter_channels import copy_proposal, dependent_later_note
    proposal = copy_proposal(application, rows_of(application, baseline=COPY_BASELINE), COPY_BASELINE, WIPPE[1], [WIPPE[3]], True)
    assert proposal["values"] == {pid(3, FUNC): "0"} and dependent_later_note() in proposal["notes"]


def test_an_intent_names_the_parameters_it_hides(application) -> None:
    rows = rows_of(application)
    result = apply_intent(application, rows, WIPPE[1], intent(1, "1"), {})
    assert sorted(result["hidden"]) == sorted([pid(1, CMD), pid(1, ON_DELAY)])


def test_a_proposal_carries_the_fingerprint_and_the_draft_it_was_computed_on(device_client) -> None:
    described = device_client.get(f"/api/devices/{DEVICE}/configuration").json()
    option = device_client.get(f"{BASE}/intents", params={"channel": LIGHT}).json()["options"][0]
    body = device_client.post(f"{BASE}/intent", json={"channel": LIGHT, "parameter_id": option["parameter_id"], "value": option["value"]}).json()
    assert body["fingerprint"] == described["fingerprint"]
    assert body["draft"] == {"parameters": described["proposals"], "download_options": described["download_options"]}
    copy = device_client.post(f"{BASE}/copy", json={"source": LIGHT, "targets": [GENERAL]}).json()
    assert copy["fingerprint"] == described["fingerprint"] and copy["draft"] == body["draft"]


def test_the_intent_that_hides_the_channel_says_so(device_client) -> None:
    option = device_client.get(f"{BASE}/intents", params={"channel": LIGHT}).json()["options"][0]
    body = device_client.post(f"{BASE}/intent", json={"channel": LIGHT, "parameter_id": option["parameter_id"], "value": option["value"]}).json()
    assert any(note.startswith("„not active“ blendet den ganzen Kanal aus") for note in body["notes"]), body["notes"]
