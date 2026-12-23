"""The load plan of a first programming: the product procedure bound to the tables of the project image.

The device is Unloaded, so nothing of it is read. The parameter segment and the tables come from the project image
(`build_project_image(..., tables=...)`); the allocation sizes and the memory writes come from the shared binding of
`downloads/resources.bind_load_plan`. This module adds no table encoder and no second binding.
"""
from __future__ import annotations

import copy
import hashlib

from knxplain.downloads.absolute import bind_absolute_transfers
from knxplain.downloads.mask_features import table_storage
from knxplain.downloads.resources import TABLES, _table_resource, bind_load_plan
from knxplain.products.application import Application

# Image key of the table bytes (`build_project_image(..., tables=...)`) per load state machine of the table.
_TABLE_KEYS = {1: "address_hex", 2: "association_hex", 3: "objects_hex"}


def first_programming_plan(app: Application, image: dict) -> dict:
    """Bound load plan of a new device. `executable` is True only when neither the plan nor the image has a blocker.

    Table segments (load state machines 1, 2, 3) take size and bytes of `image["tables"]`; the parameter segment
    keeps its own. The size 2 of a table allocation in the product is a header: the binding expands it to the real
    table length (resources.py `table_extent`). A load state machine without segment and data is only unloaded. The
    image is never changed.
    """
    image = _without_unload_only_loads(image)
    resources = _resources(app, image)
    plan = bind_absolute_transfers(app, image, bind_load_plan(app, image, resources))  # the pipeline of image.py
    plan["blockers"] = plan["blockers"] + [b for b in copy.deepcopy(image["blockers"]) if b not in plan["blockers"]]
    plan["resource_binding_complete"] = not plan["blockers"]
    plan["executable"] = not plan["blockers"]
    return plan


def first_programming_contract(app: Application, image: dict) -> dict:
    """Profile contract of a first programming. A read-only comparison the mask does not list (GVS: PID 66 of the
    application object) is described by the device at runtime, as the ETS does. A written property never is."""
    from knxplain.downloads.runtime import profile_contract
    return profile_contract(app, image, runtime_compares=True)


def _resources(app: Application, image: dict) -> dict:
    """The resource record of `bind_load_plan`, made from the project image instead of a device reading."""
    segments = copy.deepcopy([s for s in image["segments"] if s.get("kind") == "relative"])
    records, blockers = [], []
    tables = image.get("tables")
    if table_storage(app) != "relative":
        blockers.append({"code": "first_programming_table_storage_unsupported"})
    elif tables is None:
        blockers.append({"code": "first_programming_tables_missing"})
    else:
        for index in TABLES:
            name = _table_resource(app, index)
            if name is None:
                blockers.append({"code": "table_resource_mapping_unverified", "object_index": index})
                continue
            raw = bytes.fromhex(tables[_TABLE_KEYS[index]])
            segment = {"id": f"knxplain-table-{index}", "kind": "relative", "object_index": index, "offset": 0,
                       "size": len(raw), "data_hex": raw.hex(), "sha256": hashlib.sha256(raw).hexdigest()}
            segments.append(segment)
            records.append({"resource": name, "object_index": index, "segment_id": segment["id"],
                            "size": segment["size"], "source": "project_tables"})
    return {"version": 1, "relative_segments": segments, "properties": [], "tables": records,
            "blockers": blockers, "written": False}


# What the product procedure may say about a load state machine that ETS only unloads in a first programming.
_UNLOAD_ONLY_NAMES = {"LdCtrlUnload", "LdCtrlLoad", "LdCtrlLoadCompleted", "LdCtrlWriteProp"}
_PROGRAM_IDENTITY = "13"


def _without_unload_only_loads(image: dict) -> dict:
    """Copy of the image whose load plan only unloads a load state machine that has no segment and no data.

    ETS (`gvs_new_device.xml`) sends Unload to the second program (LSM 5) and nothing else: no load, no PID 13
    write, no completion. The product procedure names all of them, with an empty program identity. The rule stays
    here: the shared compiler, restore, partial and difference plans keep the procedure as the product has it.
    Hypothesis, see docs/developer/programming/first-programming.md: it holds for every device with such a machine.
    """
    plan = copy.deepcopy(image["load_plan"])
    unload_only = _unload_only(plan["operations"])
    dropped = {op["index"] for op in plan["operations"] if _is_unload_only_step(op, unload_only)}
    if dropped:
        _drop(plan, dropped)
    return {**image, "load_plan": plan}


def _reference(op: dict) -> str | None:
    return op["attributes"].get("LsmIdx", op["attributes"].get("ObjIdx"))


def _unload_only(operations: list[dict]) -> set[str]:
    """Load state machines that the procedure loads but gives no segment and no data."""
    names: dict[str, set[str]] = {}
    for op in operations:
        if _reference(op) is not None:
            names.setdefault(_reference(op), set()).add(op["operation"])
    loaded = {ref for ref, found in names.items() if "LdCtrlLoad" in found}
    plain = {ref for ref in loaded if names[ref] <= _UNLOAD_ONLY_NAMES}
    return {ref for ref in plain if all(op["attributes"].get("PropId") == _PROGRAM_IDENTITY for op in operations
                                        if _reference(op) == ref and op["operation"] == "LdCtrlWriteProp")}


def _is_unload_only_step(op: dict, unload_only: set[str]) -> bool:
    """Load, completion and program identity of such a machine; its Unload stays."""
    return _reference(op) in unload_only and op["operation"] != "LdCtrlUnload"


def _drop(plan: dict, dropped: set[int]) -> None:
    """Remove operations and number the rest again: the engine demands indices 0..n-1, blockers name an index."""
    new = {}
    for op in plan["operations"]:
        if op["index"] not in dropped:
            new[op["index"]] = len(new)
    plan["operations"] = [dict(op, index=new[op["index"]]) for op in plan["operations"] if op["index"] in new]
    plan["blockers"] = [dict(b, index=new[b["index"]]) if "index" in b else b
                        for b in plan["blockers"] if b.get("index") in new or "index" not in b]
