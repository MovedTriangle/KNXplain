"""Compile product/profile load controls to a reviewable OFFLINE program.

There is deliberately no connection, dispatcher or executor in this module.
Runtime allocations remain symbolic: a captured relative base is not a future
download address. Unknown controls/branches and incomplete image bindings block
execution instead of disappearing from the program.
"""
from __future__ import annotations

import base64
import binascii
import hashlib

from knxplain.i18n import t
from knxplain.products.application import Application, _child, _children, _local_name, when_matches
from knxplain.downloads.selection import applies_to, product_context, transform_auto, evaluate_preliminaries
from knxplain.downloads.mask_features import load_controls, profile_procedure

MAX_OPERATIONS = 4096
MAX_IMAGE_BYTES = 65536
MAX_RECIPE_DELAY_MS = 300000  # Local execution bound, not an ETS timing rule.
EFFECTS = {
    **{n: "read" for n in ("LoadImageProp", "LoadImageMem", "LoadImageRelMem", "ReadFunctionProp")},
    **{n: "write" for n in ("WriteProp", "WriteMem", "WriteRelMem", "InvokeFunctionProp")},
    **{n: "compare" for n in ("CompareProp", "CompareMem", "CompareRelMem")},
    **{n: "allocate" for n in ("AbsSegment", "RelSegment", "MaxLength")},
    **{n: "state" for n in ("Load", "Unload", "LoadCompleted", "TaskSegment", "TaskPtr", "TaskCtrl1", "TaskCtrl2")},
    **{n: "control" for n in ("Connect", "Disconnect", "Restart", "Delay", "MapError", "ProgressText",
                              "SetControlVariable", "ClearCachedObjectTypes", "DeclarePropDesc", "ClearLCFilterTable")},
}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(attributes, name, default=None, maximum=0xFFFFFFFF):
    value = attributes.get(name, default)
    _require(
        value is not None and str(value).isascii() and str(value).isdigit(),
        t("Invalid load attribute {name}.", name=name),
    )
    value = int(value)
    _require(0 <= value <= maximum, t("Load attribute {name} is outside the value range.", name=name))
    return value


def delay_milliseconds(attributes):
    """ADM1_Delay uses UInt16 milliseconds (ETS SDK Delay.MilliSeconds)."""
    _require(set(attributes) <= {'MilliSeconds', 'AppliesTo'}, t("Unknown Delay attributes."))
    return _number(attributes, 'MilliSeconds', maximum=65535)


def progress_context(attributes):
    """Keep unresolved progress IDs visible; they never become device calls."""
    _require(set(attributes) <= {'TextId', 'MessageRef', 'AppliesTo'}, t("Unknown ProgressText attributes."))
    result = {}
    if 'TextId' in attributes:
        result['text_id'] = _number(attributes, 'TextId')
    if 'MessageRef' in attributes:
        _require(isinstance(attributes['MessageRef'], str) and 0 < len(attributes['MessageRef']) <= 1024,
                 t("Invalid progress reference."))
        result['message_ref'] = attributes['MessageRef']
    return result


def encode_load_event(operation: str, attributes: dict) -> dict | None:
    """Encode the 10-byte event DATA of DMP_LoadStateMachineWrite_RCo_IO.

    Management Procedures v02.01.02 §3.31.3, PDF pp. 138–142. This is
    neither an APDU nor a transport request. LSM -> interface object resolution,
    property-description checks and response/state handling remain runtime work.
    Task descriptors depend on generated image metadata and stay unresolved.
    """
    events = {"LdCtrlUnload":4, "LdCtrlLoad":1, "LdCtrlLoadCompleted":2}
    payload = None
    if operation in events:
        payload = bytes([events[operation]]) + bytes(9)
    elif operation == "LdCtrlRelSegment":
        size = _number(attributes,"Size")
        mode = _number(attributes,"Mode",maximum=1)
        fill = _number(attributes,"Fill",maximum=255)
        payload = b'\x03\x0b' + size.to_bytes(4,'big') + bytes([mode,fill,0,0])
    elif operation == "LdCtrlAbsSegment":
        address = _number(attributes,"Address",maximum=65535)
        size = _number(attributes,"Size",maximum=65535)
        _require(size > 0 and address + size <= 65536, t("Absolute load allocation exceeds the address space."))
        segment_type = _number(attributes,"SegType",maximum=1)
        access = _number(attributes,"Access",maximum=255)
        memory_type = _number(attributes,"MemType",maximum=3)
        flags = _number(attributes,"SegFlags",maximum=128)
        _require(memory_type in {1,2,3} and flags in {0,128}, t("Reserved memory attributes in load allocation."))
        payload = (
            bytes([3, segment_type])
            + address.to_bytes(2, 'big')
            + size.to_bytes(2, 'big')
            + bytes([access, memory_type, flags, 0])
        )
    if payload is None:
        return None
    return {"procedure":"DMP_LoadStateMachineWrite_RCo_IO", "property_id":5, "start_index":1, "count":1,
            "target":{"kind":"runtime_lsm_object", "lsm_index":_number(attributes,"LsmIdx",maximum=255)},
            "data_hex":payload.hex(), "object_resolved":False, "response_validation_required":True}


_PROGRAM_IDENTITY = "13"  # PID 13 InlineData of a mask procedure is a placeholder for the program identity


def _inline_property_write(op: dict) -> bool:
    """ETS writes the InlineData of a mask procedure WriteProp as given (like InlineData WriteMem/WriteRelMem). Program
    identity placeholders (PID 13) are bound by the identity rules instead."""
    return (op["operation"] == "LdCtrlWriteProp" and "inline_data_hex" in op
            and op["attributes"].get("PropId") != _PROGRAM_IDENTITY)


def manufacturer_background(app: Application) -> dict:
    """Decode the manufacturer's background separately from captured device data."""
    static = _child(app.program, "Static")
    records, total = [], 0
    for node in _child(static, "Code") if _child(static, "Code") is not None else []:
        data, mask = _child(node, "Data"), _child(node, "Mask")
        if data is None:
            continue
        size = _number(node.attrib, "Size", maximum=MAX_IMAGE_BYTES)
        _require(size > 0, t("Empty manufacturer base image."))
        _require(all(len("".join((e.text or "").split())) <= 4 * ((size + 2) // 3)
                     for e in (data, mask) if e is not None), t("Manufacturer base image is encoded too large."))
        try:
            raw = base64.b64decode("".join((data.text or "").split()), validate=True)
            mask_raw = base64.b64decode("".join((mask.text or "").split()), validate=True) if mask is not None else None
        except (ValueError, binascii.Error) as error:
            raise ValueError(t("Invalid Base64 data in the manufacturer base image.")) from error
        _require(
            len(raw) == size and (mask_raw is None or len(mask_raw) == size),
            t("Manufacturer Data/Mask do not fit the segment size."),
        )
        total += size
        _require(total <= MAX_IMAGE_BYTES, t("Manufacturer base image exceeds the supported limit."))
        records.append({"id": node.get("Id"), "kind": _local_name(node.tag), "size": size,
                        "data_hex": raw.hex(), "mask_hex": mask_raw.hex() if mask_raw is not None else None,
                        "sha256": hashlib.sha256(raw).hexdigest(), "source": "manufacturer_background"})
    options = _child(static, "Options")
    return {
        "segments": records,
        "pre_ets4_style": app.program.get("PreEts4Style") == "true",
        "inactive_parameter_rule": "background"
        if app.program.get("PreEts4Style") == "true"
        else "requires_native_rules",
        "options": {
            k: v
            for k, v in (options.attrib.items() if options is not None else [])
            if k in {"DownloadInvisibleParameters", "DownloadInactiveParameters"}
        },
        "device_values": False,
        "applied_to_snapshot": False,
    }


def _absolute_sources(image: dict) -> list[dict]:
    """Image segments plus the table extents of the full capture (product code segments or, under dynamic table
    management, device-located extents), each under its own id.

    Table segments with MCB or product-EEPROM extents (BIM M112) reach the device through absolute transfers
    instead (downloads/absolute.py)."""
    tables = [dict(s, id=f"captured-table-{s['object_index']}") for s in image.get("table_segments", [])
              if s.get("extent_source") in {"product_code_segment", "device_pointer"}]
    return image.get("segments", []) + tables


def _compile_source_plan(
    app: Application,
    image: dict,
    *,
    mode: str = "full",
    values: dict | None = None,
    partial_context: dict | None = None,
    observations: dict | None = None,
    _source_only=False,
) -> dict:
    """Resolve profile merges and bind audited image ranges without bus access."""
    _require(mode in {"full", "par", "grp", "par,grp"}, t("Download variant not supported."))
    static = _child(app.program, "Static")
    procedures = _children(_child(static, "LoadProcedures"), "LoadProcedure")
    style = app.program.get("LoadProcedureStyle", "DefaultProcedure")
    selector_policy = {} if _source_only else image.get('load_context', {}).get('load_selector_values', {})
    from knxplain.downloads.policy import validate_selector_policy
    values, selector_states = validate_selector_policy(app, selector_policy, values or {})
    context = product_context(app)
    if partial_context is not None:
        context.update(partial_context)
    emitter = _Emitter(
        app, style, mode, values, selector_states, context, _procedure_templates(procedures), _source_only
    )
    if not _source_only:
        from knxplain.downloads.modules import templates as instantiate_modules
        emitter.module_templates, module_blockers = instantiate_modules(app, image, values)
        emitter.blockers.extend(module_blockers)
    selected = _select_procedure(app, image, style, procedures, mode, emitter.blockers)
    if selected is not None:
        emitter.emit(selected, "product" if style == "ProductProcedure" else "profile")
    _unused_merges(app, emitter, _source_only)
    operations, blockers, records = emitter.operations, emitter.blockers, []
    if not _source_only:
        from knxplain.downloads.targets import resolve_targets
        operations = resolve_targets(app, operations)
        from knxplain.downloads.load_rules import normalize_controls
        operations,records=normalize_controls(app,image,operations,partial_parameters='par' in mode.split(','))
    _check_recipe(operations, blockers)
    # Bind explicit relative transfers to symbolic bases. NEVER emit a captured
    # absolute address for a future relative allocation.
    segments, state_machines = _absolute_sources(image), bool(load_controls(app))
    for pos, op in enumerate(operations):
        _bind_operation(op, pos, segments, state_machines, blockers, _source_only)
    result = _plan_result(app, style, mode, operations, emitter, selected)
    if not _source_only:
        result['recipe_semantics']='ets6.4.8718.0'
        result['native_execution_preparation']=records
        if mode == 'full' and emitter.selection:
            result['conditional_selection'] = emitter.selection
        if selector_policy:
            result['load_selector_policy'] = [{'id': k, 'value': v, 'source': 'explicit_download_policy',
                                               'device_value_reconstructed': False}
                                              for k, v in sorted(selector_policy.items())]
    if mode != 'full':
        _partial_result(app, result, mode, emitter, context, observations)
    return result


def _procedure_templates(procedures) -> dict:
    templates = {}
    for p in procedures:
        key = p.get("MergeId")
        _require(key not in templates, t("Ambiguous manufacturer load procedure."))
        templates[key] = p
    return templates


def _select_procedure(app, image, style, procedures, mode, blockers):
    """The product's own procedure, the mask profile procedure for merged/default styles, or None (blocked)."""
    if style == "ProductProcedure":
        _require(len(procedures) == 1 and procedures[0].get("MergeId") is None, t("No unique product load procedure."))
        if mode != "full":
            blockers.append({"code": "product_partial_procedure_not_defined"})
        return procedures[0]
    if style in {"DefaultProcedure", "MergedProcedure"}:
        selected = profile_procedure(app, image, mode, blockers)
        if style == "DefaultProcedure" and procedures:
            blockers.append({"code": "product_controls_without_merge_style"})
        return selected
    blockers.append({"code": "unknown_load_procedure_style", "style": style})
    return None


class _Emitter:
    """Unrolls a load procedure like ETS: merges insert product and module templates, choose keeps only the branch of a
    known selector value, AppliesTo and TransformAuto select the controls of the download mode."""

    def __init__(self, app, style, mode, values, selector_states, context, templates, source_only):
        self.app, self.style, self.mode, self.values, self.selector_states = app, style, mode, values, selector_states
        self.context, self.templates, self.source_only = context, templates, source_only
        self.module_templates, self.operations, self.blockers, self.merges, self.selection = {}, [], [], [], []
        self.visited = 0

    def skip(self, name, attrs, source, rule, **extra):
        self.selection.append(
            {'operation': name, 'attributes': attrs, 'source': source, 'selected': False, 'rule': rule, **extra}
        )

    def emit(self, container, source, stack=(), depth=0):
        _require(depth <= 16, t("Load procedure is nested too deep."))
        for node in container:
            self.visited += 1
            _require(self.visited <= MAX_OPERATIONS, t("Too many load instructions."))
            name, attrs = _local_name(node.tag), dict(node.attrib)
            if not applies_to(attrs.get("AppliesTo", "auto"), self.mode):
                if self.mode != 'full':
                    self.skip(name, attrs, source, 'AppliesTo')
                continue
            if name == "LdCtrlMerge":
                self.merge(attrs, stack, depth)
            elif name in {"choose", "Choose"}:
                self.choose(node, name, attrs, source, stack, depth)
            else:
                self.control(node, name, attrs, source, stack)

    def merge(self, attrs, stack, depth):
        key = attrs.get("MergeId")
        _require(key is not None and key not in stack, t("Cyclic or invalid load procedure link."))
        entry = self.templates.get(key) if self.style == "MergedProcedure" else None
        self.merges.append({"id":key, "inserted":entry is not None})
        if entry is not None:
            self.emit(entry, "product", (*stack, key), depth + 1)
        for module_entry, instance, offset in self.module_templates.get(key, []):
            self.merges.append({'id':key, 'inserted':True, 'instance':instance, 'offset':offset})
            self.emit(module_entry, instance, (*stack, key), depth + 1)

    def choose(self, node, name, attrs, source, stack, depth):
        key = attrs.get("ParamRefId", attrs.get("RefId"))
        if self.selector_states.get(key, {}).get('active') is False:
            self.skip(name, attrs, source, 'explicit_policy_inactive_selector')
            return
        if key not in self.values:
            self.blockers.append({"code": "unknown_load_selector", "id": key})
            self.operations.append({"operation":name, "attributes":attrs, "effect":"unresolved", "source":source})
            return
        branches = [e for e in node if e.get("test") is not None and when_matches(e.get("test"), self.values[key])]
        if not branches:
            branches = [e for e in node if e.get("default") == "true"]
        _require(len(branches) <= 1, t("Ambiguous selection branch of the load procedure."))
        if branches:
            self.emit(branches[0], source, stack, depth + 1)
        elif self.source_only:
            self.blockers.append({"code":"load_selector_without_matching_branch", "id":key})
        else:
            # ETS removes the choose and inserts only matching/default
            # items. A known value with no matching branch inserts none.
            self.skip(name, attrs, source, 'known_selector_without_matching_branch', value=self.values[key])

    def control(self, node, name, attrs, source, stack):
        effect = EFFECTS.get(name.removeprefix("LdCtrl"))
        if effect is None:
            self.blockers.append({"code": "unsupported_load_control", "operation": name})
        for key, maximum in (("ObjIdx",255), ("LsmIdx",255), ("PropId",255), ("ObjType",65535),
                             ("Occurrence",255), ("Count",65535), ("StartElement",4095),
                             ("Address",0xFFFFFF), ("Offset",0xFFFFFFFF), ("Size",0xFFFFFFFF),
                             ("Access",255), ("MemType",255), ("SegFlags",255), ("SegType",255),
                             ("Mode",255), ("Fill",255)):
            if key in attrs:
                _number(attrs,key,maximum=maximum)
        op = {"operation": name, "attributes":attrs, "effect":effect or "unresolved",
              "source":source, "merge_path":list(stack)}
        if len(node):
            op["handlers"] = [{"operation":_local_name(e.tag), "attributes":dict(e.attrib)} for e in node]
        if "InlineData" in attrs:
            try:
                raw = bytes.fromhex(attrs["InlineData"])
            except ValueError as error:
                raise ValueError(t("Invalid InlineData of the load procedure.")) from error
            _require(len(raw) <= MAX_IMAGE_BYTES, t("InlineData exceed the supported limit."))
            op["inline_data_hex"] = raw.hex()
        if (
            attrs.get("AppliesTo", "auto") == "auto"
            and self.mode != "full"
            and not self.auto_transform(op, name, attrs, source)
        ):
            return
        self.operations.append(op)

    def auto_transform(self, op, name, attrs, source) -> bool:
        """TransformAuto of a partial mode: False drops the control, a string blocks, a dict replaces it."""
        decision = transform_auto(self.app, name, attrs, self.mode, self.context)
        self.selection.append({'operation': name, 'attributes': attrs, 'source': source,
                               'selected': decision if type(decision) is bool else None,
                               'rule': 'TransformAuto', 'unresolved': decision if isinstance(decision, str) else None})
        if decision is False:
            return False
        if isinstance(decision, str):
            self.blockers.append({'code': decision, 'operation': name})
        elif isinstance(decision, dict):
            op['transformed_from'] = {'operation':name, 'attributes':attrs}
            op['operation'], op['attributes'] = decision['operation'], decision['attributes']
            op['effect'] = EFFECTS[decision['operation'].removeprefix('LdCtrl')]
        return True


def _unused_merges(app, emitter: _Emitter, source_only: bool) -> None:
    """Product merges no profile step inserted: another mode's merge in a partial plan, else a blocker."""
    used = {m["id"] for m in emitter.merges if m["inserted"]}
    if emitter.style == "MergedProcedure":
        for key in emitter.templates.keys() - used:
            if emitter.mode != 'full' and any(
                n.get('MergeId') == key
                for c in _children(app.mask_definition, 'HawkConfigurationData')
                if c.get('LegacyVersion') is None
                for p in _children(_child(c, 'Procedures'), 'Procedure')
                if p.get('ProcedureType') == 'Load'
                for n in p.iter()
                if _local_name(n.tag) == 'LdCtrlMerge'
            ):
                emitter.skip('LdCtrlMerge', {'MergeId': key}, 'product', 'other_profile_mode')
                continue
            emitter.blockers.append({"code":"unreferenced_product_merge", "id":key})
    if source_only and any(
        _local_name(e.tag) == "LoadProcedures"
        for d in _children(_child(app.program, "ModuleDefs"), "ModuleDef")
        for e in d.iter()
    ):
        emitter.blockers.append({"code":"module_load_procedures_not_compiled"})
    for key in emitter.module_templates.keys() - {m['id'] for m in emitter.merges}:
        emitter.blockers.append({'code':'unreferenced_product_merge', 'id':key})


def _check_recipe(operations, blockers) -> None:
    """Total delay within the local limit, valid progress texts, no control with handlers."""
    delay_total = 0
    for op in operations:
        if op['operation'] == 'LdCtrlDelay':
            delay_total += delay_milliseconds(op['attributes'])
            _require(delay_total <= MAX_RECIPE_DELAY_MS, t("Total recipe wait time exceeds the local limit."))
        if op['operation'] == 'LdCtrlProgressText':
            progress_context(op['attributes'])
        if op.get('handlers'):
            blockers.append({'code':'load_control_handlers_not_compiled','operation':op['operation']})


def _bind_operation(op, pos, segments, state_machines, blockers, source_only) -> None:
    """Index, load event, property request and memory image bindings of one operation."""
    op["index"] = pos
    name, attrs = op["operation"], op["attributes"]
    if state_machines and "LsmIdx" in attrs:
        event = encode_load_event(name, attrs)
        if event is not None:
            op["load_event"] = event
    if name in {"LdCtrlLoadImageProp", "LdCtrlWriteProp", "LdCtrlCompareProp"}:
        _property_request(op, pos, blockers)
    if name == 'LdCtrlWriteRelMem' and 'inline_data_hex' in op:
        size, offset = _number(attrs, 'Size'), _number(attrs, 'Offset', 0)
        _require(len(bytes.fromhex(op['inline_data_hex'])) == size, 'Relative InlineData size mismatch')
        op['target'] = {'kind':'runtime_table_reference', 'object_index':_number(attrs, 'ObjIdx', maximum=255)}
        op['image_bindings'] = [{'offset':offset, 'size':size, 'data_hex':op['inline_data_hex']}]
    if (
        name in {"LdCtrlWriteRelMem", "LdCtrlWriteMem", "LdCtrlCompareMem", "LdCtrlCompareRelMem"}
        and "inline_data_hex" not in op
    ):
        _memory_bindings(op, pos, segments, blockers)
    if source_only and name == "LdCtrlAbsSegment" and attrs.get("MemType") == "3":
        # Allocation itself is not a memory write. The implicit ETS image
        # transfer phase must be resolved separately, not invented here.
        blockers.append({"code":"implicit_segment_transfer_not_compiled", "index":pos})


def _property_request(op, pos, blockers) -> None:
    name, attrs = op["operation"], op["attributes"]
    target = op.get("source_target", attrs)  # the type target a resolved reference came from
    op["property_request"] = {"object_index":int(attrs["ObjIdx"]) if "ObjIdx" in attrs else None,
        "object_type":int(target["ObjType"]) if "ObjType" in target else None,
        "occurrence":int(target.get("Occurrence", "0")), "property_id":_number(attrs,"PropId",maximum=255),
        "start_index":_number(attrs,"StartElement",1,4095), "count":_number(attrs,"Count",1,65535)}
    if op["property_request"]["count"] == 0:
        # 17B0 mask procedure: WriteProp PID 53 Count="0"; what a zero-element write sends is not documented
        blockers.append({"code":"property_write_without_elements", "index":pos})
    if name == "LdCtrlLoadImageProp":
        op["result"] = "update_image_from_device"
    if (
        op["source"] == "profile"
        and name in {"LdCtrlWriteProp", "LdCtrlCompareProp"}
        and "prepared_data_hex" not in op
        and not _inline_property_write(op)
    ):
        blockers.append({"code":"profile_image_property_unbound", "index":pos})


def _memory_bindings(op, pos, segments, blockers) -> None:
    """Bind a memory transfer to the image segments it covers; gaps and overlaps are blockers."""
    name, attrs = op["operation"], op["attributes"]
    relative = name.endswith('RelMem')
    start = _number(attrs, "Offset" if relative else "Address", 0)
    size = _number(attrs, "Size")
    index = _number(attrs, "ObjIdx", maximum=255) if relative and "ObjIdx" in attrs else None
    bindings = []
    for s in segments:
        if relative and (s.get("kind") != "relative" or s.get("object_index") != index):
            continue
        if not relative and s.get("kind") == "relative":
            continue
        if not relative and s.get('address_space', 'Standard') != attrs.get('AddressSpace', 'Standard'):
            continue
        low = s.get("offset",0) if relative else s["address"]
        high = low + s["size"]
        a,b = max(start,low),min(start+size,high)
        if a < b:
            bindings.append({"source_segment":s["id"], "offset":a, "size":b-a,
                             "data_hex":bytes.fromhex(s["data_hex"])[a-low:b-low].hex()})
            if 'write_mask_hex' in s:
                from knxplain.downloads.resources import write_mask
                bindings[-1]['write_mask_hex'] = write_mask(s, s['size'])[a-low:b-low].hex()
    op["image_bindings"] = bindings
    op["target"] = {"kind":"runtime_table_reference" if relative else "absolute_memory", "object_index":index}
    if not relative and attrs.get('AddressSpace', 'Standard') != 'Standard':
        # e.g. the router filter memory `LcFilter`; ordinary memory services never serve it
        op["target"]["address_space"] = attrs['AddressSpace']
    cursor, covered = start, 0
    for binding in sorted(bindings, key=lambda b:b["offset"]):
        low, high = binding["offset"], binding["offset"] + binding["size"]
        covered += max(0, high - max(low, cursor))
        cursor = max(cursor, high)
    if covered != size:
        blockers.append({"code":"incomplete_transfer_image", "index":pos, "requested_size":size,
                         "bound_bytes":covered})
    if sum(b["size"] for b in bindings) != covered:
        blockers.append({"code":"overlapping_transfer_sources", "index":pos})


def _plan_result(app, style, mode, operations, emitter: _Emitter, selected) -> dict:
    blockers = emitter.blockers
    return {"format":"knxplain-offline-load-program", "version":1, "style":style, "mode":mode,
            "master_data_sha256":app.master_data_sha256, "operations":operations, "merges":emitter.merges,
            "instruction_graph_complete":selected is not None and not any(b["code"] in {
                "unsupported_load_control", "unknown_load_selector", "product_controls_without_merge_style",
                "load_selector_without_matching_branch", "load_control_handlers_not_compiled",
                "unreferenced_product_merge", "module_load_procedures_not_compiled",
                "module_load_context_missing",
                "product_partial_procedure_not_defined", "partial_auto_transform_unsupported",
                "partial_object_type_unresolved", "partial_ap2_context_unknown"} for b in blockers),
            "blockers":blockers, "executable":False, "written":False}


def _partial_result(app, result, mode, emitter: _Emitter, context, observations) -> None:
    """Selection, context and the preliminaries of a partial mode (identity of the expected application)."""
    result['partial_selection'] = emitter.selection
    result['partial_context'] = context
    if observations is None:
        emitter.blockers.append({'code': 'partial_preliminaries_required'})
        return
    try:
        expected = {'manufacturer': int(app.id.split('_', 1)[0][2:], 16),
                    'number': int(app.program.get('ApplicationNumber')),
                    'version': int(app.program.get('ApplicationVersion'))}
        result['preliminaries'] = evaluate_preliminaries(mode=mode, expected_ap1=expected,
            context=context, observed=observations)
        if result['preliminaries']['decision'] != 'partial':
            emitter.blockers.append({'code': 'partial_preliminaries_failed'})
    except (TypeError, ValueError):
        emitter.blockers.append({'code': 'partial_expected_identity_unresolved'})


def compile_load_plan(app,image,*,mode='full',values=None,partial_context=None,observations=None):
    """Compile current ETS semantics before resource binding, in one pipeline."""
    return _compile_source_plan(app,image,mode=mode,values=values,
        partial_context=partial_context,observations=observations)
