"""Room book and project documents: pure views of the project model, always derived from the current project, as JSON or CSV."""
import io
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from projects.test_app import client  # noqa: F401  (fixture `client` of the project app)
from projects.test_focus import ACTOR, BUTTON, CH1, SWITCH_A, with_function

from knxplain.projects.documents import (address_list, bill_of_materials, build_document, button_list, document_csv, documents, document_rows,
                                         documents_archive, function_list, handover, room_book, terminal_plan, to_csv)
from knxplain.projects.model import ProjectModel

ORIGIN = {"Origin": "http://testserver"}
AS_OF = "2026-11-18T10:00:00+00:00"


@pytest.fixture
def kitchen(model: ProjectModel) -> ProjectModel:
    """Rocker "Wippe 1" and the actuator channel bound to the function "Deckenlicht Küche" in room Küche."""
    planned, _ = with_function(model, {"switch": [SWITCH_A, CH1]}, "Deckenlicht Küche")
    raw = planned.project_data()
    raw["devices"][BUTTON]["name"] = "Taster Küche"
    raw["communication_objects"][SWITCH_A]["text"] = "Wippe 1"
    return ProjectModel(raw)


def kitchen_of(book: dict) -> dict:
    return next(room for room in book["rooms"] if room["name"] == "Küche")


def test_the_room_book_of_the_kitchen_has_devices_functions_and_the_rocker_assignment(kitchen):
    room = kitchen_of(room_book(kitchen, None))
    assert room["path"] == ["Haus", "EG", "Küche"]
    assert {device["name"] for device in room["devices"]} == {"Taster Küche", "Aktor"}
    assert [function["name"] for function in room["functions"]] == ["Deckenlicht Küche"]
    rocker = next(row for row in room["rockers"] if row["object"] == "Wippe 1")
    assert rocker["device"] == "Taster Küche" and rocker["function"] == "Deckenlicht Küche"
    assert rocker["address"] == kitchen.objects[SWITCH_A].group_addresses[0]
    assert "Aktor, Channel" in rocker["targets"]


def test_the_room_book_can_be_limited_to_one_room_or_a_floor(kitchen):
    assert [room["name"] for room in room_book(kitchen, "R-1")["rooms"]] == ["Küche"]
    assert [room["name"] for room in room_book(kitchen, "F-1")["rooms"]] == ["Bad", "Küche"]
    assert [room["name"] for room in room_book(kitchen, None)["rooms"]] == ["Bad", "Küche"]
    assert room_book(kitchen, "R-2")["rooms"][0]["devices"] == []
    with pytest.raises(ValueError, match="Raum oder Bereich nicht gefunden"):
        room_book(kitchen, "R-9")



def test_the_bill_of_materials_counts_devices_by_product(kitchen):
    rows = bill_of_materials(kitchen)
    assert sum(row["count"] for row in rows) == 2
    assert all(set(row) == {"manufacturer", "hardware", "order_number", "count", "devices"} for row in rows)
    raw = kitchen.project_data()
    raw["devices"][ACTOR]["hardware_name"] = raw["devices"][BUTTON]["hardware_name"]
    raw["devices"][ACTOR]["order_number"] = raw["devices"][BUTTON]["order_number"]
    raw["devices"][ACTOR]["manufacturer_name"] = raw["devices"][BUTTON]["manufacturer_name"]
    merged = bill_of_materials(ProjectModel(raw))
    assert len(merged) == 1 and merged[0]["count"] == 2 and "Aktor" in merged[0]["devices"] and "Taster Küche" in merged[0]["devices"]


def test_the_terminal_plan_lists_the_objects_of_the_actuators_with_room_and_addresses(kitchen):
    rows = terminal_plan(kitchen)
    assert {row["device"] for row in rows} == {"Aktor"} and all(row["room"] == "EG › Küche" for row in rows)
    first = next(row for row in rows if row["object_number"] == 1)
    assert first["address"] == "1.1.1" and kitchen.objects[CH1].group_addresses[0] in first["group_addresses"]
    assert [row["object_number"] for row in rows] == sorted(row["object_number"] for row in rows)


def test_the_address_list_names_function_senders_and_receivers(kitchen):
    rows = {row["address"]: row for row in address_list(kitchen)}
    ga = next(iter(kitchen.project_data()["function_units"].values()))["roles"]["switch"]["address"]
    assert rows[ga]["function"] == "Deckenlicht Küche" and "Taster Küche, Wippe 1" in rows[ga]["senders"] and "Aktor, Channel" in rows[ga]["receivers"]
    assert rows["1/1/7"]["senders"] == "" and rows["9/9/9"]["function"] == ""
    assert list(rows) == sorted(rows, key=lambda a: tuple(int(p) for p in a.split("/")))


@pytest.mark.parametrize("name", sorted(documents()))
def test_every_document_carries_the_time_of_the_project_file_and_the_project_version(kitchen, name):
    document = build_document(name, kitchen, as_of=AS_OF, version="Änderung 7", project_name="Testhaus", space_id=None)
    assert document["name"] == name and document["as_of"] == AS_OF and document["project_version"] == "Änderung 7" and document["project_name"] == "Testhaus"
    assert document["title"]


def test_the_csv_masks_the_delimiter_quotes_newlines_and_formulas():
    rows = [{"a": "x;y", "b": 'sagt "hi"', "c": "zwei\nZeilen"}, {"a": "=1+1", "b": "+49", "c": "-5"}, {"a": "@SUM(A1)", "b": "\t=x", "c": "-abc"}, {"a": "12,5", "b": 3, "c": None}]
    csv = to_csv(rows, ["a", "b", "c"], {"a": "Spalte A", "b": "B", "c": "C"})
    lines = csv.split("\r\n")
    assert lines[0] == "Spalte A;B;C"
    assert csv.startswith('Spalte A;B;C\r\n"x;y";"sagt ""hi""";"zwei\nZeilen"\r\n')
    assert "'=1+1;'+49;-5" in csv  # a number keeps its sign, a phone number style plus is text and is defused
    assert "'@SUM(A1);'\t=x;'-abc\r\n" in csv
    assert csv.endswith("12,5;3;\r\n")


def test_the_csv_without_labels_uses_the_keys_and_never_raises():
    assert to_csv([], ["a", "b"]) == "a;b\r\n"
    assert to_csv([{"a": 1}], ["a", "b"]) == "a;b\r\n1;\r\n"
    assert to_csv([{"a": ["x", "y"]}], ["a"]) == "a\r\nx, y\r\n"


def test_the_room_book_has_flat_rows_for_the_csv(kitchen):
    document = build_document("room-book", kitchen, as_of=AS_OF, version="v", project_name="p", space_id="R-1")
    rows, columns = document_rows(document)
    assert {row["kind"] for row in rows} == {"Gerät", "Funktion", "Wippe"} and all(row["room"] == "Haus › EG › Küche" for row in rows)
    assert [column["key"] for column in columns][:3] == ["room", "kind", "name"]


# --- routes ---------------------------------------------------------------------------------------------------------------

def test_the_time_of_the_document_is_the_change_time_of_the_project_file(client: TestClient, tmp_path: Path):  # noqa: F811
    stamp = datetime(2026, 11, 10, 8, 30, 15, tzinfo=timezone.utc).timestamp()
    os.utime(tmp_path / "project.json", (stamp, stamp))
    body = client.get("/api/documents/address-list", headers=ORIGIN).json()
    assert body["as_of"] == "2026-11-10T08:30:15+00:00" and body["project_name"] == "Testhaus" and body["project_version"].startswith("Änderung ")


@pytest.mark.parametrize("name", ["bill-of-materials", "terminal-plan", "address-list"])
def test_the_json_of_each_table_document_has_columns_and_rows(client: TestClient, name):  # noqa: F811
    body = client.get(f"/api/documents/{name}", headers=ORIGIN).json()
    assert body["rows"] and body["columns"] and {"key", "label"} <= set(body["columns"][0])


def test_the_room_book_json_lists_all_rooms_and_filters_by_space(client: TestClient):  # noqa: F811
    book = client.get("/api/documents/room-book", headers=ORIGIN).json()
    assert [room["name"] for room in book["rooms"]] == ["Bad", "Küche"]
    assert client.get("/api/documents/room-book", params={"space": "R-1"}, headers=ORIGIN).json()["rooms"][0]["name"] == "Küche"


def test_the_csv_download_has_a_header_a_file_name_and_the_excel_byte_order_mark(client: TestClient):  # noqa: F811
    response = client.get("/api/documents/address-list", params={"format": "csv"}, headers=ORIGIN)
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert 'filename="knxplain-adressliste.csv"' in response.headers["content-disposition"]
    assert response.content.startswith("﻿".encode()) and response.content.decode("utf-8-sig").startswith("Gruppenadresse;Name;")
    flat = client.get("/api/documents/room-book", params={"format": "csv", "space": "R-1"}, headers=ORIGIN)
    assert flat.content.decode("utf-8-sig").startswith("Raum;Art;Name;")


@pytest.mark.parametrize("path, params, status", [("/api/documents/nope", {}, 404), ("/api/documents/address-list", {"format": "pdf"}, 422),
                                                   ("/api/documents/room-book", {"space": "R-9"}, 422), ("/api/documents/room-book", {"space": "x" * 201}, 422)])
def test_unknown_documents_formats_and_rooms_are_refused_with_a_text(client: TestClient, path, params, status):  # noqa: F811
    response = client.get(path, params=params, headers=ORIGIN)
    assert response.status_code == status and isinstance(response.json()["detail"], str)


# --- D4: function list, button list ---------------------------------------------------------------------------------

def test_the_function_list_has_one_row_per_function_and_marks_unbound(kitchen):
    from knxplain.projects.functions import plan_function
    plan = plan_function(kitchen, template_id="switch", name="Spiegel", room_id="R-2", unbound=True)
    rows = function_list(kitchen.with_changes(list(plan.changes)))
    assert [row["function"] for row in rows] == ["Deckenlicht Küche", "Spiegel"]
    light, mirror = rows
    assert (light["kind"], light["room"], light["trade"]) == ("Licht schalten", "Haus › EG › Küche", "1 · Beleuchtung")
    assert light["addresses"].startswith("Schalten: 1/0/") and light["devices"] == "Aktor; Taster Küche"
    assert mirror["devices"] == "ohne Geräte" and mirror["room"] == "Haus › EG › Bad"


def test_the_button_list_has_the_sending_objects_of_non_actuators_only(kitchen):
    rows = button_list(kitchen)
    assert rows and all(row["device"] == "Taster Küche" for row in rows)
    rocker = next(row for row in rows if row["button"] == "Wippe 1")
    assert rocker["function"] == "Deckenlicht Küche" and rocker["room"] == "EG › Küche"  # the location as in the terminal plan
    channels = {(row["device"], row["object_number"]) for row in terminal_plan(kitchen)}
    assert not channels & {(row["device"], row["object_number"]) for row in rows}


@pytest.mark.parametrize(("name", "header"), [("function-list", "Funktion;Art;Raum;Gewerk;Gruppenadressen;Geräte"),
                                              ("button-list", "Gerät;Adresse;Raum;Objekt;Taste oder Wippe;Funktion;Gruppenadressen")])
def test_new_documents_build_and_render_as_csv(kitchen, name, header):
    document = build_document(name, kitchen, as_of=AS_OF, version="Änderung 1", project_name="Haus")
    rows, columns = document_rows(document)
    csv = to_csv(rows, [c["key"] for c in columns], {c["key"]: c["label"] for c in columns})
    assert csv.splitlines()[0] == header and len(csv.splitlines()) == len(rows) + 1


def test_handover_lists_every_device_with_the_given_facts(kitchen):
    facts = {BUTTON: {"reading": "2026-11-20T08:15:00+00:00", "plans": 2, "configuration_draft": True}}
    rows = {row["device"]: row for row in handover(kitchen, facts)}
    assert set(rows) == {"Aktor", "Taster Küche"}
    button = rows["Taster Küche"]
    assert (button["reading"], button["plans"], button["configuration_draft"]) == ("2026-11-20", 2, "ja")
    assert button["room"] == "Haus › EG › Küche" and button["serial"] == "fehlt"
    assert (rows["Aktor"]["reading"], rows["Aktor"]["plans"], rows["Aktor"]["configuration_draft"]) == ("keine", 0, "nein")


def test_handover_without_facts_says_unknown(kitchen):
    row = handover(kitchen)[0]
    assert (row["reading"], row["plans"], row["configuration_draft"]) == ("unbekannt", 0, "unbekannt")


def test_the_archive_has_every_document_and_the_stand(kitchen):
    import io
    import zipfile
    head = {"as_of": AS_OF, "version": "Änderung 3", "project_name": "Haus am See"}
    archive = zipfile.ZipFile(io.BytesIO(documents_archive(kitchen, **head, facts={})))
    names = archive.namelist()
    assert names == [f"knxplain-{documents()[name]['file']}.csv" for name in documents()] + ["stand.txt"]
    for name in documents():
        single = document_csv(build_document(name, kitchen, **head, facts={}))
        assert archive.read(f"knxplain-{documents()[name]['file']}.csv") == single
    stand = archive.read("stand.txt").decode("utf-8")
    assert "Haus am See" in stand and "Änderung 3" in stand and AS_OF in stand
    assert documents_archive(kitchen, **head, facts={}) == documents_archive(kitchen, **head, facts={})  # reproducible


def test_a_formula_in_a_name_is_escaped_inside_the_archive(kitchen):
    import io
    import zipfile
    raw = kitchen.project_data()
    raw["devices"][BUTTON]["name"] = "=HYPERLINK(\"x\")"
    archive = zipfile.ZipFile(io.BytesIO(documents_archive(ProjectModel(raw), as_of=AS_OF, version="1", project_name="Haus", facts={})))
    text = archive.read("knxplain-tasterliste.csv").decode("utf-8-sig")
    assert "'=HYPERLINK" in text and "\n=HYPERLINK" not in text


def test_the_documents_keep_the_agreed_order():
    assert list(documents()) == ["room-book", "function-list", "button-list", "terminal-plan", "address-list", "bill-of-materials", "handover"]


def test_the_documents_follow_the_language_of_knxplain(kitchen):
    from knxplain.i18n import set_language
    head = {"as_of": AS_OF, "version": "1", "project_name": "Haus"}
    set_language("en")
    english = build_document("handover", kitchen, **head)
    stand = zipfile.ZipFile(io.BytesIO(documents_archive(kitchen, **head))).read("stand.txt").decode("utf-8")
    set_language("de")
    german = build_document("handover", kitchen, **head)
    assert (english["title"], german["title"]) == ("Handover report", "Übergabeprotokoll")
    assert english["columns"][1]["label"] == "Device address" and german["columns"][1]["label"] == "Adresse"
    assert english["rows"][0]["reading"] == "unknown" and german["rows"][0]["reading"] == "unbekannt"
    assert stand.startswith("Project: Haus\r\nProject version: 1\r\n")
