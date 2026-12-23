"""Decode stored, audited device snapshots. Offline only; no bus access or downloads.

Supports scalar enum/integer parameters in absolute/relative memory and properties,
including packed fields and unions. Storage-free values are derived through the product formulas
in a bounded JavaScript context (configuration.derivation). Module memory is resolved
only through explicit numeric BaseOffset arguments.
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections import OrderedDict
from xml.etree import ElementTree
import struct
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime
from pathlib import Path
from typing import Any
from xknx.dpt import DPT2ByteFloat, DPTArray
from xknx.exceptions import ConversionError

from knxplain.i18n import language, t
from knxplain.products.application import Application, _child, _children, _local_name, is_secure_enabled
from knxplain.devices.security_mode import validate_capture as validate_security_capture
from knxplain.configuration.text_encoding import decode_text, decode_value, determine_encoding, text_bytes
from knxplain.products.parameters import MAX_TEXT_BITS, _type_info, describe_parameters
from knxplain.devices.masks.system7.layout import table_layout_conflicts, validate_mcb_evidence
from knxplain.configuration.communication_capture import device_located
from knxplain.configuration.calculation_rules import script_notes, static_rules
from knxplain.configuration.derivation import derive

Row = dict[str, Any]
CACHE_SIZE = 16
MAX_EVIDENCE_ROUNDS = 3
_CACHE: OrderedDict = OrderedDict()
_CACHE_LOCK = threading.Lock()
DECODER_VERSION = 11  # 8: storage-free values through configuration.derivation; 9: formulas run in a worker thread;
# 10: selector evidence (configuration.selector_evidence); 11: inactive parameters (configuration.inactive_evidence)
READ_TYPES = {
    "DeviceDescriptorRead",
    "PropertyValueRead",
    "PropertyDescriptionRead",
    "MemoryRead",
    "MemoryExtendedRead",
    "FunctionPropertyExtStateRead",
    "AuthorizeRequest",
}
FREE_ACCESS_KEY = 0xFFFFFFFF


class SnapshotError(ValueError):
    """Snapshot integrity, identity or supported interpretation does not match."""


def inactive_reason() -> str:
    return t("Inactive in the device: invalid value, explained by the background or an active parameter.")


def active_anyway_reason() -> str:
    return t("Invalid value, but the values read activate the parameter.")


def _text_reason(problem: str) -> str:
    """The reason of an unreadable text; an unknown problem gets the ambiguous-encoding reason."""
    reasons = {
        "ambiguous": t("The character encoding of the text cannot be determined from the data."),
        "no_candidate": t("The text cannot be read with any allowed character encoding."),
        "pattern": t("The text does not match the pattern of the parameter type."),
        "too_long": t("The text is longer than the field of the parameter type."),
    }
    return reasons.get(problem, reasons["ambiguous"])


def _text_problem(raw: bytes, value: str | None, info: Row, verdict) -> str | None:
    if value is None:
        readable = decode_text(text_bytes(raw), verdict.encoding or "ascii") is not None
        return "pattern" if readable else verdict.reason
    return None if _valid_scalar(value, info) else "too_long"


def _finish_text(rows: list[Row]) -> None:
    """Decode the pending text rows once every scope is read, so one encoding covers the whole reading."""
    pending = [row for row in rows if row.get("status") == "pending_text"]
    raws = [bytes.fromhex(row["raw_hex"]) for row in pending]
    verdict = determine_encoding(raws, [row["text_info"].get("pattern") for row in pending])
    for row, raw in zip(pending, raws):
        info = row.pop("text_info")
        value = decode_value(raw, verdict, info.get("pattern"))
        problem = _text_problem(raw, value, info, verdict)
        if problem:
            row.update(status="invalid", raw_value=row["raw_hex"], reason=_text_reason(problem))
        else:
            row.update(value=value, status="decoded", reason=None, encoding=verdict.encoding or "ascii")


def _valid_scalar(value: str, info: Row) -> bool:
    if info["kind"] == "text":
        return len(value) <= info["max_bytes"]
    if info["kind"] == "enum":
        return value in {o["value"] for o in info["options"]}
    if info["kind"] == "float":
        number = Decimal(value)
        return number.is_finite() and Decimal(info["min"]) <= number <= Decimal(info["max"])
    return info["kind"] in {"integer", "duration"} and int(info["min"]) <= int(value) <= int(info["max"])


def _prove_selectors(app, snapshot, rows, derivations, scopes) -> frozenset:
    """Selector evidence (spec 2026-11-26): enter selectors the object table and the parameters proven inactive
    prove, derive the formulas again, and mark storage-free selectors without device effect. Returns those
    selectors. Rows carry global ids; the derivation rounds use the local ids of their scope."""
    from knxplain.configuration.inactive_evidence import confirmed_inactive
    from knxplain.configuration.selector_evidence import (
        enter_evidence,
        selectors_from_objects,
        selectors_without_device_effect,
    )

    def prove(read):
        return selectors_from_objects(app, snapshot, read, confirmed_inactive(app, rows, snapshot, read)[0])
    enter_evidence(rows, prove, lambda: _derive_again(derivations, scopes), MAX_EVIDENCE_ROUNDS)
    by_id = {row["id"]: row for row in rows}
    _mark_inactive(app, snapshot, rows, by_id)
    free = selectors_without_device_effect(app)
    for key in free:
        row = by_id.get(key)
        if row is not None and row["status"] == "unknown" and not row.get("memory_backed"):
            row.update(status="no_device_effect", reason=t("No effect on the device, not stored in the device."))
    return free


def _mark_inactive(app, snapshot, rows, by_id) -> None:
    """Rows of parameters proven inactive under the final read and proven values; contradicted proofs name the
    reason."""
    from knxplain.configuration.inactive_evidence import confirmed_inactive
    from knxplain.configuration.selector_evidence import read_values
    kept, contradicted = confirmed_inactive(app, rows, snapshot, read_values(rows))
    for key in kept:
        by_id[key].update(status="inactive", reason=inactive_reason())
    for key in contradicted:
        by_id[key]["reason"] = " ".join(filter(None, [by_id[key].get("reason"), active_anyway_reason()]))


def settled(row: Row) -> bool:
    """A visible row that does not block completeness: known, or a switch the device does not hold (spec 2026-11-26)."""
    return row["status"] in {"decoded", "no_device_effect"}


def _value_source(row: Row) -> str:
    """Where a shown value comes from: read, derived from read values, else the manufacturer default (shown, never
    device bytes)."""
    if row["status"] == "decoded":
        return "derived" if row.get("derivation") else "device"
    return row["status"] if row["status"] in {"no_device_effect", "inactive"} else "manufacturer_default"


def value_sources(report: Row) -> dict[str, str]:
    """Reference id -> value_source of the rows of a decoded reading."""
    return {row["id"]: row["value_source"] for row in report.get("parameters", []) if "value_source" in row}


def _derive_again(derivations, scopes):
    """One more formula round per scope; rows switch to local ids for it and back afterwards."""
    for (rules, scope_rows, infos), (_, _, _, transform) in zip(derivations, scopes):
        global_ids = [row["id"] for row in scope_rows]
        locals_ = {transform(local): local for local in infos}
        for row in scope_rows:
            row["id"] = locals_.get(row["id"], row["id"])
        derive(rules, scope_rows, infos)
        for row, global_id in zip(scope_rows, global_ids):
            row["id"] = global_id


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SnapshotError(message)


_PROFILE_GROUPS = ("properties", "load_properties", "reference_properties", "write_properties")


def _require_resolution(app, snapshot):
    """A reading with profile targets (property reads or relative segments) names the procedure of its mask
    family. Readings made before the object resolution (plan B3) are refused: the device must be read again."""
    # The shape of the regions is checked in _verified_segments, which refuses it with its own text.
    segments = snapshot.get("segments")
    relative = isinstance(segments, list) and any(isinstance(s, dict) and s.get("kind") == "relative" for s in segments)
    if not relative and not any(snapshot.get(group) for group in _PROFILE_GROUPS):
        return
    from knxplain.downloads.evidence import require_resolution_procedure
    try:
        require_resolution_procedure(app, snapshot)
    except ValueError as error:
        raise SnapshotError(*error.args) from error


def _resolved(app, snapshot, record):
    """The record was read at the runtime index that the reading's resolution gives its reference."""
    from knxplain.downloads.evidence import require_object_resolution
    try:
        require_object_resolution(app, snapshot, record)
    except ValueError as error:
        raise SnapshotError(*error.args) from error


def _segment_accesses(app: Application) -> dict[str, list[str | None]]:
    """The Access attribute of every parameter that is stored in each code segment."""
    users: dict[str, list[str | None]] = {}
    for node in app.program.iter():
        name = _local_name(node.tag)
        memory = _child(node, "Memory") if name in ("Parameter", "Union") else None
        if memory is not None:
            accesses = (
                [p.get("Access") for p in node if _local_name(p.tag) == "Parameter"]
                if name == "Union"
                else [node.get("Access")]
            )
            users.setdefault(memory.get("CodeSegment"), []).extend(accesses)
    return users


def _internal_segments(app: Application, snapshot: Row, segments: dict) -> dict[str, tuple[int, bytes]]:
    """Declared gaps between two CRC-checked areas that hold only parameters with Access None.

    The device gives no CRC for them and it does not verify them either. They do not count as unread. Their bytes are
    shown as a raw diagnostic value, never decoded and never used as a parameter value.
    """
    users, found = _segment_accesses(app), {}
    for record in snapshot.get("supplemental_segments", []):
        try:
            raw = bytes.fromhex(record["data_hex"])
        except (KeyError, TypeError, ValueError) as error:
            raise SnapshotError(t("Invalid supplemental raw region.")) from error
        _require(
            record["id"] not in segments and hashlib.sha256(raw).hexdigest() == record.get("sha256"),
            t("Invalid supplemental raw region."),
        )
        if users.get(record["id"]) and all(access == "None" for access in users[record["id"]]):
            found[record["id"]] = (record["address"], raw)
    return found


def _note_internal(result: Row, raw: bytes, offset: int, bits: int) -> None:
    width = (bits + 7) // 8
    result.update(
        reason=t("Internal parameter in a region without a device checksum, read as raw value only."), ets_internal=True
    )
    if offset + width <= len(raw):
        result["raw_hex"] = raw[offset:offset + width].hex()


def validate_memory_layout(app: Application, tables: Row) -> None:
    """Reject absolute layouts contradicted by actual table references."""
    _require(
        not table_layout_conflicts(app, tables),
        t(
            'The device uses a different memory layout than the product file. Absolute parameter addresses cannot be '
            'assigned reliably.'
        ),
    )


def decode_snapshot(
    app: Application, snapshot: Row, *, address: str, product_sha256: str, decode_text: bool = False
) -> Row:
    """Verify the evidence and decode scalar parameters without inferring defaults.

    Text parameters are decoded only on request.
    Results are cached per application XML, snapshot, arguments and language (the reasons are translated), because the
    formula derivation takes seconds and a preview decodes the same readings several times. Each call gets its own copy.
    """
    key = (hashlib.sha256(ElementTree.tostring(app.program)).hexdigest(),
           hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest(),
           address, product_sha256, decode_text, DECODER_VERSION, getattr(app, 'master_data_sha256', None), language())
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            _CACHE.move_to_end(key)
            return copy.deepcopy(cached)
    report = _decode_snapshot(app, snapshot, address=address, product_sha256=product_sha256, decode_text=decode_text)
    with _CACHE_LOCK:
        _CACHE[key] = copy.deepcopy(report)
        while len(_CACHE) > CACHE_SIZE:
            _CACHE.popitem(last=False)
    return report


def _decode_snapshot(app: Application, snapshot: Row, *, address: str, product_sha256: str, decode_text: bool) -> Row:
    """Verify the reading (identity, evidence, memory, properties), decode every scope, enter evidence, describe."""
    _validate_identity(app, snapshot, address, product_sha256)
    _validate_evidence(app, snapshot)
    static = _child(app.program, "Static")
    segments = _verified_segments(app, snapshot, static, _memory_read_ranges(snapshot))
    internal = _internal_segments(app, snapshot, segments)
    captured = _Captured(segments, internal, _verified_properties(app, snapshot),
                         {"enum", "integer", "float", "duration"} | ({"text"} if decode_text else set()))
    scopes, unresolved_modules = _scopes(app, static)
    rows, selectors, derivations = _decode_scopes(app, static, scopes, captured)
    free = _prove_selectors(app, snapshot, rows, derivations, scopes)
    _finish_text(rows)
    values = {row["id"]: row["value"] for row in rows if row["status"] == "decoded"}
    by_id = _describe_rows(app, rows, values)
    return _report(app, snapshot, address, rows, values, by_id, selectors - set(free), unresolved_modules, captured)


def _validate_identity(app: Application, snapshot: Row, address: str, product_sha256: str) -> None:
    """The reading belongs to this device, application, product file and mask, and its log holds only reads."""
    _require(isinstance(snapshot, dict), t("Invalid format of the reading."))
    _require(snapshot.get("address") == address, t("The reading belongs to a different device address."))
    _require(snapshot.get("application") == app.id, t("The application id of the reading does not match."))
    _require(snapshot.get("source_sha256") == product_sha256, t("The product file does not match the reading."))
    _require(
        snapshot.get("complete") is True and snapshot.get("written") is False,
        t("The reading is incomplete or not a pure read."),
    )
    from knxplain.configuration.state_evidence import validate_state_evidence
    _as_snapshot_error(validate_state_evidence, app, snapshot)
    expected = {"manufacturer": int(app.id.split("_", 1)[0][2:], 16),
                "number": int(app.program.get("ApplicationNumber", "-1")),
                "version": int(app.program.get("ApplicationVersion", "-1"))}
    _require(snapshot.get("program") == expected, t("The application version reported by the device does not match."))
    _require(
        app.mask_version is not None
        and isinstance(snapshot.get("mask"), str)
        and snapshot["mask"].lower() == f"0x{app.mask_version:04x}",
        t("The mask version does not match."),
    )
    _require(
        isinstance(snapshot.get("finished"), str) and bool(snapshot["finished"]),
        t("The time of the reading is missing."),
    )
    try:
        captured = datetime.fromisoformat(snapshot["finished"])
    except ValueError as error:
        raise SnapshotError(t("Invalid time of the reading.")) from error
    _require(captured.tzinfo is not None, t("The time of the reading needs a time zone."))
    _require(isinstance(snapshot.get("audit"), list) and bool(snapshot["audit"]), t("The read log is missing."))
    _require(all(isinstance(row, dict) and row.get("type") in READ_TYPES for row in snapshot["audit"]),
             t("The log contains something other than allowed read requests."))
    _require(all(row.get("key") == FREE_ACCESS_KEY for row in snapshot["audit"] if row["type"] == "AuthorizeRequest"),
             t("The log contains an authorization with a key other than the free one."))


def _as_snapshot_error(check, *args, errors=(ValueError, KeyError, TypeError)) -> None:
    try:
        check(*args)
    except errors as error:
        raise SnapshotError(*error.args) from error


def _validate_evidence(app: Application, snapshot: Row) -> None:
    """Security capture, object resolution, the property records the reading holds and the MCB evidence."""
    _as_snapshot_error(validate_security_capture, is_secure_enabled(app), snapshot, errors=(ValueError,))
    _require_resolution(app, snapshot)
    from knxplain.downloads import evidence
    if snapshot.get('resource_properties'):
        _as_snapshot_error(evidence.validated_identity_properties, app, snapshot)
    if snapshot.get('reference_properties'):
        _as_snapshot_error(evidence.validated_reference_properties, app, snapshot)
    if snapshot.get('write_properties') or snapshot.get('write_read_errors'):
        _as_snapshot_error(evidence.validated_write_properties, app, snapshot)
    moved = table_layout_conflicts(app, snapshot.get("tables", {})) and not device_located(app, snapshot)
    if moved or snapshot.get("layout_validation") is not None or snapshot.get("supplemental_segments"):
        _as_snapshot_error(validate_mcb_evidence, app, snapshot)


def _memory_read_ranges(snapshot: Row) -> list[tuple[int, int]]:
    """[start, end) of every memory read of the log; each request must stay within its service's limits."""
    read_ranges = []
    for request in snapshot["audit"]:
        if request["type"] in {"MemoryRead", "MemoryExtendedRead"}:
            start, count = request.get("address"), request.get("count")
            limit, count_limit = (65536, 63) if request["type"] == "MemoryRead" else (0x1000000, 250)
            _require(
                type(start) is int
                and type(count) is int
                and 0 <= start < limit
                and 0 < count <= count_limit
                and start + count <= limit,
                t("Invalid memory read in the log."),
            )
            read_ranges.append((start, start + count))
    return read_ranges


def _verified_segments(app: Application, snapshot: Row, static, read_ranges) -> dict[str, tuple[int, bytes]]:
    """Segment id -> (start address, bytes) of every captured segment, checked against product, log and hash."""
    declarations = {e.get("Id"): e for e in (_child(static, "Code") if _child(static, "Code") is not None else [])
                    if _local_name(e.tag) in {"AbsoluteSegment", "RelativeSegment"}}
    segments = {}
    _require(isinstance(snapshot.get("segments"), list), t("The memory regions are missing."))
    for record in snapshot["segments"]:
        _require(isinstance(record, dict), t("Invalid memory region."))
        key = record.get("id")
        declaration = declarations.get(key)
        _require(declaration is not None and key not in segments, t("Unknown or duplicate memory region."))
        size = int(declaration.get("Size", "0"))
        start = _segment_start(app, snapshot, record, declaration)
        _require(
            0 < size <= 65536 and 0 <= start < 0x1000000 and start + size <= 0x1000000,
            t("Invalid memory region bounds."),
        )
        _require(
            record.get("size") == size and record.get("address") == start,
            t("The memory region differs from the product description."),
        )
        _require(
            _covered(start, size, read_ranges), t("The memory region is not fully covered by logged read requests.")
        )
        try:
            raw = bytes.fromhex(record["data_hex"])
        except (KeyError, TypeError, ValueError) as error:
            raise SnapshotError(t("Invalid memory data.")) from error
        _require(
            len(raw) == size and hashlib.sha256(raw).hexdigest() == record.get("sha256"),
            t("The memory data is incomplete or the checksum does not match."),
        )
        segments[key] = (start, raw)
    return segments


def _segment_start(app: Application, snapshot: Row, record: Row, declaration) -> int:
    """Absolute segments start at their declared address; relative ones at the base the reading resolved and read."""
    if _local_name(declaration.tag) != "RelativeSegment":
        return int(declaration.get("Address", "-1"))
    index, offset = int(declaration.get("LoadStateMachine", "-1")), int(declaration.get("Offset", "0"))
    base = record.get("base_address")
    _require(
        type(base) is int and base > 0 and record.get("object_reference") == index and record.get("offset") == offset,
        t("The resolution of the relative memory region is missing or does not match."),
    )
    _resolved(app, snapshot, record)
    reference = bytes.fromhex(record.get("reference_hex", ""))
    _require(len(reference) in {2, 4} and int.from_bytes(reference, "big") == base,
             t("The base address of the relative region does not match the reference read."))
    _require(any(r["type"] == "PropertyValueRead" and r.get("object_index") == record["object_index"]
                 and r.get("property_id") == 7 and r.get("start_index") == 1 for r in snapshot["audit"]),
             t("The base address is not covered by a read request."))
    return base + offset


def _covered(start: int, size: int, read_ranges) -> bool:
    """The logged memory reads cover [start, start + size) without a gap."""
    cursor = start
    for low, high in sorted(read_ranges):
        if low <= cursor:
            cursor = max(cursor, high) if high > start else cursor
        elif cursor < start + size:
            break
    return cursor >= start + size


def _verified_properties(app: Application, snapshot: Row) -> dict[tuple, bytes]:
    """(object reference, property id) -> bytes of every captured parameter property, checked against log and hash."""
    properties = {}
    for prop in snapshot.get("properties", []):
        _resolved(app, snapshot, prop)
        key = (prop.get("object_index"), prop.get("property_id"))
        reference = (prop["object_reference"], prop.get("property_id"))
        _require(reference not in properties, t("Duplicate parameter property."))
        data = bytes.fromhex(prop.get("data_hex", ""))
        _require(
            hashlib.sha256(data).hexdigest() == prop.get("sha256"),
            t("The checksum of a parameter property does not match."),
        )
        count = prop.get("count")
        _require(
            type(count) is int
            and 0 <= count <= 4095
            and ((count == 0 and not data) or (count > 0 and len(data) % count == 0)),
            t("The element count of the parameter property does not match the data."),
        )
        cursor = 1
        ranges = sorted(
            (r.get("start_index", 0), r.get("start_index", 0) + r.get("count", 0))
            for r in snapshot["audit"]
            if r["type"] == "PropertyValueRead"
            and (r.get("object_index"), r.get("property_id")) == key
            and r.get("start_index", 0) > 0
        )
        for low, high in ranges:
            if low <= cursor:
                cursor = max(cursor, high)
            elif cursor < count + 1:
                break
        _require(cursor >= count + 1, t("The parameter property is not covered by read requests."))
        properties[reference] = data
    return properties


@dataclass(frozen=True)
class _Captured:
    """What the parameter decoding reads: verified segments, internal segments, parameter properties and the
    parameter kinds this call decodes."""
    segments: dict
    internal: dict
    properties: dict
    kinds: set


def _decode_parameters(node, types, arguments, captured: _Captured, union=None, found=None) -> tuple[dict, dict]:
    """Parameter id -> row and parameter id -> type info of a Parameters element; unions pass their storage on."""
    decoded, infos = found if found is not None else ({}, {})
    for parameter in node if node is not None else []:
        name = _local_name(parameter.tag)
        if name == "Union":
            inner = (_child(parameter, "Memory"), int(parameter.get("SizeInBit", "0")), _child(parameter, "Property"))
            _decode_parameters(parameter, types, arguments, captured, inner, (decoded, infos))
        elif name == "Parameter":
            decoded[parameter.get("Id")], infos[parameter.get("Id")] = _decode_parameter(
                parameter, union, types, arguments, captured
            )
        elif name != "Memory":
            _decode_parameters(parameter, types, arguments, captured, union, (decoded, infos))
    return decoded, infos


def _decode_parameter(parameter, union, types, arguments, captured: _Captured) -> tuple[Row, Row]:
    """Row and type info of one Parameter. `union` is (Memory, SizeInBit, Property) of an enclosing Union or None."""
    union_memory, union_bits, union_property = union or (None, None, None)
    memory, prop = _child(parameter, "Memory"), _child(parameter, "Property")
    in_union = memory is None and prop is None and (union_memory is not None or union_property is not None)
    if in_union:
        memory, prop = union_memory, union_property
    type_node = types.get(parameter.get("ParameterType"))
    definition = type_node[0] if type_node is not None and len(type_node) == 1 else None
    result = {
        "parameter_id": parameter.get("Id"),
        "value": None,
        "status": "unknown",
        "reason": t("No supported memory assignment."),
        "memory_backed": memory is not None or prop is not None,
        "fixed_selector": memory is None
        and prop is None
        and definition is not None
        and _local_name(definition.tag) == "TypeNone",
    }
    info = _type_info(type_node)
    location = memory if memory is not None else prop
    if location is None:
        return result, info
    if definition is None or info["kind"] not in captured.kinds:
        result["reason"] = t("This parameter type is not decoded yet.")
        return result, info
    layout = _field_layout(parameter, info, definition, location, memory, in_union, union_bits, arguments)
    if isinstance(layout, str):
        result["reason"] = layout
        return result, info
    found = _located_bytes(result, memory, prop, layout, captured)
    if found is not None:
        _store_value(result, info, definition, memory, layout, found)
    return result, info


def _field_layout(parameter, info, definition, location, memory, in_union, union_bits, arguments):
    """(offset, bits, bit offset) of the field, or the German reason why its storage is not supported."""
    bits = (
        (16 if info.get("encoding") == "DPT 9" else 32)
        if info["kind"] == "float"
        else int(definition.get("SizeInBit", "0"))
    )
    offset = int(location.get("Offset", "0")) + (int(parameter.get("Offset", "0")) if in_union else 0)
    base_argument = location.get("BaseOffset")
    if base_argument is not None:
        base = arguments.get(base_argument)
        if memory is None or base is None or not 0 <= base < 0x1000000:
            return t("The base of the module parameter cannot be resolved clearly.")
        offset += base
    bit_offset = int(location.get("BitOffset", "0")) + (int(parameter.get("BitOffset", "0")) if in_union else 0)
    if (
        not 0 < bits <= (MAX_TEXT_BITS if info["kind"] == "text" else 64)
        or not 0 <= bit_offset <= 7
        or (bits >= 8 and (bits % 8 or bit_offset))
        or (bits < 8 and bits + bit_offset > 8)
    ):
        return t("Unsupported bit field layout.")
    if offset < 0 or (
        in_union and (int(parameter.get("Offset", "0")) * 8 + int(parameter.get("BitOffset", "0")) + bits > union_bits)
    ):
        return t("Parameter lies outside its union.")
    return offset, bits, bit_offset


def _located_bytes(result: Row, memory, prop, layout, captured: _Captured):
    """(start, raw bytes, property key) the field lies in, or None after setting the reason (or the internal note)."""
    offset, bits, _ = layout
    key = None
    if memory is not None:
        segment = captured.segments.get(memory.get("CodeSegment"))
        if segment is None and memory.get("CodeSegment") in captured.internal:
            _note_internal(result, captured.internal[memory.get("CodeSegment")][1], offset, bits)
            return None
    else:
        key = (int(prop.get("ObjectIndex", "-1")), int(prop.get("PropertyId", "-1")))
        segment = (0, captured.properties[key]) if key in captured.properties else None
    if segment is None:
        result["reason"] = t("This memory region was not read.")
        return None
    if offset + (bits + 7) // 8 > len(segment[1]):
        result["reason"] = t("Parameter lies outside the memory region read.")
        return None
    return segment[0], segment[1], key


def _store_value(result: Row, info: Row, definition, memory, layout, found) -> None:
    """Enter the read bytes, their location and the decoded value (or why it is invalid) into the row."""
    offset, bits, bit_offset = layout
    start, raw, key = found
    width = (bits + 7) // 8
    data = raw[offset:offset + width]
    value = None if info["kind"] == "text" else _number(data, bits, bit_offset, definition)
    result.update(size=width, size_in_bit=bits, bit_offset=bit_offset, raw_hex=data.hex())
    if memory is not None:
        result.update(address=start + offset, code_segment=memory.get("CodeSegment"))
    else:
        result.update(object_index=key[0], property_id=key[1], property_offset=offset)
    if info["kind"] == "text":
        result.update(status="pending_text", text_info=info, reason=None)
        return
    if info["kind"] == "float":
        try:
            value = (
                str(DPT2ByteFloat.from_knx(DPTArray(data)))
                if info["encoding"] == "DPT 9"
                else str(struct.unpack(">f", data)[0])
            )
        except ConversionError:
            result.update(status="invalid", reason=t("The floating-point value read is marked invalid."))
            return
        result["encoding"] = info["encoding"]
    if not _valid_scalar(value, info):
        result.update(
            status="invalid", raw_value=value, reason=t("The value read is not defined for this parameter type.")
        )
        return
    result.update(value=value, status="decoded", reason=None)


def _number(data: bytes, bits: int, bit_offset: int, definition) -> str:
    """The unsigned or two's complement number of the field bits, as text."""
    number = int.from_bytes(data, "big")
    if bits < 8:
        number = (number >> (8 - bit_offset - bits)) & ((1 << bits) - 1)
    if definition.get("Type") == "signedInt" and number & (1 << (bits - 1)):
        number -= 1 << bits
    return str(number)


def _scopes(app: Application, static) -> tuple[list, bool]:
    """(Static, Dynamic, numeric module arguments, id transform) of the program and of every module instance, and
    whether a module stays unresolved (unknown definition or nested modules)."""
    scopes = [(static, _child(app.program, "Dynamic"), {}, lambda key: key)]
    definitions = {e.get("Id"): e for e in _children(_child(app.program, "ModuleDefs"), "ModuleDef")}
    unresolved_modules = False
    dynamic = _child(app.program, "Dynamic")
    for module in (dynamic.iter() if dynamic is not None else []):
        if _local_name(module.tag) != "Module":
            continue
        definition = definitions.get(module.get("RefId"))
        if definition is None:
            unresolved_modules = True
            continue
        numeric = {}
        for arg in _children(module, "NumericArg"):
            try:
                numeric[arg.get("RefId")] = int(arg.get("Value", ""))
            except ValueError:
                pass
        module_dynamic = _child(definition, "Dynamic")
        if any(_local_name(e.tag) == "Module" for e in (module_dynamic.iter() if module_dynamic is not None else [])):
            unresolved_modules = True

        def transform(key, d=definition.get("Id"), m=module.get("Id")):
            return app.instance_id(d, m, key)
        scopes.append((_child(definition, "Static"), module_dynamic, numeric, transform))
    return scopes, unresolved_modules


def _decode_scopes(app: Application, static, scopes, captured: _Captured):
    """Rows with global ids, the choose selectors and per scope (rules, rows, infos) for later derivation rounds."""
    global_types = {e.get("Id"): e for e in _children(_child(static, "ParameterTypes"), "ParameterType")}
    rows, selectors, derivations = [], set(), []
    for scope, scope_dynamic, arguments, transform in scopes:
        types = {
            **global_types,
            **{e.get("Id"): e for e in _children(_child(scope, "ParameterTypes"), "ParameterType")},
        }
        decoded, parameter_infos = _decode_parameters(_child(scope, "Parameters"), types, arguments, captured)
        scope_rows, ref_infos = [], {}
        for ref in _children(_child(scope, "ParameterRefs"), "ParameterRef"):
            result = dict(
                decoded.get(
                    ref.get("RefId"), {"value": None, "status": "unknown", "reason": t("Parameter is missing.")}
                )
            )
            result["id"] = ref.get("Id")
            scope_rows.append(result)
            ref_infos[result["id"]] = parameter_infos.get(ref.get("RefId"), {"kind": "unsupported"})
        rules = static_rules(scope)
        derive(rules, scope_rows, ref_infos)
        derivations.append((rules, scope_rows, ref_infos))
        for result in scope_rows:
            result["id"] = transform(result["id"])
            rows.append(result)
        selectors.update(
            transform(e.get("ParamRefId"))
            for e in (scope_dynamic.iter() if scope_dynamic is not None else [])
            if _local_name(e.tag) == "choose" and e.get("ParamRefId")
        )
    return rows, selectors, derivations


def _describe_rows(app: Application, rows: list[Row], values: dict) -> dict:
    """Name, text, visibility, value source and display text of every row; returns the descriptions by id."""
    by_id = {row["id"]: row for row in describe_parameters(app, baseline=values)}
    for row in rows:
        description = by_id.get(row["id"], {})
        row.update(
            name=description.get("name", ""),
            text=description.get("text", ""),
            visible=description.get("visible", False),
            value_source=_value_source(row),
        )
        if row["value"] is not None:
            row["display"] = next(
                (o["text"] for o in description.get("options", []) if o["value"] == row["value"]), row["value"]
            )
            if description.get("kind") == "duration":
                row["display"] += " s"
    return by_id


def _report(app, snapshot, address, rows, values, by_id, selectors, unresolved_modules, captured: _Captured) -> Row:
    """The decode report: values, rows, visibility reliability, completeness and coverage."""
    ref_rows = {r["id"]: r for r in rows}
    unverified_selectors = sorted(key for key in selectors if key not in values
                                  and not ref_rows.get(key, {}).get("fixed_selector"))
    reliable = not unresolved_modules and not unverified_selectors
    visible = [
        r
        for r in rows
        if r["visible"] and (r.get("memory_backed") or by_id.get(r["id"], {}).get("kind") != "unsupported")
    ]
    referenced = {
        e.get("CodeSegment") for e in app.program.iter() if _local_name(e.tag) == "Memory" and e.get("CodeSegment")
    }
    unread = sorted(referenced - set(captured.segments) - set(captured.internal))
    complete = not unread and reliable and bool(visible) and all(settled(r) for r in visible)
    return {
        "address": address,
        "application": app.id,
        "captured_at": snapshot["finished"],
        "decoder_version": DECODER_VERSION,
        "values": values,
        "parameters": rows,
        "visible_parameters_complete": complete,
        "visibility_reliable": reliable,
        "unverified_selectors": unverified_selectors,
        "unread_segments": unread,
        "internal_segments": sorted(referenced & set(captured.internal)),
        "coverage_complete": not unread,
        "decoded_count": len(values),
        "reference_count": len(rows),
        "script_notes": script_notes(app),
        "written": False,
    }
