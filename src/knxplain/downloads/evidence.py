"""Read targets and offline validation for profile program-identity resources."""
import hashlib

from xknx.profile.const import PropertyDataType

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.i18n import t
from knxplain.products.application import _child, _children, _local_name, management_model


def outdated_reading() -> str:
    return t("The reading holds no object resolution. Please read the device again.")


def index_mismatch() -> str:
    return t("The runtime index that was read does not match the object resolution of the reading.")


def require_resolution_procedure(app, snapshot):
    """The reading names the procedure of its mask family (configuration/object_resolution.py)."""
    from knxplain.configuration.object_resolution import procedure
    _require(snapshot.get('object_resolution') is not None, outdated_reading())
    _require(snapshot['object_resolution'] == procedure(app)[0],
             t("The procedure of the object resolution does not match the mask of the product file."))


def require_object_resolution(app, snapshot, entry, *, fixed=False):
    """A property record names its reference and the runtime index it was read at; the index follows from the
    reading's resolution evidence. `fixed`: a mask SystemProperty resource, read at its reference."""
    reference, index = entry.get('object_reference'), entry.get('object_index')
    _require(type(reference) is int and type(index) is int, outdated_reading())
    expected = reference if fixed else _resolved_index(app, snapshot, reference)
    _require(index == expected, index_mismatch())


def _resolved_index(app, snapshot, reference):
    from knxplain.configuration.object_resolution import io_list_index, procedure
    from knxplain.transport.apdu import APDUError
    strategy, objects = procedure(app)
    require_resolution_procedure(app, snapshot)
    audit = snapshot.get('audit', [])
    if strategy == 'fixed':
        return reference
    if strategy == 'object_type':
        types = {ref: kind for ref, kind in snapshot.get('object_types', [])}
        _require(reference in types and objects.get(reference, types[reference]) == types[reference]
                 and any(r.get('type') == 'PropertyValueRead' and (r.get('object_index'), r.get('property_id'))
                         == (reference, 1) for r in audit), t("The object type of a reference is not proven."))
        return reference
    io_list = snapshot.get('io_list')
    _require(isinstance(io_list, list) and all(type(t) is int for t in io_list) and reference in objects
             and any(r.get('type') == 'PropertyValueRead' and (r.get('object_index'), r.get('property_id')) == (0, 71)
                     for r in audit), t("The object list of the reading is not proven."))
    try:
        return io_list_index(objects, io_list, reference)
    except APDUError as error:
        raise ValueError(index_mismatch()) from error


def identity_read_targets(app):
    """Only explicitly mapped five-byte System-B program identities (objects 4 and 5 of the SystemB model)."""
    if management_model(app) != 'SystemB':
        return []
    configs = [e for e in _children(app.mask_definition, 'HawkConfigurationData') if e.get('LegacyVersion') is None]
    if len(configs) != 1:
        return []
    targets = []
    for e in _children(_child(configs[0], 'Resources'), 'Resource'):
        if e.get('Name') not in {'ApplicationId', 'PeiprogId'} or 'remote' not in e.get('Access','').split():
            continue
        location, kind = _child(e,'Location'), _child(e,'ResourceType')
        expected_index = '4' if e.get('Name') == 'ApplicationId' else '5'
        if (location is None or kind is None or kind.get('Length') != '5'
                or location.get('AddressSpace') != 'SystemProperty' or location.get('PropertyID') != '13'
                or location.get('StartAddress') != '0' or location.get('InterfaceObjectRef') != expected_index):
            continue
        targets.append((int(location.get('InterfaceObjectRef')),13))
    return sorted(set(targets))


def validated_identity_properties(app, snapshot):
    """Require a stable bracketing read, type/length and request evidence.

    As elsewhere, this validates local acquisition evidence; it is not remote
    attestation. Manufacturer defaults and unrequested properties cannot enter.
    """
    allowed = set(identity_read_targets(app))
    results, seen = [], set()
    audit = snapshot.get('audit', [])
    memory = [i for i,r in enumerate(audit) if r.get('type') in {'MemoryRead','MemoryExtendedRead'}]

    def require(condition, message):
        if not condition:
            raise ValueError(message)

    for capture in snapshot.get('resource_properties', []):
        before, after = capture['before'], capture['after']
        require_object_resolution(app, snapshot, before, fixed=True)
        key = (before.get('object_reference'),before.get('property_id'))  # a fixed position: also the audit index
        require(key in allowed and key not in seen and before == after,
                t("The program resource is not unique, allowed or recorded stably."))
        raw = bytes.fromhex(before['data_hex'])
        require(type(before.get('count')) is int and before['count'] == 1
                and before.get('data_type') == 21 and before.get('object_type') == (3 if key[0] == 4 else 4)
                and len(raw) == 5 and hashlib.sha256(raw).hexdigest() == before.get('sha256'),
                t("The program resource has an invalid object type, size or checksum."))
        descriptions = [i for i,r in enumerate(audit) if r.get('type') == 'PropertyDescriptionRead'
                        and (r.get('object_index'),r.get('property_id')) == key]
        require(
            len(descriptions) >= 2 and (not memory or descriptions[0] < min(memory) and max(memory) < descriptions[-1]),
            t("The program resource was not checked before and after the memory ranges."),
        )
        for low,high in [(descriptions[0],descriptions[-1]),(descriptions[-1],len(audit))]:
            require(any(r.get('type') == 'PropertyValueRead' and (r.get('object_index'),r.get('property_id')) == key
                        and r.get('start_index') == 1 and r.get('count') == 1 for r in audit[low:high]),
                    t("The program resource is not proven by both read accesses."))
        kinds = [
            i
            for i, r in enumerate(audit)
            if r.get('type') == 'PropertyValueRead'
            and r.get('object_index') == key[0]
            and r.get('property_id') == 1
            and r.get('start_index') == 1
            and r.get('count') == 1
        ]
        require(len(kinds) >= 2 and kinds[0] < descriptions[0] < kinds[-1] < descriptions[-1]
                and (not memory or max(memory) < kinds[-1]),
                t("The object type of the program resource is not proven by read accesses."))
        if key[0] == snapshot.get('application_object') and snapshot.get('program'):
            p = snapshot['program']
            expected = p['manufacturer'].to_bytes(2,'big') + p['number'].to_bytes(2,'big') + bytes([p['version']])
            require(raw == expected, t("The program resource contradicts the recorded application id."))
        results.append({**before,'start_index':1,'source':'stable_profile_resource_capture'})
        seen.add(key)
    return results


SECOND_PROGRAM_REF = 5
TABLE_REFERENCE_PID = 7
UNSIGNED_LONG_PDT = 9


def reference_read_targets(app):
    """Table reference (PID 7) of a real second program.

    The parameter modes of a partial download compare it with the device. Products without a second
    program need no reference, a zero reference is allowed there.
    """
    expected = getattr(app, 'download_program_context', {}).get('expected_ap2')
    if not expected or (SECOND_PROGRAM_REF, 13) not in identity_read_targets(app):
        return []
    return [(SECOND_PROGRAM_REF, TABLE_REFERENCE_PID)]


def validated_reference_properties(app, snapshot):
    """Require stable bracketing reads of the table references, with type, width and request evidence."""
    allowed, seen = set(reference_read_targets(app)), set()
    audit = snapshot.get('audit', [])
    for capture in snapshot.get('reference_properties', []):
        before, after = capture['before'], capture['after']
        require_object_resolution(app, snapshot, before)
        key, read = (
            (before['object_reference'], before.get('property_id')),
            (before['object_index'], before.get('property_id')),
        )
        _require(key in allowed and key not in seen and before == after,
                 t("The table reference is not unique, allowed or recorded stably."))
        raw = bytes.fromhex(before['data_hex'])
        # Zero is a valid reading: the program has no memory allocated. Whether it is usable is decided elsewhere.
        _require(before.get('count') == 1 and before.get('data_type') == UNSIGNED_LONG_PDT and len(raw) == 4
                 and int.from_bytes(raw, 'big') < 1 << 24 and hashlib.sha256(raw).hexdigest() == before.get('sha256'),
                 t("The table reference has an invalid type, size, address or checksum."))
        descriptions = _bracketing_descriptions(
            audit, read, t("The table reference was not checked before and after the memory ranges.")
        )
        _require_value_reads(
            audit, descriptions, read, 1, t("The table reference is not proven by both read accesses.")
        )
        seen.add(key)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _bracketing_descriptions(audit, key, message):
    """Audit indexes of the description reads of a property. Two are required, around every memory read."""
    memory = [i for i, r in enumerate(audit) if r.get('type') in {'MemoryRead', 'MemoryExtendedRead'}]
    descriptions = [i for i, r in enumerate(audit) if r.get('type') == 'PropertyDescriptionRead'
                    and (r.get('object_index'), r.get('property_id')) == key]
    _require(
        len(descriptions) >= 2 and (not memory or descriptions[0] < min(memory) and max(memory) < descriptions[-1]),
        message,
    )
    return descriptions


def _require_value_reads(audit, descriptions, key, count, message):
    """A read of all `count` elements from element 1 after each of the first and the last description read."""
    for low, high in [(descriptions[0], descriptions[-1]), (descriptions[-1], len(audit))]:
        _require(any(r.get('type') == 'PropertyValueRead' and (r.get('object_index'), r.get('property_id')) == key
                     and r.get('start_index') == 1 and r.get('count') == count for r in audit[low:high]), message)


def write_read_targets(app):
    """The (object index, property id) pairs that the product's load procedures write with LdCtrlWriteProp.

    The device holds the value a download would replace, so the reading captures it. Only System B products
    qualify: there the ETS load plan addresses interface object properties. A write by object type and occurrence
    gets its profile reference from `targets.resolve_targets`. A write that names neither, or a type the profile
    lacks, cannot be resolved and stays out, so it also stays uncaptured and the guards keep refusing it.
    The index and id ranges are checked like those of the load-image properties.
    """
    if management_model(app) != 'SystemB':
        return []
    from knxplain.downloads.targets import resolve_targets
    writes = [{'operation': 'LdCtrlWriteProp', 'attributes': dict(e.attrib)} for e in app.program.iter()
              if _local_name(e.tag) == 'LdCtrlWriteProp']
    targets = sorted(
        {
            (int(a['ObjIdx']), int(a['PropId']))
            for a in (o['attributes'] for o in resolve_targets(app, writes))
            if a.get('ObjIdx') is not None and a.get('PropId') is not None
        }
    )
    if any(not (0 <= index <= 255 and 1 <= pid <= 255) for index, pid in targets):
        raise ConfigurationReadError(t("Invalid property written by the load plan."))
    return targets


def _length_fits(record, raw):
    """The data length matches the element count, and the element size where the data type has one."""
    count, data_type = record.get('count'), record.get('data_type')
    if type(count) is not int or count < 0 or type(data_type) is not int or not 0 <= data_type < 64:
        return False
    try:
        size = PropertyDataType(data_type).size
    except ValueError:
        size = None
    if size is not None:
        return len(raw) == count * size
    return len(raw) == 0 if count == 0 else len(raw) > 0 and len(raw) % count == 0


def validated_write_properties(app, snapshot):
    """Require stable bracketing reads, a length that fits count and type, and a matching checksum."""
    allowed, seen = set(write_read_targets(app)), set()
    audit = snapshot.get('audit', [])
    for capture in snapshot.get('write_properties', []):
        before, after = capture['before'], capture['after']
        require_object_resolution(app, snapshot, before)
        key, read = (
            (before['object_reference'], before.get('property_id')),
            (before['object_index'], before.get('property_id')),
        )
        _require(key in allowed and key not in seen and before == after,
                 t("A property written by the load plan is not unique, allowed or recorded stably."))
        raw = bytes.fromhex(before['data_hex'])
        _require(_length_fits(before, raw) and hashlib.sha256(raw).hexdigest() == before.get('sha256'),
                 t("A property written by the load plan has an invalid type, count, size or checksum."))
        descriptions = _bracketing_descriptions(
            audit, read, t("A property written by the load plan was not checked before and after the memory ranges."))
        if before['count']:
            _require_value_reads(audit, descriptions, read, before['count'],
                                 t("A property written by the load plan is not proven by both read accesses."))
        _require_state_and_description(capture, before['count'])
        _require_count_source(capture)
        seen.add(key)
    _require_session_level(snapshot)
    _validated_write_read_errors(allowed, seen, snapshot.get('write_read_errors', []), snapshot.get('session_level'))


WRITE_STATES = {'captured', 'empty'}
UNREADABLE_REASONS = {'absent', 'no_read_access', 'read_refused'}
_DESCRIPTION_RANGES = {'data_type': 63, 'max_count': 4095, 'read_level': 15, 'write_level': 15}


def _require_description(description):
    """A stored property description holds only fields the device delivers, each within its range."""
    _require(isinstance(description, dict) and set(description) <= {*_DESCRIPTION_RANGES, 'write_enable'}
             and all(type(description[k]) is int and 0 <= description[k] <= _DESCRIPTION_RANGES[k]
                     for k in description if k in _DESCRIPTION_RANGES)
             and type(description.get('write_enable', False)) is bool,
             t("The stored property description is invalid."))


def _require_count_source(capture):
    """The marker of a value that the reader took from element 1 because the device refuses the element count:
    a single element (the stored description, if any, says the property has one), read at start index 1 (the
    value read check of the bracket already demands that row). Older readings have none."""
    before = capture['before']
    if 'count_source' not in before:
        return
    description = capture.get('description')
    _require(before['count_source'] == 'element_1' and before['count'] == 1
             and (description is None or description.get('max_count') == 1),
             t("The source of the element count of a property written by the load plan does not match its entry."))


def _require_state_and_description(capture, count):
    """Optional state and description of a captured record. Older readings have neither. `captured` needs a
    value, `empty` needs none."""
    if 'description' in capture:
        _require_description(capture['description'])
    if 'state' in capture:
        _require(capture['state'] in WRITE_STATES and (capture['state'] == 'captured') == (count > 0),
                 t("The state of a property written by the load plan does not match its value."))


def _require_session_level(snapshot):
    """The stored session level is None (the query failed) or a level from 0 to 15 that the audit shows the
    free-key query for. Older readings have none."""
    if 'session_level' not in snapshot:
        return
    level = snapshot['session_level']
    _require(level is None or (type(level) is int and 0 <= level <= 15
                               and any(r.get('type') == 'AuthorizeRequest' for r in snapshot.get('audit', []))),
             t("The stored access level of the connection is invalid or not proven by the query."))


def _validated_write_read_errors(allowed, captured, errors, session_level):
    """Every unreadable target is a plan-write target that is neither captured nor listed twice. A stored state
    needs a known reason that the description and the session level support. Older readings have neither state
    nor reason."""
    seen = set()
    for error in errors:
        # An unreadable target has no proven runtime index: it is named by its reference only
        _require(type(error.get('object_reference')) is int and error.get('object_index') == error['object_reference'],
                 outdated_reading())
        key = (error['object_reference'], error.get('property_id'))
        _require(key in allowed and key not in captured and key not in seen and isinstance(error.get('error'), str),
                 t("An unreadable property written by the load plan is not unique or not allowed."))
        seen.add(key)
        if 'description' in error:
            _require_description(error['description'])
        _require(('state' in error) == ('reason' in error)
                 and ('state' not in error or (error['state'] == 'unreadable'
                                               and error['reason'] in UNREADABLE_REASONS)),
                 t("The state of an unreadable property written by the load plan is unknown."))
        _require_reason_fits(error, session_level)


def _require_reason_fits(error, session_level):
    description, reason = error.get('description', {}), error.get('reason')
    _require(reason != 'absent' or description.get('max_count') == 0,
             t("A property reported as absent has elements according to its description."))
    read_level = description.get('read_level')
    _require(
        reason != 'no_read_access'
        or (session_level is not None and read_level is not None and read_level < session_level),
        t(
            "A property reported as unreadable requires no higher level than the connection has, according to its "
            "description."
        ),
    )
