"""System 7 absolute MCB allocation, relocated tables and capture evidence."""
import hashlib
from knxplain.products.application import Application, _child, _children, _local_name
from knxplain.configuration.layout import validate_segment_crc
from knxplain.i18n import t


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def table_layout_conflicts(app: Application, tables: dict) -> list[str]:
    static = _child(app.program, "Static")
    declarations = {e.get("Id"): e for e in _children(_child(static, "Code"), "AbsoluteSegment")}
    conflicts = []
    for name, field in (("AddressTable", "address_location"), ("AssociationTable", "association_location")):
        table = _child(static, name)
        segment = declarations.get(table.get("CodeSegment")) if table is not None else None
        if segment is not None and tables.get(field) is not None:
            expected = int(segment.get("Address", "-1")) + int(table.get("Offset", "0"))
            if tables[field] != expected:
                conflicts.append(name)
    return conflicts


def mcb_layout(app: Application, object_index: int) -> list[dict]:
    """One unambiguous ordered, CRC-enabled EEPROM layout of the application."""
    _check(app.mask_version == 0x0705 and type(object_index) is int and 0 <= object_index <= 255,
           t("The memory layout needs an MCB mapping that is not supported yet."))
    static = _child(app.program, "Static")
    declared = _children(_child(static, "Code"), "AbsoluteSegment")
    declarations = {(int(e.get("Address", "-1")), int(e.get("Size", "0"))): e.get("Id") for e in declared}
    _check(len(declarations) == len(declared), t("The product file describes duplicate absolute segment ranges."))
    variants = []
    for procedure in _children(_child(static, "LoadProcedures"), "LoadProcedure"):
        loads = [e for e in procedure if _local_name(e.tag) == "LdCtrlLoadImageProp"
                 and e.get("ObjIdx") == str(object_index) and e.get("PropId") == "27"]
        if not loads:
            continue
        entries = []
        for e in procedure:
            if _local_name(e.tag) != "LdCtrlAbsSegment" or e.get("LsmIdx") != str(object_index):
                continue
            if e.get("SegFlags") != "128":
                continue
            _check(e.get("SegType") == "0" and e.get("MemType") == "3",
                   t("Unsupported segment type in the MCB mapping."))
            address, size, access = int(e.get("Address", "-1")), int(e.get("Size", "0")), int(e.get("Access", "-1"))
            _check(0 <= address < 65536 and 0 < size <= 65536 - address and 0 <= access <= 255,
                   t("Invalid MCB segment bounds."))
            entries.append({"address": address, "size": size, "access": access,
                            "id": declarations.get((address, size)), "mcb_index": len(entries) + 1})
        _check(len(loads) == 1 and int(loads[0].get("Count", "1")) == len(entries) and 0 < len(entries) <= 64,
               t("The MCB order is not unique in the product description."))
        _check(len({e["address"] for e in entries}) == len(entries), t("Duplicate MCB segment addresses."))
        ordered = sorted(entries, key=lambda e: e["address"])
        _check(all(a["address"] + a["size"] <= b["address"] for a, b in zip(ordered, ordered[1:])),
               t("Overlapping MCB segment ranges."))
        if entries not in variants:
            variants.append(entries)
    _check(len(variants) == 1, t("Different memory layout: no unique MCB mapping in the product file."))
    return variants[0]


def validate_mcb_table(app: Application, object_index: int, record: dict) -> dict[str, dict]:
    entries = mcb_layout(app, object_index)
    _check(isinstance(record, dict) and record.get("object_index") == object_index
           and record.get("property_id") == 27 and record.get("data_type") == 24
           and record.get("count") == len(entries), t("The MCB property does not match the product description."))
    try:
        raw = bytes.fromhex(record["data_hex"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(t("Invalid MCB data.")) from error
    _check(len(raw) == len(entries) * 8 and hashlib.sha256(raw).hexdigest() == record.get("sha256"),
           t("The MCB data are incomplete or their checksum does not match."))
    bindings = {}
    for entry in entries:
        offset = (entry["mcb_index"] - 1) * 8
        block = raw[offset:offset + 8]
        _check(int.from_bytes(block[:4], "big") == entry["size"] and block[4] == 0 and block[5] == entry["access"],
               t("The device reports another MCB segment length or access description."))
        if entry["id"] is not None:
            bindings[entry["id"]] = {**entry, "crc16": int.from_bytes(block[6:], "big")}
    return bindings


def bounded_unchecked_segments(app: Application, object_index: int, bindings: dict) -> list[dict]:
    """Bound diagnostic reads of declared EEPROM gaps between two CRC anchors.

    This permits preserving raw bytes, NOT interpreting them or proving their
    restore location. A repeated read is a stability check, not a device CRC.
    """
    declarations = _children(_child(_child(app.program, "Static"), "Code"), "AbsoluteSegment")
    variants = []
    procedures = _child(_child(app.program, "Static"), "LoadProcedures")
    for procedure in _children(procedures, "LoadProcedure"):
        entries = []
        for e in procedure:
            if (_local_name(e.tag) != "LdCtrlAbsSegment" or e.get("LsmIdx") != str(object_index)
                    or e.get("MemType") != "3" or e.get("SegFlags") != "0" or e.get("SegType") != "0"):
                continue
            start, size = int(e.get("Address", "-1")), int(e.get("Size", "0"))
            left = [b for b in bindings.values() if b["address"] + b["size"] == start]
            right = [b for b in bindings.values() if b["address"] == start + size]
            matches = [d for d in declarations if d.get("Address") == str(start) and d.get("Size") == str(size)]
            if 0 < size <= 64 and len(left) == len(right) == len(matches) == 1:
                entries.append({"id": matches[0].get("Id"), "address": start, "size": size,
                                "left_anchor": left[0]["id"], "right_anchor": right[0]["id"]})
        if entries not in variants:
            variants.append(entries)
    return variants[0] if len(variants) == 1 else []


def validate_supplemental_evidence(app: Application, snapshot: dict, bindings: dict) -> None:
    records = snapshot.get("supplemental_segments", [])
    _check(isinstance(records, list), t("Invalid supplemental raw regions."))
    allowed = {e["id"]: e for e in bounded_unchecked_segments(app, snapshot.get("application_object"), bindings)}
    captured = {s["id"] for s in snapshot["segments"]}
    seen = set()
    audit = snapshot["audit"]
    # Both diagnostic reads must be inside the before/after MCB bracket too.
    positions = [i for i, r in enumerate(audit) if r.get("type") == "PropertyDescriptionRead"
                 and r.get("object_index") == snapshot["application_object"] and r.get("property_id") == 27]
    for record in records:
        entry = allowed.get(record.get("id"))
        _check(entry is not None and entry["id"] not in seen and all(record.get(k) == v for k, v in entry.items())
               and {entry["left_anchor"], entry["right_anchor"]} <= captured,
               t("Supplemental raw region without unique bounding CRC segments."))
        seen.add(entry["id"])
        raw = bytes.fromhex(record.get("data_hex", ""))
        _check(len(raw) == entry["size"] and hashlib.sha256(raw).hexdigest() == record.get("sha256")
               and record.get("repeat_hex") == raw.hex() and record.get("mapping_verified") is False,
               t("Supplemental raw region is incomplete or not stable."))
        reads = [i for i, r in enumerate(audit) if r.get("type") == "MemoryRead"
                 and r.get("address") == entry["address"] and r.get("count") == entry["size"]]
        _check(len(positions) >= 2 and len(reads) == 2 and positions[0] < reads[0] < reads[1] < positions[-1],
               t("Supplemental raw region was not read twice within the MCB check."))


def validate_mcb_evidence(app: Application, snapshot: dict) -> dict[str, dict]:
    """Recheck both MCB captures, their read order and their product binding."""
    proof = snapshot.get("layout_validation")
    _check(isinstance(proof, dict) and proof.get("mode") == "mcb_crc16",
           t("Different memory layout without a proven MCB mapping."))
    index = snapshot.get("application_object")
    before, after = proof.get("mcb_before"), proof.get("mcb_after")
    bindings = validate_mcb_table(app, index, before)
    validate_mcb_table(app, index, after)
    _check(before == after, t("The MCB segment description changed during the reading."))
    segments = snapshot.get("segments", [])
    _check(bool(segments), t("No memory regions occupied by the MCB."))
    audit = snapshot["audit"]
    positions = [
        i
        for i, r in enumerate(audit)
        if r.get("type") in {"MemoryRead", "MemoryExtendedRead"}
        and any(
            type(r.get("address")) is int and s["address"] <= r["address"] < s["address"] + s["size"] for s in segments
        )
    ]
    _check(bool(positions), t("The log holds no memory reads of MCB regions."))
    for requests in (audit[:min(positions)], audit[max(positions) + 1:]):
        _check(
            any(
                r.get("type") == "PropertyDescriptionRead"
                and r.get("object_index") == index
                and r.get("property_id") == 27
                for r in requests
            ),
            t("The MCB description was not requested before and after the reading."),
        )
        covered = set()
        for r in requests:
            if r.get("type") == "PropertyValueRead" and r.get("object_index") == index and r.get("property_id") == 27:
                start, count = r.get("start_index"), r.get("count")
                if type(start) is int and type(count) is int and 1 <= start <= before["count"] and 0 < count <= 15:
                    covered.update(range(start, min(start + count, before["count"] + 1)))
        _check(
            covered == set(range(1, before["count"] + 1)),
            t("The MCB table was not fully requested before and after the reading."),
        )
    for segment in segments:
        binding = bindings.get(segment["id"])
        _check(
            binding is not None
            and segment.get("address") == binding["address"]
            and segment.get("size") == binding["size"],
            t("A memory region is not clearly occupied by the MCB."),
        )
        validate_segment_crc(bytes.fromhex(segment["data_hex"]), binding)
    validate_supplemental_evidence(app, snapshot, bindings)
    return bindings
