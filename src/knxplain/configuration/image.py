"""Evidence inventory and deterministic OFFLINE image candidates. No KNX writes.

A valid candidate proves byte preservation and scalar encoding, never a working
load procedure. Product defaults are not a substitute for captured device bytes.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from xml.etree import ElementTree

from xknx.telegram import IndividualAddress
from xknx.profile.const import PropertyDataType

from knxplain.i18n import t
from knxplain.products.application import Application, _child, _children, _local_name, is_secure_enabled
from knxplain.devices.table_data import RawTables
from knxplain.configuration.table_formats import pl_group_responders
from knxplain.configuration.table_formats.base import dynamic_management
from knxplain.configuration.communication_capture import device_located
from knxplain.configuration.decoding import decode_snapshot
from knxplain.products.parameters import validate_parameters
from knxplain.configuration.layout import validate_segment_crc
from knxplain.devices.masks.system7.layout import validate_mcb_table, table_layout_conflicts
from knxplain.downloads.plan import compile_load_plan, manufacturer_background
from knxplain.downloads.resources import build_resources, bind_load_plan
from knxplain.downloads.absolute import bind_absolute_transfers
from knxplain.downloads.tasks import bind_task_events
from knxplain.configuration.legacy_image import build_legacy_parameter_image
from knxplain.configuration.project_policy import project_policy, decode_source
from knxplain.configuration.crc import crc16_ccitt_false

IMAGE_VERSION = 11


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _validate_overlaps(segments, tables, supplemental):
    ranges = [
        (s["address"], bytes.fromhex(s["data_hex"])) for s in segments + supplemental if s.get('kind') != 'relative'
    ]
    relative = [s for s in segments if s.get('kind')=='relative']
    for i, s in enumerate(relative):
        for other in relative[i+1:]:
            if s['object_index'] != other['object_index']:continue
            a,b=s.get('offset',0),other.get('offset',0)
            _check(a+s['size']<=b or b+other['size']<=a, t("Relative memory regions of the same object overlap."))
    if tables is not None and tables.get("layout") == "memory":
        ranges += [(tables[k + "_location"], bytes.fromhex(tables[k + "_hex"])) for k in ("address", "association")]
    for i, (start, raw) in enumerate(ranges):
        for other_start, other in ranges[i + 1:]:
            low, high = max(start, other_start), min(start + len(raw), other_start + len(other))
            _check(low >= high or raw[low - start:high - start] == other[low - other_start:high - other_start],
                   t("Overlapping memory and table regions contain contradictory bytes."))


def _candidate_mcb(app, snapshot, segments):
    proof = snapshot.get("layout_validation", {})
    if proof.get("mode") != "mcb_crc16":
        return None
    record = copy.deepcopy(proof["mcb_before"])
    bindings = validate_mcb_table(app, snapshot["application_object"], record)
    data = bytearray.fromhex(record["data_hex"])
    for s in segments:
        entry = bindings[s["id"]]
        offset = (entry["mcb_index"] - 1) * 8 + 6
        data[offset:offset + 2] = crc16_ccitt_false(bytes.fromhex(s["data_hex"])).to_bytes(2, "big")
    record.update(data_hex=data.hex(), sha256=hashlib.sha256(data).hexdigest())
    updated = validate_mcb_table(app, snapshot["application_object"], record)
    for s in segments:
        validate_segment_crc(bytes.fromhex(s["data_hex"]), updated[s["id"]])
    return record


def _covered(audit, kind, start, size, *, index=None, pid=None):
    ranges = []
    for r in audit:
        if kind == "memory" and r.get("type") in {"MemoryRead", "MemoryExtendedRead"}:
            ranges.append((r["address"], r["address"] + r["count"]))
        elif (
            kind == "property"
            and r.get("type") == "PropertyValueRead"
            and r.get("object_index") == index
            and r.get("property_id") == pid
        ):
            ranges.append((r.get("start_index", 0), r.get("start_index", 0) + r.get("count", 0)))
    cursor = start
    for low, high in sorted(ranges):
        if low <= cursor:
            cursor = max(cursor, high)
    return cursor >= start + size


_SYSTEM_B_TABLES = {'GroupAddressTable': (1, 23), 'GroupAssociationTable': (2, 23), 'GroupObjectTable': (3, 23)}


def _table_targets(app, snapshot) -> dict[str, tuple[int, int]]:
    """(object index, PID) of each property table: System B uses objects 1 to 3; System 300 the device objects its
    capture resolved by object type, which must be the object types and PIDs of the mask resources."""
    from knxplain.downloads.mask_features import property_table_location
    records = snapshot.get('table_properties')
    if records is None or app is None:
        return dict(_SYSTEM_B_TABLES)
    expected = [(name, *(property_table_location(app, name) or (None, None))) for name in _SYSTEM_B_TABLES]
    indexes = [r.get('object_index') for r in records]
    _check([(r.get('resource'), r.get('object_type'), r.get('property_id')) for r in records] == expected
           and all(type(i) is int and 0 <= i <= 255 for i in indexes) and len(set(indexes)) == len(indexes),
           t("A table object of the reading does not match the mask resource."))
    return {r['resource']: (r['object_index'], r['property_id']) for r in records}


def _tables(snapshot, app=None):
    """Recheck table shape, own address, links and read coverage independently.

    Return an explicit missing status for old snapshots without tables. Malformed
    present tables must fail rather than quietly becoming an inventory gap.
    """
    record = snapshot.get("tables")
    if record is None:
        return {"status": "missing"}
    layout = record.get("layout")
    _check(layout in {"memory", "property", "property_compact"}, t("Unknown table format."))
    address, association = (bytes.fromhex(record[k]) for k in ("address_hex", "association_hex"))
    if layout == "memory":
        _check(bool(address) and address[0] >= 1 and len(address) == 1 + 2 * address[0]
               and bool(association) and len(association) == 1 + 2 * association[0], t("Incomplete memory tables."))
        for name, raw in (("address", address), ("association", association)):
            location = record.get(name + "_location")
            _check(
                type(location) is int
                and 0 <= location < 65536
                and location + len(raw) <= 65536
                and _covered(snapshot["audit"], "memory", location, len(raw)),
                t("Table bytes are not covered by read requests."),
            )
    else:
        width = 4 if layout == "property" else 2
        _check(len(address) % 2 == 0 and len(association) % width == 0, t("Incomplete property tables."))
        targets = _table_targets(app, snapshot)
        for name, raw, size in (("GroupAddressTable", address, 2), ("GroupAssociationTable", association, width)):
            index, pid = targets[name]
            _check(_covered(snapshot["audit"], "property", 1, len(raw) // size, index=index, pid=pid),
                   t("Table properties are not covered by read requests."))
    pl = layout == "memory" and app is not None and pl_group_responders(app)
    raw_tables = RawTables(
        layout, address, association, record.get("address_location"), record.get("association_location"), pl
    )
    image = raw_tables.image()
    if layout == "memory":
        _check(
            image.own_address == IndividualAddress(snapshot["address"]).raw,
            t("The tables contain a different device address."),
        )
    links = sorted([number, group] for number, group in raw_tables.decode().links)
    _check(record.get("links") == links, t("Decoded table links contradict the raw bytes."))
    image.links()
    allocations = []
    seen = set()
    for s in snapshot.get("table_segments", []):
        index = s.get("object_index")
        _check(
            layout == "memory" and index in {1, 2} and index not in seen, t("Invalid or duplicate table memory block.")
        )
        seen.add(index)
        if s.get('extent_source') == 'product_code_segment':
            allocations.append(_product_code_segment(app, snapshot, s, record))
            continue
        if s.get('extent_source') == 'device_pointer':
            allocations.append(_device_pointer_segment(app, snapshot, s, record))
            continue
        if s.get('extent_source') == 'product_eeprom':
            from knxplain.devices.masks.system7.table_capture import product_table_extents
            expected = product_table_extents(app, record, snapshot['segments']) if app is not None else []
            matches = [e for e in expected if e['object_index'] == index]
            _check(len(matches) == 1 and all(s.get(k) == v for k, v in matches[0].items()),
                   t("The product region of the table block is not clearly covered."))
            raw = bytes.fromhex(s['data_hex'])
            reference = bytes.fromhex(s.get('reference_before_hex', ''))
            active = address if index == 1 else association
            _check(len(raw) == s['size'] and raw.startswith(active)
                   and s.get('active_after_hex') == active.hex()
                   and len(reference) in {2, 4} and int.from_bytes(reference, 'big') == s['address']
                   and s.get('reference_after_hex') == reference.hex()
                   and hashlib.sha256(raw).hexdigest() == s['sha256']
                   and _covered(snapshot['audit'], 'memory', s['address'], s['size'])
                   and sum(r.get('type') == 'MemoryRead' and r.get('address') == s['address']
                           for r in snapshot['audit']) >= 2
                   and sum(r.get('count', 0) for r in snapshot['audit'] if r.get('type') == 'PropertyValueRead'
                           and r.get('object_index') == index and r.get('property_id') == 7
                           and r.get('start_index') == 1) >= 2,
                   t("The table region or repeated reference is not covered by read data."))
            allocations.append({'object_index': index, 'address': s['address'], 'bytes': len(raw),
                                'active_bytes': len(active), 'extent_source': 'product_eeprom',
                                'crc_verified': False})
            continue
        metadata = next(
            (
                p["before"]
                for p in snapshot.get("load_properties", [])
                if p["before"]["object_reference"] == index and p["before"]["property_id"] == 27
            ),
            None,
        )
        _check(metadata is not None and metadata.get("data_type") == 24 and metadata.get("count") == 1,
               t("The MCB of a table memory block is missing."))
        mcb = bytes.fromhex(metadata["data_hex"])
        raw = bytes.fromhex(s["data_hex"])
        name, active = ("address", address) if index == 1 else ("association", association)
        _check(
            len(mcb) == 8
            and mcb[4] == 0
            and s.get("size") == int.from_bytes(mcb[:4], "big")
            and s.get("address") == record[name + "_location"]
            and raw.startswith(active)
            and hashlib.sha256(raw).hexdigest() == s["sha256"]
            and _covered(snapshot["audit"], "memory", s["address"], s["size"]),
            t("The table memory block is not fully covered."),
        )
        validate_segment_crc(raw, {"size":s["size"], "crc16":int.from_bytes(mcb[6:], "big")})
        allocations.append({"object_index":index, "address":s["address"], "bytes":len(raw), "active_bytes":len(active)})
    return {
        "status": "captured",
        "layout": layout,
        "address_bytes": len(address),
        "association_bytes": len(association),
        "allocations": allocations,
    }


_EXTENT_KEYS = ('object_index', 'code_segment', 'address', 'size')


def _product_code_segment(app, snapshot, segment, record):
    """A table code segment of the full capture: exactly the product extent, read whole, holding the active
    tables at their recorded locations (configuration/communication_capture.py)."""
    from knxplain.configuration.communication_capture import table_extents
    expected = table_extents(app, {'segments': snapshot['segments']}) if app is not None else []
    _check(any(all(segment.get(k) == e[k] for k in _EXTENT_KEYS) for e in expected),
           t("The table block does not match the code segment of the product file."))
    return _table_block(snapshot, segment, record, 'product_code_segment')


def _device_pointer_segment(app, snapshot, segment, record):
    """A table extent located by the device under dynamic table management: it must follow from the recorded
    table locations within the bounds of the relocation rule, and byte 0x111 must agree with them."""
    from knxplain.configuration.communication_capture import DEVICE_POINTER, dynamic_extents, pointer_error
    _check(app is not None and dynamic_management(app), t("Device pointer table blocks require dynamic management."))
    expected = dynamic_extents(app, record, snapshot['segments'])
    _check(any(all(segment.get(k) == e[k] for k in _EXTENT_KEYS) for e in expected),
           t("The table block does not match the location given by the device pointer."))
    error = pointer_error(app, snapshot)
    _check(error is None, error)
    return _table_block(snapshot, segment, record, DEVICE_POINTER)


def _table_block(snapshot, segment, record, source):
    raw = bytes.fromhex(segment['data_hex'])
    start = segment['address']
    _check(len(raw) == segment['size'] and hashlib.sha256(raw).hexdigest() == segment['sha256']
           and _covered(snapshot['audit'], 'memory', start, segment['size']),
           t("The table block is not covered by read data."))
    active = 0
    for name in ('address', 'association'):
        location, table = record[name + '_location'], bytes.fromhex(record[name + '_hex'])
        if start <= location < start + len(raw):
            _check(raw[location - start:location - start + len(table)] == table,
                   t("The table block does not contain the tables read."))
            active += len(table)
    return {'object_index': segment['object_index'], 'address': start, 'bytes': len(raw), 'active_bytes': active,
            'extent_source': source}


def _procedure_segments(app, snapshot):
    """Memory captured for the mask Load procedure: exactly the ranges the mask file names, read whole.
    Readings without the section (older captures, product procedures) contribute nothing."""
    from knxplain.configuration.communication_capture import PROCEDURE_SOURCE, procedure_segment_id
    from knxplain.downloads.mask_features import procedure_image_ranges
    records = snapshot.get('procedure_segments')
    if not records:
        return []
    _check([(s.get('address'), s.get('size')) for s in records] == procedure_image_ranges(app, snapshot),
           t("The regions of the mask procedure do not match the mask file."))
    for s in records:
        raw = bytes.fromhex(s['data_hex'])
        _check(s.get('source') == PROCEDURE_SOURCE and s.get('kind') == 'absolute'
               and s.get('id') == procedure_segment_id(s['address']) and len(raw) == s['size']
               and hashlib.sha256(raw).hexdigest() == s['sha256']
               and _covered(snapshot['audit'], 'memory', s['address'], s['size']),
               t("The memory of the mask procedure is not covered by read data."))
    return copy.deepcopy(records)


def _group_objects(snapshot, app):
    """System B keeps the object table in object 3 PID 23, System 300 in object type 9 PID 51; memory formats keep
    it in the ComObjectTable code segment, checked as a region of the inventory."""
    from knxplain.downloads.mask_features import table_storage
    if table_storage(app) not in {"relative", "property"}:
        return {"status": "in_code_segment"}
    record = snapshot.get("group_object_table")
    if record is None:
        return {"status": "missing"}
    raw = bytes.fromhex(record.get("data_hex", ""))
    count = record.get("count")
    index, pid = _table_targets(app, snapshot)["GroupObjectTable"]
    _check(
        record.get("object_index") == index
        and record.get("property_id") == pid
        and type(count) is int
        and 0 <= count <= 4095
        and (count > 0 and len(raw) > 0 and len(raw) % count == 0 or count == 0 and not raw)
        and hashlib.sha256(raw).hexdigest() == record.get("sha256")
        and _covered(snapshot["audit"], "property", 1, count, index=index, pid=pid),
        t("The group object table is not fully covered."),
    )
    return {"status": "captured", "bytes": len(raw)}


def _load_properties(app, snapshot):
    required = {
        (int(e.get("ObjIdx")), int(e.get("PropId")))
        for e in app.program.iter()
        if _local_name(e.tag) == "LdCtrlLoadImageProp" and e.get("ObjIdx") is not None and e.get("PropId") is not None
    }
    captures = {}
    audit = snapshot["audit"]
    memory_positions = [i for i, r in enumerate(audit) if r.get("type") in {"MemoryRead", "MemoryExtendedRead"}]
    for capture in snapshot.get("load_properties", []):
        before, after = capture["before"], capture["after"]
        from knxplain.downloads.evidence import require_object_resolution
        require_object_resolution(app, snapshot, before)
        key, read = (before["object_reference"], before["property_id"]), (before["object_index"], before["property_id"])
        _check(
            key in required and key not in captures and before == after, t("Load metadata is not unique or not stable.")
        )
        raw = bytes.fromhex(before["data_hex"])
        count = before["count"]
        try:
            element_size = PropertyDataType(before.get("data_type")).size
        except (ValueError, TypeError):
            element_size = None
        _check(
            type(count) is int
            and 0 <= count <= 4095
            and (count > 0 and len(raw) > 0 and len(raw) % count == 0 or count == 0 and not raw)
            and element_size is not None
            and len(raw) == element_size * count
            and hashlib.sha256(raw).hexdigest() == before["sha256"],
            t("Load metadata is incomplete."),
        )
        positions = [i for i, r in enumerate(audit) if r.get("type") == "PropertyDescriptionRead"
                     and (r.get("object_index"), r.get("property_id")) == read]
        _check(
            len(positions) >= 2
            and (
                not memory_positions or positions[0] < min(memory_positions) and max(memory_positions) < positions[-1]
            ),
            t("Load metadata was not queried before and after the memory regions."),
        )
        for requests in (audit[positions[0]:positions[-1]], audit[positions[-1]:]):
            _check(_covered(requests, "property", 1, count, index=read[0], pid=read[1]),
                   t("Load metadata is not covered by complete read requests."))
        captures[key] = before
    proof = snapshot.get("layout_validation", {})
    if proof.get("mode") == "mcb_crc16":
        captures.setdefault((snapshot["application_object"], 27), proof["mcb_before"])
    return [{"object_index": index, "property_id": pid, "status": "captured" if (index, pid) in captures else "missing"}
            for index, pid in sorted(required)]


def _calculation_effects(app):
    """Conservative declarative dependency analysis, without executing formulas.

    Selecting communication objects influences their download tables even when
    the selector itself has no memory. Unknown extensions prevent a UI-only label.
    """
    entries, edges, device_targets = [], [], set()
    external_logic = any(_local_name(e.tag) in {"Script", "Extension", "Fixup"} for e in app.program.iter())
    scopes = [(app.program, lambda key: key)]
    defs = {e.get("Id"): e for e in _children(_child(app.program, "ModuleDefs"), "ModuleDef")}
    dynamic = _child(app.program, "Dynamic")
    for module in dynamic.iter() if dynamic is not None else []:
        if _local_name(module.tag) != "Module" or module.get("RefId") not in defs:
            continue
        definition = defs[module.get("RefId")]
        scopes.append((definition, lambda key, d=definition.get("Id"), m=module.get("Id"): app.instance_id(d, m, key)))
    for scope, transform in scopes:
        static, dynamic = _child(scope, "Static"), _child(scope, "Dynamic")
        stored = set()

        def walk(node, inherited=False):
            for e in node if node is not None else []:
                location = _child(e, "Memory") is not None or _child(e, "Property") is not None
                if _local_name(e.tag) == "Parameter" and (inherited or location):
                    stored.add(e.get("Id"))
                walk(e, inherited or location if _local_name(e.tag) == "Union" else False)

        walk(_child(static, "Parameters"))
        device_targets.update(
            transform(r.get("Id"))
            for r in _children(_child(static, "ParameterRefs"), "ParameterRef")
            if r.get("RefId") in stored
        )
        for e in dynamic.iter() if dynamic is not None else []:
            if (
                _local_name(e.tag) == "choose"
                and e.get("ParamRefId")
                and any(_local_name(n.tag) in {"ComObjectRefRef", "Module"} for n in e.iter())
            ):
                device_targets.add(transform(e.get("ParamRefId")))
            if _local_name(e.tag) == "Assign" and e.get("SourceParamRefRef") and e.get("TargetParamRefRef"):
                edges.append((transform(e.get("SourceParamRefRef")), transform(e.get("TargetParamRefRef"))))
        for calc in _children(_child(static, "ParameterCalculations"), "ParameterCalculation"):
            left = [transform(e.get("RefId")) for e in _children(_child(calc, "LParameters"), "ParameterRefRef")]
            right = [transform(e.get("RefId")) for e in _children(_child(calc, "RParameters"), "ParameterRefRef")]
            for direction, sources, outputs in (("RLTransformation", right, left), ("LRTransformation", left, right)):
                node = _child(calc, direction)
                if node is None or not (node.text or "").strip():
                    continue
                entries.append({"id": transform(calc.get("Id")), "direction": direction,
                                "inputs": sources, "outputs": outputs, "expression": node.text.strip(),
                                "language": calc.get("Language")})
                edges.extend((source, target) for source in sources for target in outputs)
    relevant = set(device_targets)
    while True:
        expanded = relevant | {source for source, target in edges if target in relevant}
        if expanded == relevant:
            break
        relevant = expanded
    for entry in entries:
        entry["effect"] = ("device_bytes_or_object_tables" if relevant.intersection(entry["outputs"])
                           else "unknown_external_logic" if external_logic else "ui_only_by_declarations")
        entry["execution_verified"] = False
    return entries


def _proven_values(report: dict) -> dict:
    """Read and derived values without those whose derivation rests on sampled inputs only
    (configuration.derivation)."""
    sampled = {row['id'] for row in report['parameters'] if row.get('variation') == 'sampled'}
    return {key: value for key, value in report['values'].items() if key not in sampled}


def inventory(app: Application, snapshot: dict, *, address: str, product_sha256: str, decoded=None) -> dict:
    report = (
        decoded
        if decoded is not None
        else decode_snapshot(app, snapshot, address=address, product_sha256=product_sha256)
    )
    static = _child(app.program, "Static")
    code = _child(static, "Code")
    captured = {s["id"]: s for s in snapshot["segments"]}
    supplemental = {s["id"]: s for s in snapshot.get("supplemental_segments", [])}
    table_ids = {e.get("CodeSegment") for e in static if _local_name(e.tag) in {"AddressTable", "AssociationTable"}}
    memory_ids = {e.get("CodeSegment") for e in app.program.iter() if _local_name(e.tag) == "Memory"}
    com_ids = {e.get("CodeSegment") for e in static if _local_name(e.tag) == "ComObjectTable"}
    allocations = [e for e in app.program.iter() if _local_name(e.tag) == "LdCtrlAbsSegment"]
    tables = _tables(snapshot, app)
    _validate_overlaps(
        snapshot["segments"] + snapshot.get("table_segments", []),
        snapshot.get("tables"),
        snapshot.get("supplemental_segments", []),
    )
    regions = []
    for node in code if code is not None else []:
        key, size = node.get("Id"), int(node.get("Size", "0"))
        matches = [e for e in allocations if e.get("Address") == node.get("Address") and e.get("Size") == str(size)]
        volatile = bool(matches) and all(e.get("MemType") == "2" for e in matches)
        role = (
            "tables"
            if key in table_ids
            else "parameters"
            if key in memory_ids
            else "communication_objects"
            if key in com_ids
            else "application"
        )
        status = (
            "captured"
            if key in captured
            else "raw_mapping_unverified"
            if key in supplemental
            else "actual_table_extent"
            if key in table_ids and tables["status"] == "captured"
            else "volatile_allocation"
            if volatile and key not in memory_ids and key not in com_ids
            else "missing"
        )
        regions.append({"id": key, "kind": _local_name(node.tag), "size": size,
                        "role": role, "status": status,
                        "raw_bytes_available": key in captured or key in supplemental,
                        "mapping_verified": key in captured})
    declared = {r["id"] for r in regions}
    unmapped_allocations = [
        {"operation": _local_name(e.tag), "attributes": dict(e.attrib)}
        for e in allocations
        if not any(
            n.get("Address") == e.get("Address") and n.get("Size") == e.get("Size")
            for n in (list(code) if code is not None else [])
        )
    ]
    properties = []
    captured_properties = {(p["object_reference"], p["property_id"]): p for p in snapshot.get("properties", [])}
    for index, pid in sorted(
        {(e.get("ObjectIndex"), e.get("PropertyId")) for e in app.program.iter() if _local_name(e.tag) == "Property"},
        key=str,
    ):
        key = (int(index), int(pid)) if index is not None and pid is not None else None
        properties.append(
            {
                "object_index": index,
                "property_id": pid,
                "status": "captured" if key in captured_properties else "missing",
            }
        )
    calc_refs = {e.get("RefId") for calc in app.program.iter() if _local_name(calc.tag) == "ParameterCalculation"
                 for e in calc.iter() if _local_name(e.tag) == "ParameterRefRef"}
    roles = []
    for row in report["parameters"]:
        role = (
            "stored"
            if row.get("memory_backed")
            else "ui_helper"
            if row.get("fixed_selector") and row["id"] not in calc_refs
            else "derived"
            if row.get("source") == "parameter_calculation"
            else "unresolved_storage_free"
        )
        roles.append(
            {"id": row["id"], "name": row["name"], "role": role, "status": row["status"], "value": row["value"]}
        )
    operations = [{"operation": _local_name(e.tag), "attributes": dict(e.attrib)}
                  for p in _children(_child(static, "LoadProcedures"), "LoadProcedure") for e in p.iter() if e is not p]
    transformations = [
        {
            "kind": _local_name(e.tag),
            "attributes": dict(e.attrib),
            "sha256": hashlib.sha256(ElementTree.tostring(e)).hexdigest(),
        }
        for e in app.program.iter()
        if _local_name(e.tag) in {"ParameterCalculation", "Script", "Fixup", "Extension"}
    ]
    missing = [r["id"] for r in regions if r["status"] == "missing"]
    missing += sorted((memory_ids | com_ids) - declared - {None})
    unknown_mapping = [r["id"] for r in regions if r["status"] == "raw_mapping_unverified"]
    gaps = []
    if missing: gaps.append({"code": "missing_raw_segments", "items": missing})
    if unknown_mapping: gaps.append({"code": "unverified_segment_mapping", "items": unknown_mapping})
    if any(p["status"] == "missing" for p in properties): gaps.append({"code": "missing_parameter_properties"})
    if unmapped_allocations: gaps.append({"code": "unmapped_load_allocations", "items": unmapped_allocations})
    if tables["status"] == "missing": gaps.append({"code": "missing_tables"})
    group_objects = _group_objects(snapshot, app)
    if group_objects["status"] == "missing": gaps.append({"code": "missing_group_object_table"})
    load_properties = _load_properties(app, snapshot)
    missing_metadata = [p for p in load_properties if p["status"] == "missing"]
    if missing_metadata: gaps.append({"code": "missing_load_properties", "items": missing_metadata})
    unresolved_targets = [
        o for o in operations if o["operation"] == "LdCtrlLoadImageProp" and o["attributes"].get("ObjIdx") is None
    ]
    if unresolved_targets: gaps.append({"code": "unresolved_load_property_targets", "items": unresolved_targets})
    conflicts = table_layout_conflicts(app, snapshot.get("tables", {}))
    if conflicts and not device_located(app, snapshot):
        gaps.append({"code": "dynamic_table_layout_requires_download_adapter", "items":conflicts})
        if len(tables.get("allocations", [])) != 2:
            gaps.append({"code": "missing_full_table_allocations"})
    gaps += [{"code": "hardware_identity_not_verified"}, {"code": "capture_atomicity_not_proven"},
             {"code": "load_procedure_not_verified"}, {"code": "restore_readback_not_verified"}]
    if app.program.get("ConvertedFromPreEts4Data") == "true" or app.program.get("PreEts4Style") == "true":
        gaps.append({"code": "legacy_download_semantics_unverified"})
    if is_secure_enabled(app):
        gaps.append({"code": "security_mode_and_restore_requirements_unverified"})
    calculations = _calculation_effects(app)
    return {
        "version": 1,
        "acquisition_complete": snapshot["complete"],
        "declared_nonvolatile_coverage": not missing
        and not unknown_mapping
        and not unmapped_allocations
        and all(p["status"] == "captured" for p in properties)
        and tables["status"] == "captured"
        and group_objects["status"] != "missing",
        "restore_ready": False,
        "download_ready": False,
        "regions": regions,
        "properties": properties,
        "tables": tables,
        "group_objects": group_objects,
        "parameter_roles": roles,
        "load_properties": load_properties,
        "calculations": calculations,
        "load_operations": operations,
        "transformations": transformations,
        "blockers": gaps,
        "written": False,
    }


def coupler_snapshot(app: Application, filter_table: dict, *, address: str, product_sha256: str) -> dict:
    """Reading of a coupler (`filter_table` profiles): the record of devices/masks/filter_table.read_filter."""
    now = datetime.now(timezone.utc).isoformat()
    return {'address': address, 'application': app.id, 'source_sha256': product_sha256,
            'mask': f'0x{app.mask_version:04X}', 'started': now, 'finished': now, 'complete': True, 'written': False,
            'filter_table': copy.deepcopy(filter_table)}


def _filter_reading(app, snapshot, address) -> bytes:
    """Filter table bytes of a coupler reading, rechecked against its decoded group addresses."""
    from knxplain.configuration.table_formats.router import filter_applies, parse_filter, require_coupler_address
    from knxplain.devices.table_image import format_group_address
    require_coupler_address(address)
    _check(snapshot.get('address') == address and snapshot.get('application') == app.id
           and snapshot.get('complete') is True and snapshot.get('mask') == f'0x{app.mask_version:04X}',
           t("The coupler reading does not belong to the device, mask and application."))
    record = snapshot['filter_table']
    raw = bytes.fromhex(record.get('raw', ''))
    _check(record.get('size') == len(raw)
           and record.get('group_addresses') == [format_group_address(a) for a in sorted(parse_filter(raw))],
           t("The filter table read contradicts its raw bytes."))
    _check(filter_applies(record.get('use')),
           t("The filter table is switched off in the device (GroupFilterTableUse = 0)."))
    return raw


def _filter_change(raw, configuration) -> tuple[bytes, list[dict]]:
    """Filter table bytes and change records: the reading, or the group addresses of the configuration."""
    from knxplain.configuration.table_formats.router import configured_filter, format_filter, parse_filter
    from knxplain.devices.table_image import format_group_address
    if configuration is None:
        return raw, []
    before, after = parse_filter(raw), configured_filter(configuration)
    data = format_filter(after, len(raw))
    if after == before:
        return data, []

    def names(addresses):
        return [format_group_address(a) for a in sorted(addresses)]
    return data, [{'kind': 'filter_table_rebuild', 'target': ['filter_table'], 'group_addresses': names(after),
                   'added': names(after - before), 'removed': names(before - after)}]


def _filter_image(app, snapshot, parameters, *, address, product_sha256, configuration) -> dict:
    """Coupler image (router formatter, docs/developer/configuration/communication-tables.md §Router): only the group
    filter table,
    loaded with the mask procedure. Real execution stays refused (decision E6)."""
    from knxplain.configuration.table_formats.router import parse_filter
    from knxplain.downloads.resources import filter_segment
    from knxplain.devices.table_image import format_group_address
    _check(not parameters, t("A coupler image changes only the filter table, no parameters."))
    data, changes = _filter_change(_filter_reading(app, snapshot, address), configuration)
    image = {'format': 'knxplain-offline-image-candidate', 'version': IMAGE_VERSION, 'address': address,
             'application': app.id, 'product_sha256': product_sha256, 'snapshot_sha256': digest(snapshot),
             'parameters': {}, 'source_snapshot': copy.deepcopy(snapshot), 'segments': [filter_segment(app, data)],
             'properties': [], 'table_segments': [], 'tables': None, 'group_object_table': None,
             'filter_table': {'group_addresses': [format_group_address(a) for a in sorted(parse_filter(data))]},
             'changes': changes, 'blockers': [{'code': 'hardware_identity_not_verified'},
                                              {'code': 'load_procedure_not_verified'}],
             'checks': {'source_validated': True, 'filter_roundtrip': True},
             'download_ready': False, 'restore_ready': False, 'written': False}
    if configuration is not None:
        image['table_configuration'] = copy.deepcopy(configuration)
    image['load_plan'] = compile_load_plan(app, image, values={})
    image['download_resources'] = build_resources(app, image)
    image['bound_load_plan'] = bind_load_plan(app, image, image['download_resources'])
    image['sha256'] = digest(image)
    return image


def build_image(
    app: Application,
    snapshot: dict,
    parameters: dict[str, str],
    *,
    address: str,
    product_sha256: str,
    table_additions=None,
    project_application_xml=None,
    load_context=None,
    table_configuration=None,
) -> dict:
    """Preserve all captured bytes and apply checked scalar edits to a candidate.

    No-op generation works with opaque/unknown values. Edits require reliable
    visibility, audited source bytes and a supported typed scalar field.
    Derived effects require bounded calculation, fixup and resource contracts.
    A coupler reading (`filter_table`) gives a filter table image instead.
    """
    if 'filter_table' in snapshot:
        _check(table_additions is None and project_application_xml is None and load_context is None,
               t("A coupler image knows only the filter table."))
        return _filter_image(app, snapshot, parameters, address=address, product_sha256=product_sha256,
                             configuration=table_configuration)
    report = decode_snapshot(
        app, snapshot, address=address, product_sha256=product_sha256, decode_text=bool(parameters)
    )
    requested_parameters = dict(parameters)
    parameters, derived_parameters, calculation_records, load_context = _with_derived(
        app, report, parameters, load_context
    )
    selector_policy = _selector_policy(app, report, parameters, load_context)
    policy_app, policy_context, policy_candidate = app, None, None
    if project_application_xml is not None:
        policy_app, policy_context = project_policy(app, project_application_xml)
    evidence = inventory(app, snapshot, address=address, product_sha256=product_sha256, decoded=report)
    descriptions = _descriptions(app, report, requested_parameters, parameters, derived_parameters, selector_policy)
    _require_active(app, report, parameters, selector_policy)
    edits = _parameter_edits(app, snapshot, report, parameters, descriptions, calculation_records, load_context)
    edits.segments += _procedure_segments(app, snapshot)
    tables = _apply_tables(app, snapshot, report, edits, {**parameters, **derived_parameters}, parameters,
                           table_configuration, table_additions)
    if policy_context is not None:
        policy_candidate = _apply_project_policy(policy_app, policy_context, edits, parameters, report)
    _validate_overlaps(edits.segments + tables.table_segments, tables.tables, snapshot.get("supplemental_segments", []))
    blockers = _image_blockers(app, evidence, parameters, policy_context, policy_candidate, edits.changes)
    image = _candidate_record(app, snapshot, address, product_sha256, parameters, edits, tables, evidence, blockers)
    _record_extras(image, edits, tables, table_configuration, table_additions, policy_context, policy_candidate,
                   project_application_xml)
    _record_load_context(image, load_context)
    _bind_plans(app, image, report, {**parameters, **derived_parameters}, policy_app, policy_context, policy_candidate)
    if calculation_records:
        image['derived_parameters'] = derived_parameters
        image['calculation_results'] = calculation_records
    image['parameters'] = requested_parameters
    image["sha256"] = digest(image)
    return image


def _fields(app: Application) -> dict:
    from knxplain.configuration.parameter_context import contexts
    return {f['id']: f for c in contexts(app) for f in c['fields']}


def _with_derived(app: Application, report: dict, parameters: dict, load_context):
    """(parameters with the memory values formulas derive from them, derived values, calculation records, load
    context with the text encoding a text edit needs)."""
    if not parameters:
        return parameters, {}, [], load_context
    from knxplain.configuration.calculations import calculate_parameters
    _check(load_context is None or type(load_context) is dict, 'Unsupported load context')
    validate_parameters(
        app, parameters, baseline={**report['values'], **(load_context or {}).get('load_selector_values', {})}
    )
    derived_parameters, calculation_records = calculate_parameters(app, _proven_values(report), parameters)
    fields = _fields(app)
    parameters = {
        **parameters,
        **{key: value for key, value in derived_parameters.items() if fields[key]['memory_backed']},
    }
    if any(fields.get(key, {}).get('info', {}).get('kind') == 'text' for key in parameters):
        load_context = {'text_encoding':'ascii', **(load_context or {})}
    return parameters, derived_parameters, calculation_records, load_context


def _selector_policy(app: Application, report: dict, parameters: dict, load_context) -> dict:
    """The explicit download selector values of the load context, checked against the reading and the edits."""
    if load_context is None:
        return {}
    _check(type(load_context) is dict, 'Unsupported load context')
    selector_policy = load_context.get('load_selector_values', {})
    from knxplain.downloads.policy import validate_selector_policy
    validate_selector_policy(app, selector_policy, {**report['values'], **parameters})
    _check(not set(parameters) & set(selector_policy), t("Download option and parameter change overlap."))
    return selector_policy


def _descriptions(
    app: Application, report: dict, requested: dict, parameters: dict, derived: dict, selector_policy: dict
) -> dict:
    """Validated descriptions of the requested parameters and of the calculated memory values, which must be in
    range."""
    descriptions = {
        r["id"]: r for r in validate_parameters(app, requested, baseline={**report["values"], **selector_policy})
    }
    if derived:
        from knxplain.products.parameters import describe_parameters
        calculated = {r['id']:r for r in describe_parameters(app, parameters, baseline=report['values'])}
        for key, value in derived.items():
            if key not in parameters: continue
            row = calculated[key]
            _check(row['kind'] in {'integer','enum'}, t("A calculated parameter has an unsupported type."))
            _check(
                (row['kind'] == 'integer' and int(row['min']) <= int(value) <= int(row['max']))
                or (row['kind'] == 'enum' and value in {o['value'] for o in row['options']}),
                t("A calculated parameter is outside its allowed range."),
            )
            descriptions[key] = row
    return descriptions


def _require_active(app: Application, report: dict, parameters: dict, selector_policy: dict) -> None:
    """Edited parameters must be active under the reading, the edits and the download options."""
    if not parameters:
        return
    from knxplain.configuration.parameter_context import contexts, activation
    states=activation(app,contexts(app),{**report['values'],**parameters,**selector_policy})
    _check(all(states.get(key,{}).get('active') is True for key in parameters),
        t("Unknown selector parameters prevent the activation check of the chosen parameter."))


@dataclass
class _Edits:
    """Candidate segments and properties with their changes and the fixup results."""
    segments: list
    properties: list
    changes: list
    fixups: list
    skipped: list = field(default_factory=list)


def _parameter_edits(app, snapshot, report, parameters, descriptions, calculation_records, load_context) -> _Edits:
    """Captured segments and properties with fixups and the parameter edits applied bit by bit; every other bit
    stays."""
    from knxplain.configuration.fixups import apply_fixups
    rows = {r["id"]: r for r in report["parameters"]}
    segments = [{**s, "object_index": s["object_reference"]} if s.get("kind") == "relative" else s
                for s in copy.deepcopy(snapshot["segments"])]
    segments, fixup_records = apply_fixups(app, segments)
    fixup_claims = {
        (('segment', r['segment']), r['offset'] + n, bit) for r in fixup_records for n in range(2) for bit in range(8)
    }
    properties = [{**p, "object_index": p["object_reference"]} for p in copy.deepcopy(snapshot.get("properties", []))]
    buffers = {("segment", s["id"]): bytearray.fromhex(s["data_hex"]) for s in segments}
    buffers.update(
        {("property", p["object_index"], p["property_id"]): bytearray.fromhex(p["data_hex"]) for p in properties}
    )
    claims, changes, skipped = {}, [], []
    driving = {ref for record in calculation_records for ref in record['inputs']}
    for key, value in sorted(parameters.items()):
        row = rows.get(key)
        if key in driving and row is not None and not row.get("memory_backed"):
            continue
        if descriptions.get(key, {}).get("local") is True:
            continue
        if descriptions.get(key, {}).get("written") is False:
            skipped.append({"id": key, "text": descriptions[key].get("text") or key})
            continue
        changes.append(_edit(app, key, value, row, descriptions, segments, buffers, claims, load_context))
    _store_buffers(segments + properties, buffers)
    _check_unrequested_bits(snapshot, buffers, claims, fixup_claims)
    return _Edits(segments, properties, changes, fixup_records, skipped)


def _edit(app, key, value, row, descriptions, segments, buffers, claims, load_context) -> dict:
    """Encode one edit into its buffer; overlapping edits must agree bit by bit and the result must read back."""
    _check(row is not None and row["status"] == "decoded" and row.get("memory_backed")
           and descriptions[key]["kind"] in {"integer", "enum", "duration", "float", "text"},
           t("{parameter}: The parameter has no supported, covered memory assignment.",
             parameter=descriptions[key].get('text') or key))
    if "code_segment" in row:
        target = ("segment", row["code_segment"])
        source = next(s for s in segments if s["id"] == row["code_segment"])
        offset = row["address"] - source["address"]
    else:
        target = ("property", row["object_index"], row["property_id"])
        offset = row["property_offset"]
    raw = buffers[target]
    bits, width, bit_offset = row["size_in_bit"], row["size"], row["bit_offset"]
    shift = width * 8 - bits - bit_offset
    mask = ((1 << bits) - 1) << shift
    if descriptions[key]['kind'] in {'float', 'text', 'duration'}:
        from knxplain.configuration.legacy_image import _encoded
        from knxplain.configuration.parameter_context import contexts
        field = next(f for c in contexts(app) for f in c['fields'] if f['id']==key)
        encoded = _encoded(field, value, text_encoding=(load_context or {}).get('text_encoding'))
    else:
        encoded = (int(value) & ((1 << bits) - 1)) << shift
    for bit in range(width * 8):
        if mask & (1 << bit):
            claim = (target, offset + width - 1 - bit // 8, bit % 8)
            wanted = (encoded >> bit) & 1
            _check(
                claim not in claims or claims[claim] == wanted, t("Contradictory changes of overlapping parameters.")
            )
            claims[claim] = wanted
    before = int.from_bytes(raw[offset:offset + width], "big")
    after = (before & ~mask) | encoded
    raw[offset:offset + width] = after.to_bytes(width, "big")
    checked = (int.from_bytes(raw[offset:offset + width], "big") >> shift) & ((1 << bits) - 1)
    _check(checked == (encoded >> shift), t("Read-back check of the parameter encoding failed."))
    return {
        "id": key,
        "before": row["value"],
        "after": value,
        "target": list(target),
        "offset": offset,
        "mask_hex": mask.to_bytes(width, "big").hex(),
    }


def _store_buffers(records, buffers) -> None:
    for record in records:
        target = (
            ("segment", record["id"]) if "id" in record else ("property", record["object_index"], record["property_id"])
        )
        raw = bytes(buffers[target])
        record.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
        if "id" in record:
            record["candidate_crc16_ccitt_false"] = f"{crc16_ccitt_false(raw):04x}"


def _check_unrequested_bits(snapshot, buffers, claims, fixup_claims) -> None:
    """Check all bits outside requested masks, not just the bytes with edits."""
    for target, after in buffers.items():
        original = (
            next(s for s in snapshot["segments"] if s["id"] == target[1])
            if target[0] == "segment"
            else next(p for p in snapshot["properties"] if (p["object_reference"], p["property_id"]) == target[1:])
        )
        for offset, (before_byte, after_byte) in enumerate(
            zip(bytes.fromhex(original["data_hex"]), after, strict=True)
        ):
            allowed = sum(
                1 << bit for bit in range(8) if (target, offset, bit) in claims or (target, offset, bit) in fixup_claims
            )
            _check((before_byte ^ after_byte) & ~allowed == 0, t("Unrequested memory bits changed."))


@dataclass
class _Tables:
    """Communication tables of the candidate: rebuilt from a table configuration or the captured ones."""
    tables: dict | None
    group_object_table: dict | None
    table_segments: list
    overlays: list
    warnings: list


def _apply_tables(
    app, snapshot, report, edits: _Edits, table_values, parameters, table_configuration, table_additions
) -> _Tables:
    """Rebuild the tables from a table configuration or add links; segments and changes go into `edits`."""
    tables = copy.deepcopy(snapshot.get('tables'))
    group_object_table = copy.deepcopy(snapshot.get('group_object_table'))
    table_segments = copy.deepcopy(snapshot.get('table_segments', []))
    overlays, warnings = [], []
    if table_configuration is not None:
        from knxplain.configuration.tables import apply_table_configuration
        _check(table_additions is None, 'Table rebuild requires one explicit intent')
        edits.segments,table_segments,tables,group_object_table,overlays,table_changes=apply_table_configuration(
            app,snapshot,edits.segments,table_configuration,{**report['values'],**table_values})
        warnings = [w for change in table_changes for w in change.pop('warnings', [])]
        edits.changes.extend(table_changes)
    if table_additions is not None:
        from knxplain.configuration.tables import apply_link_additions
        _check(report['visibility_reliable'], t("Table changes need known selector parameters."))
        edits.segments, tables, table_changes = apply_link_additions(app, snapshot, edits.segments, table_additions,
                                                                     {**report['values'], **parameters})
        edits.changes.extend(table_changes)
    return _Tables(tables, group_object_table, table_segments, overlays, warnings)


def _apply_project_policy(policy_app, policy_context, edits: _Edits, parameters, report) -> dict:
    """The project's parameter policy candidate; applied to the segments only when it is complete."""
    policy_candidate = build_legacy_parameter_image(policy_app,
        {'segments': edits.segments, 'parameters': parameters,
         'manufacturer_background': manufacturer_background(policy_app)}, report)
    if not policy_candidate['parameter_semantics_complete']:
        policy_candidate['blockers'].append({'code':'project_policy_original_context_missing'})
        policy_candidate['complete']=False
    sparse = any(bytes.fromhex(s['write_mask_hex']) != b'\xff' * s['size']
                 for s in policy_candidate['segments'])
    if sparse:
        policy_candidate['blockers'].append({'code': 'project_policy_sparse_transfer_unsupported'})
        policy_candidate['complete'] = False
    captured_ids = {s['id'] for s in edits.segments}
    if any(s['id'] not in captured_ids for s in policy_candidate['segments']):
        policy_candidate['blockers'].append({'code': 'project_policy_uncaptured_segment_unsupported'})
        policy_candidate['complete'] = False
    policy_context['applied_to_candidate'] = policy_candidate['complete']
    if policy_candidate['complete']:
        _apply_policy_segments(edits, policy_candidate)
        policy_candidate['applied_to_download'] = True
    return policy_candidate


def _apply_policy_segments(edits: _Edits, policy_candidate) -> None:
    """Replace the segment bytes by the policy's and record every changed byte."""
    replacements = {s['id']: s for s in policy_candidate['segments']}
    for segment in edits.segments:
        prepared = replacements.get(segment['id'])
        if prepared is None:
            continue
        before, after = bytes.fromhex(segment['data_hex']), bytes.fromhex(prepared['data_hex'])
        _check(len(before) == len(after), 'Project policy changed segment size')
        for offset, (old, new) in enumerate(zip(before, after, strict=True)):
            if old != new:
                edits.changes.append({'kind': 'project_download_policy', 'id': segment['id'],
                    'target': ['segment', segment['id']], 'offset': offset,
                    'before_hex': f'{old:02x}', 'after_hex': f'{new:02x}', 'mask_hex': f'{old ^ new:02x}'})
        segment.update(data_hex=after.hex(), sha256=hashlib.sha256(after).hexdigest(),
            candidate_crc16_ccitt_false=f'{crc16_ccitt_false(after):04x}')


def _image_blockers(app, evidence, parameters, policy_context, policy_candidate, changes) -> list:
    blockers = list(evidence["blockers"])
    if parameters:
        blockers.append(
            {"code": "derived_download_effects_not_verified", "items": [e["kind"] for e in evidence["transformations"]]}
        )
        blockers.append({"code": "active_objects_and_link_tables_not_rebuilt"})
    if policy_context is not None:
        if not policy_candidate['complete']:
            blockers.append({'code': 'project_parameter_policy_preparation_unresolved',
                             'items': len(policy_candidate['blockers'])})
        if any(c.get('kind') == 'project_download_policy' for c in changes):
            blockers.append({'code': 'project_parameter_policy_derived_effects_unverified'})
        if policy_context['source_application'] != app.id:
            blockers.append({'code': 'project_application_equivalence_unverified'})
    return blockers


def _candidate_record(app, snapshot, address, product_sha256, parameters, edits: _Edits, tables: _Tables, evidence,
                      blockers) -> dict:
    image = {
        "format": "knxplain-offline-image-candidate",
        "version": IMAGE_VERSION,
        "address": address,
        "application": app.id,
        "product_sha256": product_sha256,
        "snapshot_sha256": digest(snapshot),
        "parameters": dict(parameters),
        "source_snapshot": copy.deepcopy(snapshot),
        "segments": edits.segments,
        "properties": edits.properties,
        "load_properties": copy.deepcopy(snapshot.get("load_properties", [])),
        "candidate_mcb": _candidate_mcb(app, snapshot, edits.segments),
        "table_segments": tables.table_segments,
        "supplemental_segments": copy.deepcopy(snapshot.get("supplemental_segments", [])),
        "tables": tables.tables,
        "group_object_table": tables.group_object_table,
        "changes": edits.changes,
        "evidence": evidence,
        "blockers": blockers,
        "checks": {"source_validated": True, "scalar_roundtrip": True, "unrequested_bits_preserved": True},
        "download_ready": False,
        "restore_ready": False,
        "written": False,
    }
    if is_secure_enabled(app):
        image['security_mode_required'] = 'off'
    return image


def _record_extras(image, edits: _Edits, tables: _Tables, table_configuration, table_additions, policy_context,
                   policy_candidate, project_application_xml) -> None:
    if table_configuration is not None:
        image['table_configuration'] = copy.deepcopy(table_configuration)
        image['table_resource_segments'] = tables.overlays
    if tables.warnings:
        image['warnings'] = tables.warnings
    if edits.skipped:
        image['not_written'] = edits.skipped
    if edits.fixups:
        image['fixup_results'] = edits.fixups
        image['checks']['unrequested_bits_preserved'] = False
        image['checks']['fixup_ranges_verified'] = True
    if table_additions is not None:
        image['table_additions'] = copy.deepcopy(table_additions)
        image['blockers'].append({'code': 'link_change_execution_profile_required'})
    if policy_context is not None:
        image['project_application_xml_base64'] = base64.b64encode(project_application_xml).decode('ascii')
        image['project_download_policy'] = policy_context
        image['checks']['unrequested_bits_preserved'] = not any(
            c.get('kind') == 'project_download_policy' for c in edits.changes
        )
        image['checks']['project_parameter_policy_complete'] = policy_candidate['complete']


def _record_load_context(image, load_context) -> None:
    """Keep the explicit load context after checking every field."""
    if load_context is None:
        return
    allowed={'online_task_identity_hex','text_encoding','load_selector_values','module_load_context','sparse_transfer'}
    _check(type(load_context) is dict and set(load_context)<=allowed, 'Unsupported load context')
    if 'sparse_transfer' in load_context:
        _check(type(load_context['sparse_transfer']) is bool, 'Invalid sparse transfer intent')
    if 'load_selector_values' in load_context:
        _check(type(load_context['load_selector_values']) is dict and len(load_context['load_selector_values']) <= 64,
               'Invalid explicit download selector policy')
    if 'text_encoding' in load_context:
        _check(
            load_context['text_encoding'] in {'ascii', 'utf-8', 'cp1252', 'iso-8859-1'},
            'Unsupported explicit text encoding',
        )
    if 'online_task_identity_hex' in load_context:
        raw=load_context['online_task_identity_hex']
        _check(type(raw) is str and len(raw)<=10, 'Invalid online task identity')
        bytes.fromhex(raw)
    image['load_context']=copy.deepcopy(load_context)


def _bind_plans(app, image, report, plan_values, policy_app, policy_context, policy_candidate) -> None:
    """Background, parameter contributions, load plan, resources, transfers, tasks and dependencies."""
    from knxplain.configuration.legacy_image import prepare_missing_parameter_segments, apply_parameter_contributions
    from knxplain.downloads.runtime_image import bind_dependencies
    from knxplain.configuration.image_diagnostics import resolve_current_diagnostics
    image["manufacturer_background"] = manufacturer_background(policy_app)
    prepare_missing_parameter_segments(policy_app,image,report)
    if policy_context is None:
        policy_candidate=build_legacy_parameter_image(policy_app,image,report)
        apply_parameter_contributions(policy_app,image,policy_candidate)
    image['load_plan']=compile_load_plan(app,image,values={**report['values'],**plan_values})
    image["download_resources"] = build_resources(app, image, captured_identities=True)
    image["bound_load_plan"] = bind_load_plan(app, image, image["download_resources"])
    image['bound_load_plan']=bind_absolute_transfers(app,image,image['bound_load_plan'])
    _bind_tasks_and_legacy_image(app, image, policy_candidate)
    image['bound_load_plan'] = bind_dependencies(image['bound_load_plan'])
    resolve_current_diagnostics(image)


def _bind_tasks_and_legacy_image(app, image, policy_candidate) -> None:
    image['bound_load_plan']=bind_task_events(app,image,image['bound_load_plan'])
    image['legacy_parameter_image'] = policy_candidate
    if not image['legacy_parameter_image']['complete']:
        image['blockers'].append({'code':'legacy_parameter_image_unresolved',
                                  'items':len(image['legacy_parameter_image']['blockers'])})
        image['bound_load_plan']['blockers'].append({'code':'parameter_contributions_unresolved',
            'items':copy.deepcopy(image['legacy_parameter_image']['blockers'])})
        image['bound_load_plan']['resource_binding_complete']=False


def verify_image(app: Application, image: dict, *, address: str, product_sha256: str) -> dict:
    """Regenerate from raw evidence. Never trust stored success flags or hashes."""
    _check(isinstance(image, dict) and image.get("format") == "knxplain-offline-image-candidate",
           t("Unknown offline image format."))
    _check(
        image.get("version") == IMAGE_VERSION,
        t(
            'The offline image has format {found}. This version reads only format {supported}. Read the device again '
            'and create the image again.',
            found=repr(image.get('version')),
            supported=IMAGE_VERSION,
        ),
    )
    expected = build_image(app, image["source_snapshot"], image["parameters"], address=address,
                           product_sha256=product_sha256,
                           table_additions=image.get('table_additions'), load_context=image.get('load_context'),
                           table_configuration=image.get('table_configuration'),
                           project_application_xml=decode_source(image['project_application_xml_base64'])
                               if 'project_application_xml_base64' in image else None)
    _check(image == expected, t("The offline image does not match the raw reading and the checked changes."))
    return expected["checks"]
