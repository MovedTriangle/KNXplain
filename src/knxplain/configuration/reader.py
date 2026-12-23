"""Read configuration ranges described by a product database. No write procedures.

Absolute segments, relative segments resolved through PID_TABLE_REFERENCE, and
parameter properties share one acquisition and versioned-storage pipeline.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import uuid

from xknx.exceptions import ManagementConnectionError
from xknx.management.procedures import dmp_interface_object_read_r, dmp_mem_read_r_co
from xknx.management.procedures.device import FREE_ACCESS_KEY
from xknx.telegram import IndividualAddress, apci
from xknx.profile.const import PropertyDataType

from knxplain.products.application import Application, _child, _children, _local_name, is_secure_enabled
from knxplain.devices.reader import access_for, read_device_mask, read_raw_tables, read_application_program
from knxplain.devices.masks.catalog import profile_for_application
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.transport.answers import is_negative_answer
from knxplain.devices.security_mode import (INSTANCE as SECURITY_INSTANCE, OBJECT_TYPE as SECURITY_OBJECT_TYPE,
                                            PROPERTY_ID as SECURITY_PROPERTY_ID, QUERY as SECURITY_QUERY,
                                            is_query as is_security_query, security_record)
from knxplain.devices.masks.system7 import rules as system7_rules
from knxplain.devices.masks.system_b import rules as system_b_rules

from knxplain.configuration.communication_capture import (capture_procedure_memory, capture_table_segments,
                                                          memory_format, pointer_error, with_pointer_segment)
from knxplain.configuration.table_formats.base import dynamic_management
from knxplain.configuration.decoding import decode_snapshot
from knxplain.configuration.layout import validate_segment_crc
from knxplain.configuration.state_evidence import read_state, rules_for
from knxplain.devices.masks.system7.layout import (
    table_layout_conflicts,
    mcb_layout,
    validate_mcb_table,
    bounded_unchecked_segments,
)

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.i18n import Translated, message, t
from knxplain.configuration.object_resolution import ObjectResolver, ObjectTarget

FAMILY_RULES = {'system7': system7_rules, 'system_b': system_b_rules}

MAX_CAPTURE_BYTES = 65536
READ_TIMEOUT = 120
COUNT_FROM_ELEMENT_ONE = "element_1"
READ_APCI = (
    apci.DeviceDescriptorRead,
    apci.PropertyValueRead,
    apci.PropertyDescriptionRead,
    apci.MemoryRead,
    apci.MemoryExtendedRead,
)
_AUDIT_FIELDS = ("address", "count", "interface_object_type", "object_instance", "object_index", "property_id",
                 "start_index", "key")


def compile_read_plan(app: Application) -> dict:
    """Bound the read from declared data ranges, without executing LoadProcedures."""
    try:
        profile_for_application(app).require('configuration')
    except UnsupportedMask as error:
        raise ConfigurationReadError(*error.args) from error
    segments = _plan_segments(app, _child(app.program, "Static"))
    properties = _parameter_properties(app)
    if not segments and not properties:
        raise ConfigurationReadError(t("The product file describes no readable parameter ranges."))
    if sum(s["size"] for s in segments) > MAX_CAPTURE_BYTES:
        raise ConfigurationReadError(t("The configuration ranges exceed the read limit of 64 KiB."))
    load_properties = _load_image_properties(app)
    from knxplain.downloads.evidence import identity_read_targets, reference_read_targets, write_read_targets
    identities, references = identity_read_targets(app), reference_read_targets(app)
    written = sorted(set(write_read_targets(app)) - {*properties, *load_properties, *identities, *references})
    extra = {"write_properties": written} if written else {}
    return {"segments": segments, "properties": sorted(properties), "load_properties": load_properties,
            "resource_properties": identities, "reference_properties": references, **extra,
            "mask": app.mask_version,
            "program": {"manufacturer": int(app.id.split("_", 1)[0][2:], 16),
                        "number": int(app.program.get("ApplicationNumber", "-1")),
                        "version": int(app.program.get("ApplicationVersion", "-1"))}}


def _segment_references(app: Application, static) -> set:
    """Ids of the code segments that the reading must cover."""
    references = {e.get("CodeSegment") for e in app.program.iter() if _local_name(e.tag) == "Memory"}
    references |= {e.get("CodeSegment") for e in static if _local_name(e.tag) == "ComObjectTable"}
    table_segments = {e.get("CodeSegment") for e in static
                      if _local_name(e.tag) in {"AddressTable", "AssociationTable"}}
    allocations = {(e.get("Address"), e.get("Size")) for e in app.program.iter()
                   if _local_name(e.tag) == "LdCtrlAbsSegment" and e.get("MemType") == "3"}
    references |= {e.get("Id") for e in _children(_child(static, "Code"), "AbsoluteSegment")
                   if (e.get("Address"), e.get("Size")) in allocations and e.get("Id") not in table_segments}
    references |= {e.get("Id") for e in _children(_child(static, "Code"), "RelativeSegment")
                   if e.get("Id") not in table_segments}
    references.discard(None)
    return references


def _plan_segments(app: Application, static) -> list:
    references = _segment_references(app, static)
    segments = []
    for segment in _children(static, "Code"):
        for node in segment:
            if node.get("Id") not in references:
                continue
            kind = _local_name(node.tag)
            size = int(node.get("Size", "0"))
            if kind == "AbsoluteSegment":
                start = int(node.get("Address", "-1"))
                if not (0 <= start and 0 < size <= MAX_CAPTURE_BYTES and start + size <= 0x1000000):
                    raise ConfigurationReadError(t("Invalid absolute configuration range."))
                segments.append({"id": node.get("Id"), "kind": "absolute", "address": start, "size": size})
            elif kind == "RelativeSegment":
                index, offset = int(node.get("LoadStateMachine", "-1")), int(node.get("Offset", "0"))
                if not (0 <= index <= 255 and offset >= 0 and 0 < size <= MAX_CAPTURE_BYTES):
                    raise ConfigurationReadError(t("Invalid relative configuration range."))
                segments.append(
                    {"id": node.get("Id"), "kind": "relative", "object_index": index, "offset": offset, "size": size}
                )
            else:
                raise ConfigurationReadError(t("This memory range cannot be resolved safely yet."))
    if references - {s["id"] for s in segments}:
        raise ConfigurationReadError(t("The product file refers to a configuration range that cannot be resolved."))
    return segments


def _parameter_properties(app: Application) -> set:
    properties = set()
    for node in app.program.iter():
        if _local_name(node.tag) != "Property":
            continue
        if node.get("ObjectIndex") is None:
            raise ConfigurationReadError(
                t("A property parameter needs an object resolution that is not supported yet.")
            )
        index, pid = int(node.get("ObjectIndex")), int(node.get("PropertyId", "0"))
        if not (0 <= index <= 255 and 1 <= pid <= 255):
            raise ConfigurationReadError(t("Invalid parameter property."))
        properties.add((index, pid))
    return properties


def _load_image_properties(app: Application) -> list:
    load_properties = sorted(
        {
            (int(e.get("ObjIdx")), int(e.get("PropId")))
            for e in app.program.iter()
            if _local_name(e.tag) == "LdCtrlLoadImageProp"
            and e.get("ObjIdx") is not None
            and e.get("PropId") is not None
        }
    )
    if any(not (0 <= index <= 255 and 1 <= pid <= 255) for index, pid in load_properties):
        raise ConfigurationReadError(t("Invalid load metadata property."))
    return load_properties


class ReadOnlyConnection:
    """Lets only read requests through. A_Authorize with the public free key FFFFFFFFh passes only on request.

    The free key asks which access level an unauthorized session has. Any other key stays blocked,
    so no key is ever tried and no key is written.
    """

    def __init__(self, connection, *, allow_free_authorize=False):
        self.connection = connection
        self.allow_free_authorize = allow_free_authorize
        self.audit = []

    def _allowed(self, payload):
        if type(payload) in READ_APCI:
            return True
        if type(payload) is apci.FunctionPropertyExtStateRead:
            return is_security_query(
                payload.interface_object_type, payload.object_instance, payload.property_id, payload.data
            )
        return (self.allow_free_authorize and type(payload) is apci.AuthorizeRequest
                and payload.key == FREE_ACCESS_KEY)

    async def request(self, payload, **kwargs):
        if not self._allowed(payload):
            raise ConfigurationReadError(t("A bus command that does not read was blocked in the read path."))
        row = {
            "type": type(payload).__name__,
            **{key: getattr(payload, key) for key in _AUDIT_FIELDS if hasattr(payload, key)},
        }
        if type(payload) is apci.FunctionPropertyExtStateRead:
            row["data_hex"] = payload.data.hex()
        self.audit.append(row)
        return await self.connection.request(payload=payload, **kwargs)


async def read_matching_program(conn, profile, expected):
    found = await read_application_program(conn, profile)
    if found is not None and found[1].as_dict() == expected:
        return found[0], found[1].as_dict()
    raise ConfigurationReadError(
        t("The device does not report the application and version that match the product file.")
    )


async def _memory(conn, address, size):
    if not (0 <= address < 0x1000000 and size > 0 and address + size <= 0x1000000):
        raise ConfigurationReadError(t("The resolved memory range is outside the supported address space."))
    if address + size <= 65536:
        return await dmp_mem_read_r_co(conn, address, size)
    data = bytearray()
    while len(data) < size:
        count = min(8, size - len(data))
        start = address + len(data)
        response = (await conn.request(apci.MemoryExtendedRead(address=start, count=count))).payload
        if response.return_code != 0 or response.address != start or len(response.data) != count:
            raise ConfigurationReadError(t("The extended memory read answer is faulty or incomplete."))
        data.extend(response.data)
    return bytes(data)


async def _read_description(conn, index, pid):
    return (
        await conn.request(apci.PropertyDescriptionRead(object_index=index, property_id=pid, property_index=0))
    ).payload


_is_negative_answer = is_negative_answer


async def _element_one_record(conn, index, pid, description, refusal):
    """A single-element property whose element count the device refuses: the value itself, read from element 1.

    Only for a description with exactly one element and a data type that has a size. A failed or wrongly
    sized answer leaves the first refusal (its original text) as the problem. A second negative answer is the
    same refusal again, so it stays the negative answer. Any other failure of the second read is no refusal
    of the access and becomes a plain read problem with the first text."""
    try:
        size = PropertyDataType(description.type_ & 0x3F).size
    except ValueError:
        size = None
    if size is None:
        raise refusal
    try:
        raw = await dmp_interface_object_read_r(conn, index, pid, 1, 1)
    except ManagementConnectionError as error:
        if _is_negative_answer(error):
            raise refusal from error
        raise ConfigurationReadError(message(refusal)) from error
    if len(raw) != size:
        raise ConfigurationReadError(message(refusal))
    return {"object_index": index, "property_id": pid, "count": 1, "data_hex": raw.hex(),
            "data_type": description.type_ & 0x3F, "sha256": hashlib.sha256(raw).hexdigest(),
            "count_source": COUNT_FROM_ELEMENT_ONE}


async def _property(conn, index, pid, *, profile=None, description=None, element_one=False):
    """The property with its value. A description that the caller has read already is not read again.

    element_one: when the device refuses the element count with the negative answer and the property has one
    element, read element 1 instead. The record then carries `count_source`. Only the plan-write targets ask."""
    if description is None:
        description = await _read_description(conn, index, pid)
    if description.property_id != pid or description.max_count > 4095:
        raise ConfigurationReadError(t("The property description is outside the supported range."))
    try:
        count_raw = await dmp_interface_object_read_r(conn, index, pid, 1, 0)
    except ManagementConnectionError as error:
        if not (element_one and description.max_count == 1 and _is_negative_answer(error)):
            raise
        return await _element_one_record(conn, index, pid, description, error)
    count = int.from_bytes(count_raw, "big")
    limit = min(description.max_count, 4095)
    byte_order = "big"
    if profile is not None and profile.mask in {0x0705, 0x07B0}:
        count, byte_order = FAMILY_RULES[profile.family].property_count(count_raw, limit, index, pid)
    if len(count_raw) != 2 or not 0 <= count <= limit:
        raise ConfigurationReadError(
            t(
                'Invalid element count of a parameter property (object {index}, PID {pid}: element 0={element_zero}, '
                'count={count}, maximum={maximum}).',
                index=index,
                pid=pid,
                element_zero=count_raw.hex(),
                count=count,
                maximum=description.max_count,
            ),
            details={
                "code": "property_element_count_invalid",
                "object_index": index,
                "property_id": pid,
                "count_hex": count_raw.hex(),
                "count": count,
                "max_count": description.max_count,
                "data_type": description.type_ & 0x3F,
            },
        )
    try:
        element_size = PropertyDataType(description.type_ & 0x3F).size
    except ValueError:
        element_size = None
    if count > 1 and (element_size is None or count * element_size > MAX_CAPTURE_BYTES):
        raise ConfigurationReadError(t("The size of the parameter property is not safely limited."))
    raw = await dmp_interface_object_read_r(conn, index, pid, count, 1) if count else b""
    if len(raw) > MAX_CAPTURE_BYTES:
        raise ConfigurationReadError(t("The parameter property exceeds the read limit."))
    return {"object_index": index, "property_id": pid, "count": count, "data_hex": raw.hex(),
            "data_type": description.type_ & 0x3F, "sha256": hashlib.sha256(raw).hexdigest(),
            **({"count_byte_order": byte_order} if byte_order != "big" else {})}


async def _identity_property(conn, index, pid, *, profile):
    kind = await dmp_interface_object_read_r(conn,index,1,1,1)
    expected_kind = FAMILY_RULES[profile.family].identity_object_type(index)
    if expected_kind is None or kind != expected_kind.to_bytes(2,'big'):
        raise ConfigurationReadError(
            t("The program resource does not belong to the expected application or interface object type.")
        )
    record = await _property(conn,index,pid,profile=profile)
    if record['data_type'] != 21 or record['count'] != 1 or len(bytes.fromhex(record['data_hex'])) != 5:
        raise ConfigurationReadError(t("The program resource does not have the expected five-byte format."))
    return {**record,'object_reference':index,'object_type':expected_kind}


def _validate_plan(profile, plan):
    kinds = {segment['kind'] for segment in plan['segments']}
    if plan['properties']:
        kinds.add('property')
    if not kinds <= rules_for(profile).PARAMETER_KINDS:
        raise ConfigurationReadError(t("{definition}: The parameter ranges {kinds} do not match the family procedure.",
                                     definition=profile.definition_id, kinds=sorted(kinds)))
    if profile.family in {'system1', 'system2', 'system7'} and any(
        segment['kind'] == 'absolute' and segment['address'] + segment['size'] > 65536 for segment in plan['segments']
    ):
        raise ConfigurationReadError(t("The family memory range exceeds 16 bits."))


@dataclass(frozen=True)
class _Capture:
    """One acquisition: read-only connection, product, mask profile, the growing record and the object resolver."""
    conn: object
    app: Application
    profile: object
    record: dict
    resolver: ObjectResolver

    @property
    def rules(self):
        return rules_for(self.profile)

    async def property(self, target: ObjectTarget, pid, *, element_one=False):
        """The property at the runtime index of `target`. The record names both the reference and the index."""
        index = await self.resolver.runtime_index(target)
        record = await _property(self.conn, index, pid, profile=self.profile, element_one=element_one)
        return {**record, "object_reference": target.reference}

    async def fixed_property(self, index, pid, *, element_one=False):
        """A property at an index that is already resolved (mask SystemProperty resource or a family module)."""
        return await self.property(ObjectTarget(index, "fixed"), pid, element_one=element_one)

    async def reread(self, before, *, element_one=False):
        """The same property again, at the runtime index of its first read."""
        record = await _property(self.conn, before["object_index"], before["property_id"], profile=self.profile,
                                 element_one=element_one)
        return {**record, "object_reference": before["object_reference"]}


async def read_configuration(management, address: str, app: Application, product_sha256: str) -> dict:
    plan = compile_read_plan(app)
    profile = profile_for_application(app)
    record = {"address": address, "application": app.id, "source_sha256": product_sha256,
              "started": datetime.now(timezone.utc).isoformat(), "complete": False, "written": False,
              "segments": [], "properties": [], "audit": [], "read_plan": plan}
    failure = t("Reading aborted.")
    try:
        async with asyncio.timeout(READ_TIMEOUT):
            async with management.connection(IndividualAddress(address)) as connection:
                conn = ReadOnlyConnection(connection, allow_free_authorize=bool(plan.get("write_properties")))
                record["audit"] = conn.audit
                resolver = ObjectResolver.for_capture(access_for(conn), app, profile)
                await _capture(_Capture(conn, app, profile, record, resolver), plan)
    except Exception as error:
        failure, technical = _problem(error)
        record["error"] = str(failure)
        details = dict(error.details or {}) if isinstance(error, ConfigurationReadError) else {}
        if technical is not None:
            details["technical"] = technical
        if details:
            record["error_details"] = details
    finally:
        record["finished"] = datetime.now(timezone.utc).isoformat()
        record["request_counts"] = dict(Counter(row["type"] for row in record["audit"]))
    if not record["complete"]:
        raise ConfigurationReadError(failure, record)
    return record


def _problem(error):
    """The text for the user and the technical text. A translated text stands alone. Any other error gets the general
    text, and its class and message become the technical text."""
    text = message(error)
    if isinstance(text, Translated):
        return text, None
    return t("The device could not be read."), f"{type(error).__name__}: {error}"


async def _capture(c, plan):
    """Every family: identity, state, tables with their memory or object table, parameters, then the same
    identity, tables and state again. Family differences come from the mask file and the family modules."""
    record = c.record
    mask = await read_device_mask(c.conn)
    record["mask"] = f"0x{mask:04X}"
    if mask != plan["mask"]:
        raise ConfigurationReadError(t("The mask version of the device does not match the product file."))
    c.profile.require('configuration')
    _validate_plan(c.profile, plan)
    await _verify_live(c)
    record['mask_family'] = c.profile.family
    if getattr(c.rules, 'MANAGEMENT_STYLE', None) is not None:
        record['management_style'] = c.rules.MANAGEMENT_STYLE
    index, program = await read_matching_program(c.conn, c.profile, plan["program"])
    record["program"], record["application_object"] = program, index
    await read_state(c.conn, c.profile, index, record, 'before')
    await _capture_metadata(c, plan)
    plan, bindings, tables = await _capture_tables(c, plan, index)
    await _capture_segments(c, plan, bindings)
    if c.profile.supports('communication_tables'):
        await capture_procedure_memory(c.conn, c.app, record, memory_read=_memory)
        error = pointer_error(c.app, record)
        if error is not None:
            raise ConfigurationReadError(error)
    for index_prop, pid in plan["properties"]:
        record["properties"].append(await c.property(ObjectTarget(index_prop, "profile"), pid))
    if bindings is not None:
        await _capture_supplemental(c, index, bindings)
    capture_group_objects = getattr(c.rules, 'capture_group_objects', None)
    if capture_group_objects is not None and c.profile.supports('communication_tables'):
        await capture_group_objects(c.resolver.access, record, c.profile, capture_property=c.fixed_property)
    if bindings is not None:
        await _repeat_supplemental(c)
    await _verify_unchanged(c, tables, index, program)
    await _verify_metadata(c)
    if bindings is not None:
        await _verify_mcb(c, index)
    await read_state(c.conn, c.profile, index, record, 'after')
    await _capture_security_mode(c)
    record.update(c.resolver.evidence())
    record["complete"] = True
    record["coverage_complete"] = not bool(plan.get("excluded_segments"))


async def _capture_tables(c, plan, index):
    """The raw tables and their memory. Returns the (possibly narrowed) plan, the MCB bindings and the tables."""
    tables = await read_raw_tables(c.conn, c.profile)
    c.record["tables"] = {"layout": tables.layout, "address_hex": tables.address.hex(),
                          "association_hex": tables.association.hex(), "address_location": tables.address_location,
                          "association_location": tables.association_location,
                          "links": sorted([number, group] for number, group in tables.decode().links)}
    plan, bindings = await _capture_table_memory(c, plan, tables, index)
    c.record["read_plan"] = plan
    return plan, bindings, tables


async def _capture_security_mode(c):
    """Secure-capable products only: the unauthenticated security mode query, last, so a device without the
    service costs no other read. No answer or an unusable answer is stored as unknown, never an aborted capture."""
    if not is_secure_enabled(c.app):
        return
    query = apci.FunctionPropertyExtStateRead(
        SECURITY_OBJECT_TYPE, SECURITY_INSTANCE, SECURITY_PROPERTY_ID, SECURITY_QUERY
    )
    try:
        answer = (await c.conn.request(query)).payload
        if (answer.interface_object_type, answer.object_instance, answer.property_id) != (
                SECURITY_OBJECT_TYPE, SECURITY_INSTANCE, SECURITY_PROPERTY_ID):
            raise ConfigurationReadError(t("The answer does not belong to the security state query."))
        c.record["security_mode"] = security_record(
            getattr(answer.return_code, 'value', answer.return_code), answer.data
        )
    except Exception as error:
        reason, technical = _problem(error)
        c.record["security_mode"] = security_record(None, None, reason=str(reason))
        if technical is not None:
            c.record["security_mode"]["technical"] = technical


async def _verify_live(c):
    """Family-specific live preconditions, e.g. the System 300 descriptor or BCU2 LSM management."""
    verify_live = getattr(c.rules, 'verify_live', None)
    if verify_live is not None:
        await verify_live(access_for(c.conn), c.profile)


async def _capture_metadata(c, plan):
    record = c.record
    record["load_properties"] = []
    record["resource_properties"] = []
    record["metadata_read_errors"] = []
    for prop_index, pid in plan["resource_properties"]:
        try:
            record['resource_properties'].append(
                {'before': await _identity_property(c.conn, prop_index, pid, profile=c.profile)}
            )
        except (ManagementConnectionError, ConfigurationReadError) as error:
            record['metadata_read_errors'].append(_read_error(prop_index, pid, error))
    record["reference_properties"], record["reference_read_errors"] = [], []
    for prop_index, pid in plan["reference_properties"]:
        try:
            record["reference_properties"].append(
                {"before": await c.property(ObjectTarget(prop_index, "profile"), pid, element_one=True)})
        except (ManagementConnectionError, ConfigurationReadError) as error:
            record["reference_read_errors"].append(_read_error(prop_index, pid, error))
    for prop_index, pid in plan["load_properties"]:
        try:
            record["load_properties"].append({"before": await c.property(ObjectTarget(prop_index, "profile"), pid)})
        except (ManagementConnectionError, ConfigurationReadError) as error:
            record["metadata_read_errors"].append(_read_error(prop_index, pid, error))
    await _capture_write_properties(c, plan)


def _read_error(reference, pid, error):
    """A metadata property that could not be read or resolved, under its reference (no runtime index is proven)."""
    return {"object_index": reference, "object_reference": reference, "property_id": pid, "error": message(error)}


async def _capture_write_properties(c, plan):
    """The properties the load plan writes. An unreadable one is recorded with its problem and no value, never
    guessed, and never spoils the reading: it only keeps the modes and the first trial that need it closed.
    Products with nothing to read get no keys, like readings of older versions."""
    if not plan.get("write_properties"):
        return
    record = c.record
    record["session_level"] = await _session_level(c.conn)
    record["write_properties"], record["write_read_errors"] = [], []
    for prop_index, pid in plan["write_properties"]:
        captured, problem = await _read_write_target(c, prop_index, pid)
        if captured is not None:
            record["write_properties"].append(captured)
        else:
            record["write_read_errors"].append(problem)


async def _session_level(conn):
    """The access level of this session, asked once with the public free key (the only key ever sent).
    Lower is more rights. An unanswered, refused or unusable answer is None: the level is not guessed."""
    try:
        answer = (await conn.request(apci.AuthorizeRequest(key=FREE_ACCESS_KEY))).payload
    except ManagementConnectionError:
        return None
    level = getattr(answer, "level", None)
    return level if type(level) is int and 0 <= level <= 15 else None


def _description_fields(description):
    """What the description answer holds, nothing else."""
    fields = {"data_type": description.type_ & 0x3F, "max_count": description.max_count,
              "write_enable": bool(description.type_ & 0x80)}
    access = getattr(description, "access", None)
    if access is not None:
        fields.update(read_level=access >> 4, write_level=access & 0x0F)
    return fields


def _unreadable(reference, pid, error, reason, fields):
    """Keyed by the reference: an unreadable target has no proven runtime index."""
    row = {"object_index": reference, "object_reference": reference, "property_id": pid, "error": message(error),
           "state": "unreadable", "reason": reason}
    return {**row, "description": fields} if fields is not None else row


def _refusal_reason(error, fields, session_level):
    """Only the negative answer says that the access is missing. It does so when the property demands a lower
    level than the session has. Without a known session or read level nothing is claimed."""
    negative = _is_negative_answer(error)
    read_level = fields.get("read_level")
    if negative and session_level is not None and read_level is not None and read_level < session_level:
        return "no_read_access"
    return "read_refused"


async def _read_write_target(c, reference, pid):
    """Read one plan-write target at the runtime index of its profile reference. Returns (record, None) or
    (None, error row), both with the device's description and a named state. A property is `absent` when its
    description says so (no value read then), `no_read_access` when the negative value answer (nr_of_elem 0) meets
    a read level below the session level (lower is more rights), `read_refused` for every other failure, also an
    unresolvable reference, timeouts and an unknown session level. A value of zero elements that was answered
    normally is `empty`, else `captured`."""
    try:
        index = await c.resolver.runtime_index(ObjectTarget(reference, "profile"))
        description = await _read_description(c.conn, index, pid)
    except (ManagementConnectionError, ConfigurationReadError) as error:
        return None, _unreadable(reference, pid, error, "read_refused", None)
    fields = _description_fields(description)
    if description.max_count == 0:
        return None, _unreadable(
            reference, pid, t("According to its description, the property does not exist."), "absent", fields
        )
    try:
        before = await _property(c.conn, index, pid, profile=c.profile, description=description, element_one=True)
    except (ManagementConnectionError, ConfigurationReadError) as error:
        reason = _refusal_reason(error, fields, c.record.get("session_level"))
        return None, _unreadable(reference, pid, error, reason, fields)
    before = {**before, "object_reference": reference}
    return {"before": before, "description": fields, "state": "captured" if before["count"] else "empty"}, None


async def _capture_table_memory(c, plan, tables, index):
    """Table allocations: 0705 by MCB or bracketed product EEPROM extents, other memory formats by the product's
    table code segments. Returns the (possibly narrowed or extended) plan and MCB segment bindings."""
    c.record["table_segments"] = []
    if c.profile.supports('table_allocations'):
        await c.rules.capture_table_segments(
            c.conn, c.app, c.record, tables, plan, memory_read=_memory,
            property_read=dmp_interface_object_read_r, max_capture_bytes=MAX_CAPTURE_BYTES)
        if table_layout_conflicts(c.app, c.record["tables"]):
            return await _mcb_plan(c, plan, index)
        return plan, None
    captured = c.profile.supports('communication_tables') and memory_format(c.app)
    if not (captured and dynamic_management(c.app)) and table_layout_conflicts(c.app, c.record["tables"]):
        raise ConfigurationReadError(t("The table addresses of the product and of the device contradict each other."))
    if captured:
        plan = with_pointer_segment(c.app, plan)
        await capture_table_segments(c.conn, c.app, c.record, tables, plan, memory_read=_memory)
    return plan, None


async def _mcb_plan(c, plan, index):
    mcb_layout(c.app, index)
    before = next(
        (
            p["before"]
            for p in c.record["load_properties"]
            if p["before"]["object_index"] == index and p["before"]["property_id"] == 27
        ),
        None,
    )
    if before is None:
        before = await c.fixed_property(index, 27)
    bindings = validate_mcb_table(c.app, index, before)
    selected, excluded = [], []
    for segment in plan["segments"]:
        binding = bindings.get(segment["id"])
        if (
            segment["kind"] == "absolute"
            and binding is not None
            and all(segment[k] == binding[k] for k in ("address", "size"))
        ):
            selected.append(segment)
        else:
            excluded.append(
                {"id": segment["id"], "reason": t("No unique match through the segment description of the device.")}
            )
    if not selected:
        raise ConfigurationReadError(
            t("The different memory layout has no configuration range that the MCB can prove.")
        )
    c.record["layout_validation"] = {"mode": "mcb_crc16", "mcb_before": before}
    return {**plan, "segments": selected, "excluded_segments": excluded}, bindings


async def _capture_segments(c, plan, bindings):
    for segment in plan["segments"]:
        entry = dict(segment)
        start = segment.get("address")
        if segment["kind"] == "relative":
            index = await c.resolver.runtime_index(ObjectTarget(segment["object_index"], "profile"))
            reference = await dmp_interface_object_read_r(c.conn, index, 7, 1, 1)
            base = int.from_bytes(reference, "big")
            if base in {0, 0xFFFFFFFF} or len(reference) not in {2, 4}:
                raise ConfigurationReadError(t("The device reports no valid base of the relative memory range."))
            start = base + segment["offset"]
            entry.update(base_address=base, reference_hex=reference.hex(), address=start,
                         object_reference=segment["object_index"], object_index=index)
        raw = await _memory(c.conn, start, segment["size"])
        entry.update(data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest())
        c.record["segments"].append(entry)
        if bindings is not None:
            validate_segment_crc(raw, bindings[segment["id"]])


async def _capture_supplemental(c, index, bindings):
    c.record["supplemental_segments"] = []
    for entry in bounded_unchecked_segments(c.app, index, bindings):
        if not {entry["left_anchor"], entry["right_anchor"]} <= {s["id"] for s in c.record["segments"]}:
            continue
        raw = await _memory(c.conn, entry["address"], entry["size"])
        c.record["supplemental_segments"].append({**entry, "data_hex": raw.hex(),
            "sha256": hashlib.sha256(raw).hexdigest(), "mapping_verified": False})


async def _repeat_supplemental(c):
    for entry in c.record["supplemental_segments"]:
        entry["repeat_hex"] = (await _memory(c.conn, entry["address"], entry["size"])).hex()
        if entry["repeat_hex"] != entry["data_hex"]:
            raise ConfigurationReadError(t("A supplemental raw range changed during the reading."))


async def _verify_metadata(c):
    for metadata in c.record["load_properties"]:
        metadata["after"] = await c.reread(metadata["before"])
        if metadata["after"] != metadata["before"]:
            raise ConfigurationReadError(t("The load metadata changed during the reading."))
    for metadata in c.record['resource_properties']:
        before_metadata = metadata['before']
        metadata['after'] = await _identity_property(
            c.conn, before_metadata['object_index'], before_metadata['property_id'], profile=c.profile
        )
        if metadata['after'] != before_metadata:
            raise ConfigurationReadError(t("The program resource changed during the reading."))
    for metadata in c.record["reference_properties"]:
        metadata["after"] = await c.reread(metadata["before"], element_one=True)
        if metadata["after"] != metadata["before"]:
            raise ConfigurationReadError(t("The table reference changed during the reading."))
    for metadata in c.record.get("write_properties", []):
        metadata["after"] = await c.reread(metadata["before"], element_one=True)
        if metadata["after"] != metadata["before"]:
            raise ConfigurationReadError(t("A property that the load plan writes changed during the reading."))


async def _verify_mcb(c, index):
    after = next(
        (
            p["after"]
            for p in c.record["load_properties"]
            if p["after"]["object_index"] == index and p["after"]["property_id"] == 27
        ),
        None,
    )
    if after is None:
        after = await c.fixed_property(index, 27)
    c.record["layout_validation"]["mcb_after"] = after
    validate_mcb_table(c.app, index, after)
    if c.record["layout_validation"]["mcb_before"] != after:
        raise ConfigurationReadError(t("The MCB segment description changed during the reading."))


async def _verify_unchanged(c, tables, index, program):
    if await read_raw_tables(c.conn, c.profile) != tables:
        raise ConfigurationReadError(t("The tables changed during the reading."))
    again = await read_application_program(c.conn, c.profile)
    if again is None or (again[0], again[1].as_dict()) != (index, program):
        raise ConfigurationReadError(t("The program identity changed during the reading."))
    await c.resolver.verify_unchanged()
    await _verify_live(c)


def save_reading(
    profiles_directory: Path, snapshot: dict, app: Application, *, device: dict, activate: bool = True
) -> dict:
    """Keep every acquisition in the log; atomically promote only validated ones into the device profile."""
    from knxplain.devices.keys import reading_name
    from knxplain.devices.profile_store import DeviceProfileStore
    name = reading_name(device)
    address = snapshot["address"]
    if device["individual_address"] != address:
        raise ConfigurationReadError(t("The address of the reading does not match the chosen device."))
    from xknx.exceptions import CouldNotParseAddress
    from xknx.telegram import IndividualAddress
    try:
        canonical = str(IndividualAddress(address)) == address
    except CouldNotParseAddress as error:
        raise ConfigurationReadError(t("Invalid device address.")) from error
    if not canonical:
        raise ConfigurationReadError(t("Invalid device address."))
    decoded = (
        decode_snapshot(app, snapshot, address=address, product_sha256=snapshot["source_sha256"]) if activate else None
    )
    record = {
        "format": "knxplain-device-reading",
        "version": 2,
        "device_id": device["device_id"],
        "profile_name": name,
        "snapshot": snapshot,
    }
    store = DeviceProfileStore(profiles_directory)
    suffix = "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid.uuid4().hex[:8]
    filename = store.log(device, record, name_suffix=suffix).name
    if activate:
        store.write_reading(device, record)
    return {"saved": activate, "snapshot": filename, "decoded": decoded}
