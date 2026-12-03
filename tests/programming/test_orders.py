"""Jobs per device, derived from drafts and programming reports (plan Auftragsliste, Task 1)."""
from types import SimpleNamespace

import pytest

from knxplain.programming.orders import Change, derive_orders, link_changes

DEVICE = "dev-1"


def config(edits=(), saved_at="2026-11-29T10:05:00+00:00", device=DEVICE):
    return {"device": device, "name": "Schaltaktor", "saved_at": saved_at, "plan": {"edits": list(edits)}}


def report(status, updated_at, *, simulated=False, device=DEVICE, error=None):
    return {"job_id": "a" * 32, "device_id": device, "status": status, "simulated": simulated,
            "success": status in {"completed", "simulation_completed"}, "updated_at": updated_at, "error": error}


def obj(object_id, addresses, device=DEVICE, label="Kanal A Schalten"):
    return SimpleNamespace(id=object_id, device=device, label=label, group_addresses=tuple(addresses))


EDIT = {"id": "p1", "label": "Kanal A › Funktion", "device_value": "0", "default": "2", "requested": "1"}


def test_parameter_change_shows_before_and_after():
    orders = derive_orders([config([EDIT])], {}, [], {DEVICE: "room-1"})
    assert orders[0].changes == (Change("parameter", "Kanal A › Funktion", "0", "1", None),)  # a parameter change has no note
    assert orders[0].space_id == "room-1"


def test_a_draft_of_only_local_fields_is_no_job():
    # A local field (ETS-only text) is saved and never programmed: nothing for the device.
    assert derive_orders([config([{**EDIT, "local": True, "written": False}])], {}, [], {}) == []


def test_a_draft_of_only_fields_without_device_memory_is_no_job():
    # Like the variant of a power supply: saved in the project, never written (decision of the user, 29.11.2026).
    assert derive_orders([config([{**EDIT, "written": False}])], {}, [], {}) == []


def test_a_field_without_device_memory_next_to_a_device_field_is_shown_as_not_written():
    orders = derive_orders([config([{**EDIT, "label": "Variant › Variant", "written": False}, {**EDIT, "id": "p2", "label": "Kanal B › Funktion"}])], {}, [], {})
    assert [(change.label, change.written) for change in orders[0].changes] == [("Variant › Variant", False), ("Kanal B › Funktion", True)]


def test_a_local_field_next_to_a_device_field_is_not_listed():
    orders = derive_orders([config([{**EDIT, "local": True}, {**EDIT, "id": "p2", "label": "Kanal B › Funktion"}])], {}, [], {})
    assert [change.label for change in orders[0].changes] == ["Kanal B › Funktion"]


def test_stale_links_of_a_new_start_are_a_job_that_removes_them():
    orders = derive_orders([{**config([], saved_at=None), "stale_links": [[2, "1/1/9"], [2, "1/1/10"], [5, "3/0/1"]]}], {}, [], {})
    assert orders[0].status == "created"
    assert [(c.kind, c.label, c.before, c.after, c.note) for c in orders[0].changes] == [
        ("link", "Objekt 2", "1/1/9, 1/1/10", "–", "dem neuen Start: alte Verknüpfung im Gerät"),
        ("link", "Objekt 5", "3/0/1", "–", "dem neuen Start: alte Verknüpfung im Gerät")]


def test_a_flag_change_alone_is_still_a_job():
    assert derive_orders([{**config([{**EDIT, "local": True}]), "flag_changes": {"o1": {"write": True}}}], {}, [], {})[0].status == "created"


def test_parameter_without_device_value_shows_the_default():
    orders = derive_orders([config([{**EDIT, "device_value": None}])], {}, [], {})
    assert orders[0].changes[0].before == "2"


def test_link_only_device_is_an_order():
    before = {"o1": obj("o1", ["1/1/6"])}
    after = {"o1": obj("o1", ["1/1/6", "1/1/7"])}
    plans = [{"id": "p-9", "created": "2026-11-29T11:00:00+00:00", "changes": [{"kind": "link", "object_id": "o1", "address": "1/1/7"}]}]
    links = {DEVICE: link_changes(before, after, DEVICE, plans)}
    orders = derive_orders([config([], saved_at=None)], links, [], {}, plans)
    assert orders[0].status == "created"
    assert orders[0].changes == (Change("link", "Kanal A Schalten", "1/1/6", "1/1/6, 1/1/7", "p-9"),)
    assert orders[0].updated_at == "2026-11-29T11:00:00+00:00"


def test_a_link_change_names_its_addresses_and_its_function():
    after = {"o1": obj("o1", ["1/1/6", "1/1/7"])}
    plans = [{"id": "p-9", "kind": "function", "function": {"name": "Küche Licht"}, "descriptions": ["Küche Licht: Schalten auf 1/1/7"],
              "changes": [{"object_id": "o1"}]}]
    [change] = link_changes({"o1": obj("o1", ["1/1/6"])}, after, DEVICE, plans, {"1/1/6": "Licht EG", "1/1/7": "Licht Küche"})
    assert (change.before, change.after) == ("1/1/6 Licht EG", "1/1/6 Licht EG, 1/1/7 Licht Küche")
    assert change.note == "Funktion „Küche Licht“"


def test_a_link_plan_without_function_is_described_by_its_text():
    plans = [{"id": "p-1", "descriptions": ["Taster → Aktor auf 1/1/9"], "changes": [{"object_id": "o1"}]}]
    [change] = link_changes({}, {"o1": obj("o1", ["1/1/9"])}, DEVICE, plans)
    assert change.note == "Taster → Aktor auf 1/1/9"


def test_a_new_object_link_starts_from_nothing():
    changes = link_changes({}, {"o2": obj("o2", ["1/1/8"])}, DEVICE, [])
    assert changes == [Change("link", "Kanal A Schalten", "–", "1/1/8", None)]


def test_other_devices_and_equal_links_are_no_change():
    before = {"o1": obj("o1", ["1/1/6"]), "o3": obj("o3", ["1/1/1"], device="dev-2")}
    after = {"o1": obj("o1", ["1/1/6"]), "o3": obj("o3", ["1/1/2"], device="dev-2")}
    assert link_changes(before, after, DEVICE, []) == []


def test_running_report_wins():
    orders = derive_orders([config([EDIT])], {}, [report("programming", "2026-11-29T10:10:00+00:00")], {})
    assert orders[0].status == "running"


def test_failed_real_job_then_new_save_is_created():
    orders = derive_orders([config([EDIT], saved_at="2026-11-29T10:05:00+00:00")], {},
                           [report("failed_before_write", "2026-11-29T10:00:00+00:00")], {})
    assert orders[0].status == "created"


def test_failed_real_job_is_failed():
    orders = derive_orders([config([EDIT], saved_at="2026-11-29T10:00:00+00:00")], {},
                           [report("failed_before_write", "2026-11-29T10:05:00+00:00", error="Gerät antwortet nicht.")], {})
    assert orders[0].status == "failed"
    assert orders[0].job["detail"] == "Gerät antwortet nicht."


def test_a_new_link_after_an_old_failure_is_created():
    before, after = {"o1": obj("o1", [])}, {"o1": obj("o1", ["1/1/7"])}
    plans = [{"id": "p-9", "created": "2026-11-29T11:00:00+00:00", "changes": [{"object_id": "o1"}]}]
    links = {DEVICE: link_changes(before, after, DEVICE, plans)}
    old = [report("failed_before_write", "2026-11-29T10:00:00+00:00"), report("simulation_completed", "2026-11-29T10:30:00+00:00", simulated=True)]
    order = derive_orders([config([], saved_at=None)], links, old, {}, plans)[0]
    assert order.status == "created"
    assert order.job["checked"] is False


@pytest.mark.parametrize("status", ["interrupted", "delivery_unknown", "local_pending", "device_verified"])
def test_every_open_device_state_can_be_recovered(status):
    orders = derive_orders([], {}, [report(status, "2026-11-29T10:05:00+00:00")], {})
    assert orders[0].status == "failed"
    assert orders[0].job["recover"] is True


def test_simulation_success_is_never_done():
    simulation = report("simulation_completed", "2026-11-29T10:10:00+00:00", simulated=True)
    assert derive_orders([], {}, [simulation], {}) == []
    orders = derive_orders([config([EDIT])], {}, [simulation], {})
    assert orders[0].status == "created"
    assert orders[0].job["checked"] is True


def test_done_needs_real_success():
    orders = derive_orders([], {}, [report("completed", "2026-11-29T10:10:00+00:00")], {DEVICE: None})
    assert orders[0].status == "done"
    assert orders[0].changes == ()


def test_a_done_device_without_draft_keeps_its_project_name():
    orders = derive_orders([], {}, [report("completed", "2026-11-29T10:10:00+00:00")], {}, names={DEVICE: "Schaltaktor Keller"})
    assert orders[0].name == "Schaltaktor Keller"
    assert derive_orders([], {}, [report("completed", "2026-11-29T10:10:00+00:00")], {})[0].name == DEVICE  # no name known: the id


def test_only_the_newest_report_counts():
    reports = [report("completed", "2026-11-29T10:10:00+00:00"), report("failed_before_write", "2026-11-29T09:00:00+00:00")]
    assert derive_orders([], {}, reports, {})[0].status == "done"


def test_orders_are_sorted_by_status_then_time():
    configs = [config([EDIT], saved_at="2026-11-29T09:00:00+00:00", device="a"), config([EDIT], saved_at="2026-11-29T10:00:00+00:00", device="b")]
    reports = [report("completed", "2026-11-29T11:00:00+00:00", device="c"), report("programming", "2026-11-29T08:00:00+00:00", device="d")]
    assert [o.device for o in derive_orders(configs, {}, reports, {})] == ["d", "b", "a", "c"]
