"""Parameter search of the board "Geräteparameter": hits over all manufacturer levels, filters, tree groups, the route."""
import random
from pathlib import Path
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from knxplain.products.application import Application
from knxplain.products.parameters import describe_parameters
from knxplain.projects.parameter_search import MAX_GROUP_PARTS, MAX_HITS, MAX_PART, MAX_QUERY, checked_group, checked_query, search_parameters

A = "M-0001_A-1"
MODE, ON_DELAY, OFF_DELAY, BUS_DELAY, BRIGHT_DELAY, FLOOR = (f"{A}_P-{n}_R-{n}" for n in range(1, 7))
APPLICATION = f"""<KNX><ApplicationProgram Id="{A}" Name="Test" MaskVersion="MV-07B0">
<Static>
  <ParameterTypes>
    <ParameterType Id="{A}_PT-Mode"><TypeRestriction Base="Value" SizeInBit="8">
      <Enumeration Value="0" Text="Aus"/><Enumeration Value="1" Text="Ein"/></TypeRestriction></ParameterType>
    <ParameterType Id="{A}_PT-Sec"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="250"/></ParameterType>
  </ParameterTypes>
  <Parameters>
    <Parameter Id="{A}_P-1" Name="mode" ParameterType="{A}_PT-Mode" Value="0" Text="Betriebsart"/>
    <Parameter Id="{A}_P-2" Name="on" ParameterType="{A}_PT-Sec" Value="5" Text="Einschaltverzögerung"/>
    <Parameter Id="{A}_P-3" Name="off" ParameterType="{A}_PT-Sec" Value="10" Text="Ausschaltverzögerung"/>
    <Parameter Id="{A}_P-4" Name="bus" ParameterType="{A}_PT-Sec" Value="0" Text="Verzögerung nach Busspannung"/>
    <Parameter Id="{A}_P-5" Name="bright" ParameterType="{A}_PT-Sec" Value="3" Text="Helligkeit: {{{{kanal}}}} Verzögerung"/>
    <Parameter Id="{A}_P-6" Name="floor" ParameterType="{A}_PT-Sec" Value="2" Text="Fußbodenheizung"/>
  </Parameters>
  <ParameterRefs>
    {"".join(f'<ParameterRef Id="{A}_P-{n}_R-{n}" RefId="{A}_P-{n}"/>' for n in range(1, 7))}
  </ParameterRefs>
</Static>
<Dynamic>
  <Channel Id="CH-A" Name="Kanal A" Text="Kanal A">
    <ParameterBlock Id="PB-OUT" Text="Ausgang">
      <ParameterRefRef RefId="{MODE}"/><ParameterRefRef RefId="{ON_DELAY}"/><ParameterRefRef RefId="{FLOOR}"/>
    </ParameterBlock>
    <ParameterBlock Id="PB-TIME" Text="Zeiten"><ParameterBlock Id="PB-EXT" Text="Erweitert">
      <ParameterRefRef RefId="{OFF_DELAY}"/>
      <choose ParamRefId="{MODE}"><when test="1"><ParameterRefRef RefId="{BRIGHT_DELAY}"/></when></choose>
    </ParameterBlock></ParameterBlock>
  </Channel>
  <ParameterBlock Id="PB-BEH" Text="Verhalten"><ParameterRefRef RefId="{BUS_DELAY}"/></ParameterBlock>
</Dynamic></ApplicationProgram></KNX>"""
EVERY_VISIBLE = {ON_DELAY, OFF_DELAY, BUS_DELAY, MODE, FLOOR}


@pytest.fixture(scope="module")
def application() -> Application:
    return Application(ElementTree.fromstring(APPLICATION))


def rows_of(application: Application, overrides=None, baseline=None) -> list[dict]:
    return describe_parameters(application, overrides, baseline=baseline)


def ids(answer: dict) -> set[str]:
    return {hit["id"] for hit in answer["hits"]}


def test_a_word_is_found_on_three_levels_with_the_full_path(application) -> None:
    answer = search_parameters(rows_of(application), "Verzögerung", False, True)
    paths = {hit["label"]: hit["path"] for hit in answer["hits"]}
    assert paths == {"Verzögerung nach Busspannung": ["Verhalten"],
                     "Einschaltverzögerung": ["Kanal A", "Ausgang"],
                     "Ausschaltverzögerung": ["Kanal A", "Zeiten", "Erweitert"]}
    assert (answer["total"], answer["levels"], answer["truncated"]) == (3, 3, False)


def test_a_hit_carries_standard_value_source_and_visibility(application) -> None:
    answer = search_parameters(rows_of(application, baseline={ON_DELAY: "30"}), "einschalt", False, True)
    assert answer["hits"] == [{"id": ON_DELAY, "path": ["Kanal A", "Ausgang"], "path_ids": ["CH-A", "PB-OUT"], "label": "Einschaltverzögerung", "std": "5",
                               "value": "30", "changed": True, "source": "gerät", "visible": True, "local": False,
                               "edit": {"kind": "integer", "raw": "30", "min": "0", "max": "250"}, "default_raw": "5"}]


def hit_of(application, word: str, **kwargs) -> dict:
    return search_parameters(rows_of(application, **kwargs), word, False, False)["hits"][0]


def test_an_editable_enum_offers_its_options_and_the_value_as_it_is_stored(application) -> None:
    hit = hit_of(application, "Betriebsart", baseline={MODE: "1"})
    assert hit["value"] == "Ein" and hit["edit"] == {"kind": "enum", "raw": "1", "options": [{"value": "0", "text": "Aus"}, {"value": "1", "text": "Ein"}]}


def test_the_raw_value_follows_draft_then_device_then_the_standard(application) -> None:
    assert hit_of(application, "Ausschalt")["edit"]["raw"] == "10"
    assert hit_of(application, "Ausschalt", baseline={OFF_DELAY: "20"})["edit"]["raw"] == "20"
    assert hit_of(application, "Ausschalt", overrides={OFF_DELAY: "30"}, baseline={OFF_DELAY: "20"})["edit"]["raw"] == "30"


def test_a_row_that_cannot_be_edited_has_no_edit_description(application) -> None:
    rows = rows_of(application)
    next(row for row in rows if row["id"] == FLOOR)["editable"] = False
    hit = next(h for h in search_parameters(rows, "Fußboden", False, False)["hits"])
    assert hit["edit"] is None


@pytest.mark.parametrize("odd", [
    pytest.param({"id": "x", "editable": True, "kind": "integer"}, id="integer-without-limits"),
    pytest.param({"id": "y", "editable": True}, id="without-kind"),
])
def test_an_editable_row_without_the_data_for_an_edit_has_no_edit_description(odd) -> None:
    assert search_parameters([odd], "", False, False)["hits"][0]["edit"] is None


@pytest.mark.parametrize("value_source, proposed, expected", [
    ("derived", False, "abgeleitet"), ("no_device_effect", False, "ohne_wirkung"), ("device", False, "gerät"),
    ("manufacturer_default", False, "standard"), ("derived", True, "entwurf"), ("inactive", False, "inaktiv")])
def test_the_source_names_derived_values_and_switches_without_device_effect(application, value_source, proposed, expected) -> None:
    row = next(r for r in rows_of(application, baseline={ON_DELAY: "30"}) if r["id"] == ON_DELAY)
    row.update(value_source=value_source, proposed=proposed)
    assert search_parameters([row], "", False, False)["hits"][0]["source"] == expected


@pytest.mark.parametrize("overrides, baseline, expected", [
    ({ON_DELAY: "7"}, {}, "entwurf"), ({}, {ON_DELAY: "5"}, "gerät"), ({}, {}, "standard"), ({ON_DELAY: "7"}, {ON_DELAY: "5"}, "entwurf")])
def test_the_source_names_draft_before_device_before_the_manufacturer_standard(application, overrides, baseline, expected) -> None:
    rows = rows_of(application, overrides, baseline)
    assert search_parameters(rows, "einschalt", False, True)["hits"][0]["source"] == expected


def test_a_device_value_equal_to_the_standard_is_not_changed(application) -> None:
    hit = search_parameters(rows_of(application, baseline={ON_DELAY: "5"}), "einschalt", False, True)["hits"][0]
    assert (hit["changed"], hit["value"], hit["std"]) == (False, "5", "5")


def test_only_changed_keeps_the_values_that_differ_from_the_standard(application) -> None:
    rows = rows_of(application, overrides={OFF_DELAY: "20"}, baseline={ON_DELAY: "30", BUS_DELAY: "0"})
    answer = search_parameters(rows, "", True, True)
    assert ids(answer) == {ON_DELAY, OFF_DELAY} and all(hit["changed"] for hit in answer["hits"])
    assert ids(search_parameters(rows, "Verzögerung", True, True)) == {ON_DELAY, OFF_DELAY}
    assert search_parameters(rows_of(application), "", True, True)["hits"] == []


def test_only_relevant_hides_what_the_manufacturer_condition_does_not_show_and_counts_it(application) -> None:
    rows = rows_of(application)
    shown = search_parameters(rows, "Verzögerung", False, True)
    assert BRIGHT_DELAY not in ids(shown) and shown["hidden"] == 1
    everything = search_parameters(rows, "Verzögerung", False, False)
    assert BRIGHT_DELAY in ids(everything) and everything["hidden"] == 0 and everything["total"] == 4
    assert [hit["visible"] for hit in everything["hits"] if hit["id"] == BRIGHT_DELAY] == [False]


def test_a_parameter_shown_by_a_choice_is_found_once_the_condition_is_met(application) -> None:
    answer = search_parameters(rows_of(application, overrides={MODE: "1"}), "Verzögerung", False, True)
    assert BRIGHT_DELAY in ids(answer) and answer["hidden"] == 0


def test_hidden_counts_only_what_the_other_filters_would_show(application) -> None:
    rows = rows_of(application)
    assert search_parameters(rows, "Fußboden", False, True)["hidden"] == 0
    assert search_parameters(rows, "Verzögerung", True, True)["hidden"] == 0  # nothing changed, so nothing is held back by relevance


def test_an_empty_query_lists_every_visible_parameter(application) -> None:
    rows = rows_of(application)
    assert ids(search_parameters(rows, "", False, True)) == EVERY_VISIBLE
    assert search_parameters(rows, "   \t ", False, True) == search_parameters(rows, "", False, True)
    assert len(search_parameters(rows, "", False, False)["hits"]) == 6


@pytest.mark.parametrize("query", ["verzogerung", "VERZÖGERUNG", "VerZogerung", "  verzögerung  "])
def test_the_query_ignores_case_and_umlauts(application, query) -> None:
    assert search_parameters(rows_of(application), query, False, True)["total"] == 3


def test_the_sharp_s_folds_to_ss_in_both_directions(application) -> None:
    rows = rows_of(application)
    assert ids(search_parameters(rows, "fussbodenheizung", False, True)) == {FLOOR}
    assert ids(search_parameters(rows, "Fußbodenheizung", False, True)) == {FLOOR}


def test_all_terms_must_occur_in_label_or_path_in_any_order(application) -> None:
    rows = rows_of(application)
    assert ids(search_parameters(rows, "kanal verzögerung", False, True)) == {ON_DELAY, OFF_DELAY}
    assert ids(search_parameters(rows, "verzögerung kanal", False, True)) == {ON_DELAY, OFF_DELAY}
    assert ids(search_parameters(rows, "erweitert aus", False, True)) == {OFF_DELAY}
    assert search_parameters(rows, "verzögerung unbekannt", False, True)["hits"] == []


@pytest.mark.parametrize("query", [".*", "(a+)+$", "[", "\\", "Ver.ögerung"])
def test_the_query_is_plain_text_never_a_pattern(application, query) -> None:
    assert search_parameters(rows_of(application), query, False, True)["hits"] == []


def test_a_placeholder_is_stripped_from_the_label(application) -> None:
    hit = [h for h in search_parameters(rows_of(application), "", False, False)["hits"] if h["id"] == BRIGHT_DELAY][0]
    assert hit["label"] == "Helligkeit: Verzögerung"


def test_an_enum_shows_the_label_of_the_standard_and_of_the_value(application) -> None:
    hit = search_parameters(rows_of(application, overrides={MODE: "1"}), "betriebsart", False, True)["hits"][0]
    assert (hit["std"], hit["value"], hit["changed"]) == ("Aus", "Ein", True)


def test_an_enum_value_without_an_option_shows_the_raw_value(application) -> None:
    hit = search_parameters(rows_of(application, baseline={MODE: "9"}), "betriebsart", False, True)["hits"][0]
    assert (hit["std"], hit["value"]) == ("Aus", "9")


def test_the_hits_are_sorted_by_path_then_label(application) -> None:
    hits = search_parameters(rows_of(application), "", False, True)["hits"]
    assert [(h["path"], h["label"]) for h in hits] == [
        (["Kanal A", "Ausgang"], "Betriebsart"), (["Kanal A", "Ausgang"], "Einschaltverzögerung"),
        (["Kanal A", "Ausgang"], "Fußbodenheizung"), (["Kanal A", "Zeiten", "Erweitert"], "Ausschaltverzögerung"),
        (["Verhalten"], "Verzögerung nach Busspannung")]


def test_the_answer_does_not_depend_on_the_order_of_the_rows(application) -> None:
    rows = rows_of(application, overrides={OFF_DELAY: "20"}, baseline={ON_DELAY: "30"})
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    assert search_parameters(shuffled, "verz", False, False) == search_parameters(rows, "verz", False, False)


def test_groups_count_the_top_two_levels_over_the_rows_that_pass_the_filters_but_ignore_the_query(application) -> None:
    rows = rows_of(application, overrides={OFF_DELAY: "20"})
    answer = search_parameters(rows, "nichts davon", False, True)
    assert answer["groups"] == [{"path": ["Kanal A", "Ausgang"], "path_ids": ["CH-A", "PB-OUT"], "count": 3, "changed": 0},
                                {"path": ["Kanal A", "Zeiten"], "path_ids": ["CH-A", "PB-TIME"], "count": 1, "changed": 1},
                                {"path": ["Verhalten"], "path_ids": ["PB-BEH"], "count": 1, "changed": 0}]
    assert search_parameters(rows, "", True, True)["groups"] == [{"path": ["Kanal A", "Zeiten"], "path_ids": ["CH-A", "PB-TIME"], "count": 1, "changed": 1}]
    assert sum(g["count"] for g in search_parameters(rows, "", False, False)["groups"]) == 6


def test_the_answer_has_no_device_wide_changed_count_any_more(application) -> None:
    """The root badge is the sum of the group counts, a count over rows that the groups do not show would disagree with the tree."""
    answer = search_parameters(rows_of(application, overrides={OFF_DELAY: "20"}), "", False, True)
    assert "changed_total" not in answer
    assert sum(group["changed"] for group in answer["groups"]) == 1


# --- group filter: the tree of the view asks for one group, the groups themselves stay complete -----------------

def test_a_group_keeps_the_hits_below_its_path_prefix(application) -> None:
    rows = rows_of(application)
    assert ids(search_parameters(rows, "", False, True, ["CH-A"])) == {MODE, ON_DELAY, FLOOR, OFF_DELAY}
    assert ids(search_parameters(rows, "", False, True, ["CH-A", "PB-TIME"])) == {OFF_DELAY}
    assert ids(search_parameters(rows, "", False, True, ["CH-A", "PB-TIME", "PB-EXT"])) == {OFF_DELAY}
    assert ids(search_parameters(rows, "", False, True, ["PB-BEH"])) == {BUS_DELAY}


def test_a_group_is_compared_element_by_element(application) -> None:
    rows = rows_of(application)
    assert search_parameters(rows, "", False, True, ["CH"])["hits"] == []
    assert search_parameters(rows, "", False, True, ["CH-A", "PB-TI"])["hits"] == []


def test_a_text_path_as_group_finds_nothing(application) -> None:
    rows = rows_of(application)
    assert search_parameters(rows, "", False, True, ["Kanal A"])["hits"] == []
    assert search_parameters(rows, "", False, True, ["Kanal A", "Zeiten"])["hits"] == []


def test_an_unknown_group_gives_no_hits_and_no_error(application) -> None:
    answer = search_parameters(rows_of(application), "", False, True, ["Gibt es nicht"])
    assert (answer["hits"], answer["total"], answer["levels"], answer["truncated"], answer["hidden"]) == ([], 0, 0, False, 0)
    assert answer["groups"]


def test_an_empty_or_odd_group_filters_nothing(application) -> None:
    rows = rows_of(application)
    everything = search_parameters(rows, "", False, True)
    for odd in ((), [], None, [""], ["  "], "Kanal A", 5, [None, 3]):
        assert search_parameters(rows, "", False, True, odd) == everything


def test_the_groups_stay_complete_whatever_group_is_asked_for(application) -> None:
    rows = rows_of(application, overrides={OFF_DELAY: "20"})
    plain = search_parameters(rows, "", False, True)["groups"]
    for group in (["CH-A"], ["PB-BEH"], ["Gibt es nicht"]):
        assert search_parameters(rows, "", False, True, group)["groups"] == plain


def test_a_group_works_together_with_query_changed_and_relevant(application) -> None:
    rows = rows_of(application, overrides={OFF_DELAY: "20"})
    assert ids(search_parameters(rows, "verzögerung", False, True, ["CH-A"])) == {ON_DELAY, OFF_DELAY}
    assert ids(search_parameters(rows, "verzögerung", True, True, ["CH-A"])) == {OFF_DELAY}
    assert search_parameters(rows, "verzögerung", True, True, ["PB-BEH"])["hits"] == []
    assert search_parameters(rows, "betriebsart", False, True, ["PB-BEH"])["hits"] == []


def test_hidden_counts_inside_the_group_only(application) -> None:
    rows = rows_of(application)
    inside = search_parameters(rows, "verzögerung", False, True, ["general"])
    assert (inside["hits"], inside["hidden"]) == ([], 1)  # BRIGHT_DELAY sits in the unplaced group "Allgemein" while hidden
    assert search_parameters(rows, "verzögerung", False, True, ["CH-A"])["hidden"] == 0
    assert ids(search_parameters(rows, "verzögerung", False, False, ["general"])) == {BRIGHT_DELAY}


def test_total_and_truncated_are_counted_after_the_group_filter() -> None:
    rows = [{"id": f"{g}{n:03d}", "text": f"Zeit {n:03d}", "group": f"Gruppe {g} › Unten", "group_ids": [f"G{g}", f"U{g}"],
             "group_labels": [f"Gruppe {g}", "Unten"], "default": "0", "value": "0", "visible": True}
            for g in "AB" for n in range(MAX_HITS + 20 if g == "B" else 5)]
    inside = search_parameters(rows, "", False, True, ["GB"])
    assert (len(inside["hits"]), inside["total"], inside["truncated"]) == (MAX_HITS, MAX_HITS + 20, True)
    assert {hit["path"][0] for hit in inside["hits"]} == {"Gruppe B"}
    other = search_parameters(rows, "", False, True, ["GA", "UA"])
    assert (other["total"], other["truncated"]) == (5, False)
    assert [g["count"] for g in search_parameters(rows, "", False, True, ["GA"])["groups"]] == [5, MAX_HITS + 20]


def test_the_hit_list_is_capped_and_says_so() -> None:
    rows = [{"id": f"P{n:03d}", "text": f"Zeit {n:03d}", "group": "Allgemein", "default": "0", "value": "0", "visible": True}
            for n in range(MAX_HITS + 50)]
    answer = search_parameters(rows, "zeit", False, True)
    assert (len(answer["hits"]), answer["total"], answer["truncated"]) == (MAX_HITS, MAX_HITS + 50, True)
    assert answer["hits"][0]["label"] == "Zeit 000" and answer["hits"][-1]["label"] == f"Zeit {MAX_HITS - 1:03d}"
    exact = search_parameters(rows[:MAX_HITS], "zeit", False, True)
    assert (len(exact["hits"]), exact["truncated"]) == (MAX_HITS, False)


ODD_ROWS = [None, 5, "text", [], {}, {"id": None}, {"id": 3, "text": None, "group": None, "default": None, "value": None},
            {"id": "x", "text": 7, "group": 9, "default": 1, "value": 2, "visible": "yes", "options": "kaputt"},
            {"id": "y", "text": "Zeit", "group": "A ›  › B", "kind": "enum", "options": [None, {"value": 1}, {"text": "t"}, "z"],
             "default": "1", "value": "2"}]


@pytest.mark.parametrize("query", ["", "zeit", "x"])
@pytest.mark.parametrize("only_changed, only_relevant", [(False, True), (True, False), (False, False)])
def test_odd_rows_never_raise(query, only_changed, only_relevant) -> None:
    answer = search_parameters(ODD_ROWS, query, only_changed, only_relevant)
    assert isinstance(answer["hits"], list) and answer["total"] >= len(answer["hits"])
    assert all(isinstance(hit["path"], list) and isinstance(hit["label"], str) and isinstance(hit["std"], str) for hit in answer["hits"])


@pytest.mark.parametrize("rows, query", [([], ""), (None, "a"), ([{}], None), ([{"group": "A"}], 5)])
def test_missing_input_gives_an_empty_answer(rows, query) -> None:
    answer = search_parameters(rows, query, False, True)
    assert answer["hits"] == [] and answer["total"] == 0


def test_an_empty_device_answers_with_the_full_shape() -> None:
    assert search_parameters([], "", False, True) == {"hits": [], "hidden": 0, "total": 0, "truncated": False, "levels": 0,
                                                       "groups": [], "notes": []}


def test_a_row_without_text_is_labelled_by_its_name_then_its_id() -> None:
    rows = [{"id": "I1", "name": "Name1", "text": "  ", "group": "G", "visible": True},
            {"id": "I2", "name": "", "text": None, "group": "G", "visible": True}]
    assert [h["label"] for h in search_parameters(rows, "", False, True)["hits"]] == ["I2", "Name1"]


# --- the route: same accessor and errors as GET /api/devices/{address}/configuration ------------------------------

DEVICE = "e853ca55d7c359e0963e1b093bc4ecef"  # MDT actuator with a stored reading (tests/programming/test_programming.py)
SEARCH = f"/api/devices/{DEVICE}/parameters/search"


@pytest.fixture(scope="module")
def device_client(tmp_path_factory):
    from programming.test_programming import setup
    app, _ = setup(tmp_path_factory.mktemp("parameter-search"))
    with TestClient(app) as test_client:
        yield test_client


def test_the_route_searches_the_rows_of_the_device_with_the_stored_reading(device_client) -> None:
    answer = device_client.get(SEARCH, params={"q": "Channel mode"}).json()
    assert answer["total"] >= 1 and answer["hits"][0]["source"] == "gerät" and answer["hits"][0]["path"][0]
    assert answer["groups"] and answer["notes"] == [] and "changed_total" not in answer


def test_the_route_shows_relevant_parameters_by_default_and_all_on_request(device_client) -> None:
    relevant = device_client.get(SEARCH).json()
    everything = device_client.get(SEARCH, params={"relevant": "false"}).json()
    assert relevant["hidden"] > 0 and everything["hidden"] == 0 and everything["total"] == relevant["total"] + relevant["hidden"]


def test_the_route_reads_the_query_flags(device_client) -> None:
    changed = device_client.get(SEARCH, params={"changed": "true", "relevant": "false"}).json()
    assert changed["hits"] and all(hit["changed"] for hit in changed["hits"])
    assert changed["total"] == sum(group["changed"] for group in changed["groups"])


def test_the_route_follows_the_configuration_draft(device_client) -> None:
    from programming.test_programming import LED
    described = device_client.get(f"/api/devices/{DEVICE}/configuration").json()
    row = next(r for r in described["parameters"] if r["id"] == LED)
    wanted = "192" if row["value"] != "192" else "0"
    params = {"q": row["text"], "relevant": "false"}
    before = next(hit for hit in device_client.get(SEARCH, params=params).json()["hits"] if hit["id"] == LED)
    saved = device_client.put(f"/api/devices/{DEVICE}/configuration", json={"fingerprint": described["fingerprint"], "parameters": {LED: wanted}})
    assert saved.status_code == 200, saved.text
    try:
        led = next(hit for hit in device_client.get(SEARCH, params=params).json()["hits"] if hit["id"] == LED)
        assert (before["source"], led["source"]) == ("gerät", "entwurf")
        assert led["value"] != before["value"] and led["changed"]
    finally:
        assert device_client.delete(f"/api/configuration-draft/{DEVICE}").status_code == 204


def test_the_route_refuses_an_unknown_device_with_a_german_404(device_client) -> None:
    response = device_client.get("/api/devices/" + "0" * 32 + "/parameters/search")
    assert (response.status_code, response.json()["detail"]) == (404, "Gerät nicht gefunden.")


def test_the_route_refuses_a_long_query_with_a_german_text_and_a_bad_flag_with_a_list(device_client) -> None:
    long = device_client.get(SEARCH, params={"q": "a" * (MAX_QUERY + 1)})
    assert long.status_code == 422 and "höchstens 80 Zeichen" in long.json()["detail"]
    assert device_client.get(SEARCH, params={"q": "a" * MAX_QUERY}).status_code == 200
    padded = device_client.get(SEARCH, params={"q": "   Channel    mode   "}).json()
    assert padded == device_client.get(SEARCH, params={"q": "Channel mode"}).json()
    flag =device_client.get(SEARCH, params={"changed": "vielleicht"})
    assert flag.status_code == 422 and isinstance(flag.json()["detail"], list)


def test_whitespace_is_collapsed_before_the_length_check() -> None:
    assert checked_query(" " * (MAX_QUERY + 1)) == ""
    assert checked_query("  a   b  ") == "a b"
    assert checked_query("a " * 40) == "a " * 39 + "a"  # 79 characters once collapsed
    with pytest.raises(ValueError, match="höchstens 80 Zeichen"):
        checked_query("a" * (MAX_QUERY + 1))
    with pytest.raises(ValueError, match="höchstens 80 Zeichen"):
        checked_query(" ".join(["ab"] * 30))  # 89 characters even when collapsed


def test_the_group_check_limits_parts_and_their_length() -> None:
    assert checked_group(["A", " B "]) == ["A", "B"]
    assert checked_group([]) == [] and checked_group(["", "  "]) == []
    with pytest.raises(ValueError, match="höchstens"):
        checked_group(["x"] * (MAX_GROUP_PARTS + 1))
    with pytest.raises(ValueError, match="höchstens"):
        checked_group(["x" * (MAX_PART + 1)])


def test_the_route_filters_by_a_repeated_group_parameter_and_keeps_the_groups(device_client) -> None:
    everything = device_client.get(SEARCH, params={"relevant": "false"}).json()
    light = next(g for g in everything["groups"] if g["path"] == ["Channel selection", "Light channel 1"])
    inside = device_client.get(SEARCH, params={"relevant": "false", "group": light["path_ids"]}).json()
    assert inside["hits"] and all(hit["path_ids"][:2] == light["path_ids"] for hit in inside["hits"])
    assert inside["total"] == light["count"]
    assert inside["groups"] == everything["groups"] and not inside["truncated"] and everything["truncated"]
    text = device_client.get(SEARCH, params={"relevant": "false", "group": ["Channel selection", "Light channel 1"]}).json()
    assert text["hits"] == []


def test_the_route_reaches_a_group_beyond_the_first_200_hits(device_client) -> None:
    everything = device_client.get(SEARCH, params={"relevant": "false"}).json()
    loaded = {tuple(hit["path"][:1]) for hit in everything["hits"]}
    late = next(g for g in everything["groups"] if tuple(g["path"][:1]) not in loaded)
    inside = device_client.get(SEARCH, params={"relevant": "false", "group": late["path_ids"]}).json()
    assert inside["total"] == late["count"] and len(inside["hits"]) == late["count"]


def test_the_route_answers_an_unknown_group_with_no_hits_not_an_error(device_client) -> None:
    response = device_client.get(SEARCH, params={"group": "Gibt es nicht"})
    assert response.status_code == 200 and response.json()["hits"] == [] and response.json()["groups"]


def test_the_route_refuses_a_too_long_group_with_a_german_text(device_client) -> None:
    response = device_client.get(SEARCH, params={"group": ["x"] * (MAX_GROUP_PARTS + 1)})
    assert response.status_code == 422 and "höchstens" in response.json()["detail"]


def test_the_route_refuses_while_a_device_job_runs(device_client) -> None:
    programming = device_client.app.state.programming
    programming.busy = True
    try:
        response = device_client.get(SEARCH)
    finally:
        programming.busy = False
    assert (response.status_code, response.json()["detail"]) == (409, "Ein Geräteauftrag läuft. Bitte anschließend neu laden.")


def test_the_route_does_not_touch_the_bus(device_client) -> None:
    assert device_client.get("/api/status").json()["connected"] is False
    assert device_client.get(SEARCH).status_code == 200
    assert device_client.app.state.programming.busy is False
    assert device_client.get("/api/status").json()["connected"] is False


def test_a_device_without_a_usable_application_gives_a_readable_422(tmp_path: Path) -> None:
    from fixture_data import current_project
    from knxplain.projects.storage import ProjectStore
    from knxplain.web.app import create_app
    project = current_project()
    device_id = next(iter(project["devices"]))
    store = ProjectStore.create(tmp_path / "project.json", project, "Ohne Produktdaten")
    with TestClient(create_app(store=store, gateway_ip=None, draft_path=tmp_path / "draft.json")) as client:
        response = client.get(f"/api/devices/{device_id}/parameters/search")
    assert response.status_code == 422 and isinstance(response.json()["detail"], str) and response.json()["detail"]


# --- the draft: only a draft that still fits the reading is shown, like GET .../configuration ---------------------

STALE_NOTE = "Ein veralteter Konfigurationsentwurf wird nicht angezeigt."


@pytest.fixture
def draft_setup(tmp_path: Path):
    """A ConfigurationDraft over the MDT app (no app, no bus) and the helper that builds a second one from the saved file."""
    from programming.test_programming import LED, setup
    from knxplain.configuration.service import ConfigurationDraft
    from knxplain.projects.model import ProjectModel
    _, store = setup(tmp_path)

    def build() -> ConfigurationDraft:
        return ConfigurationDraft(lambda: ProjectModel(store.data), store.product_directories(), tmp_path / "configuration-draft.json",
                                  profiles_directory=tmp_path / "device-profiles")
    return build, LED, tmp_path / "configuration-draft.json"


def _saved_draft(build, led):
    configuration = build()
    described = configuration.describe(DEVICE)
    row = next(r for r in described["parameters"] if r["id"] == led)
    wanted = "192" if row["value"] != "192" else "0"
    configuration.save(DEVICE, {led: wanted}, described["fingerprint"])
    return configuration, row["text"]


def test_a_draft_that_fits_is_shown_as_entwurf_without_a_note(draft_setup) -> None:
    from knxplain.projects.parameter_search import device_parameter_search
    build, led, _ = draft_setup
    configuration, text = _saved_draft(build, led)
    answer = device_parameter_search(configuration, DEVICE, text, False, False, ())
    assert [hit["source"] for hit in answer["hits"] if hit["id"] == led] == ["entwurf"]
    assert answer["notes"] == []


def test_a_stale_draft_is_not_shown_and_says_so(draft_setup) -> None:
    import json
    from knxplain.projects.parameter_search import device_parameter_search
    build, led, path = draft_setup
    _, text = _saved_draft(build, led)
    stored = json.loads(path.read_text())
    stored["devices"][DEVICE]["fingerprint"] = "0" * 64
    path.write_text(json.dumps(stored))
    answer = device_parameter_search(build(), DEVICE, text, False, False, ())
    assert [hit["source"] for hit in answer["hits"] if hit["id"] == led] == ["gerät"]
    assert answer["notes"] == [STALE_NOTE]


def test_no_draft_means_no_note(draft_setup) -> None:
    from knxplain.projects.parameter_search import device_parameter_search
    build, _, _ = draft_setup
    assert device_parameter_search(build(), DEVICE, "", False, True, ())["notes"] == []


def test_download_options_are_applied_like_the_configuration_view(tmp_path) -> None:
    """The saved download options join the baseline (a field behind the option appears) and the download decision rows leave the list."""
    from configuration.test_download_option_api import CHOICE, setup
    from cross_cutting.test_configuration import LIMIT
    from knxplain.configuration.service import ConfigurationDraft
    from knxplain.projects.model import ProjectModel
    from knxplain.projects.parameter_search import device_parameter_search
    device = "2917dbd20f7b5633ba519ca8077600e1"
    store, path, _, _ = setup(tmp_path)
    configuration = ConfigurationDraft(lambda: ProjectModel(store.data), [tmp_path / "product-data"], path,
                                       profiles_directory=tmp_path / "device-profiles")
    assert LIMIT not in {hit["id"] for hit in device_parameter_search(configuration, device, "", False, True, ())["hits"]}
    configuration.save(device, {}, configuration.describe(device)["fingerprint"], {CHOICE: "1"})
    ids = {hit["id"] for hit in device_parameter_search(configuration, device, "", False, True, ())["hits"]}
    assert LIMIT in ids and CHOICE not in ids
