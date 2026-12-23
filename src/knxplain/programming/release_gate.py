"""Offline hardware-release evidence derived from product and device data. Never grants writes.

Source observations, recipe selection and compiler limitations are separate.
No evidence flags from an archive/report are treated as hardware authorization.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import zipfile

from knxplain.devices.identity import serial_hex
from knxplain.products.application import Application, _child, _local_name
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.path import gateway_lines_clear
from knxplain.downloads.plan import compile_load_plan
from knxplain.diagnostics.download_reference import crc_observations
from knxplain.i18n import t, using_language
from knxplain.downloads.runtime import PropertyDescription, PropertyDataLengthError
from knxplain.configuration.crc import convention_evidence
from knxplain.configuration.state_evidence import LOADED
from knxplain.transport.restart import basic_restart_contract
from knxplain.downloads.system_b import prepare_mcb_recipe


BASELINE_MAX_AGE = timedelta(hours=24)
BASELINE_MIN_CAPTURES = 2
BASELINE_REASONS = {
    'archive_capture_too_old': (
        'The archive source capture is older than the allowed baseline age or lies in the future.'
    ),
    'incomplete_capture': 'A recent capture has incomplete coverage, read errors or a write marker.',
    'single_capture': 'Fewer than two independent recent captures of the device exist.',
    'captures_differ': 'Recent captures differ in identity, memory, load control, plan-write properties or tables.',
    'unreadable_capture': 'A recent capture lacks fields needed for the comparison.',
}


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def _baseline_key(snapshot):
    """Content that must stay equal between two captures of one stable device."""
    return json.dumps({
        'identity': [snapshot['address'], snapshot['application'], snapshot['mask'], snapshot['program']],
        'segments': [(row['id'], row['sha256']) for row in snapshot['segments']],
        'properties': [(row['object_reference'], row['property_id'], row['sha256']) for row in snapshot['properties']],
        'load': [(row['before']['sha256'], row['after']['sha256']) for row in snapshot.get('load_properties', [])],
        # An older reading has none: it counts as an empty list, so it never matches a capture that holds them.
        'plan_writes': _property_records(snapshot, 'write_properties'),
        # Plan C5 (26 November 2026): identity and reference properties count as well; older readings without them
        # differ from captures with them, so a real job needs a fresh reading.
        'resources': _property_records(snapshot, 'resource_properties'),
        'references': _property_records(snapshot, 'reference_properties'),
        'load_state': [snapshot.get('application_load_state_before'), snapshot.get('application_load_state_after')],
        'tables': snapshot.get('tables'),
        'group_object_table': (snapshot.get('group_object_table') or {}).get('sha256')}, sort_keys=True)


def _property_records(snapshot, key):
    """Order-free (reference, property id, hash before, hash after) of a list of before/after property records."""
    return sorted(((row['before']['object_reference'], row['before']['property_id'], row['before']['sha256'],
                    row['after']['sha256']) for row in snapshot.get(key, [])), key=json.dumps)


def _usable_capture(snapshot):
    return (snapshot.get('complete') is True and snapshot.get('coverage_complete') is True
            and not snapshot.get('written') and not snapshot.get('metadata_read_errors'))


def _recent_captures(snapshot, readings, now, since=None):
    """Archive capture first; readings with the same start time are the same capture. With `since`, a capture
    started before the last real write of the device describes an overwritten state and does not count (A5)."""
    captures = {snapshot['started']: snapshot}
    for reading in readings:
        if reading.get('complete') is False:
            continue  # an aborted reading holds no comparable content (A5 Step 3: stopped at a missing IO list)
        captures.setdefault(reading['started'], reading)
    first = datetime.fromisoformat(since) if since else None
    return {started: item for started, item in captures.items()
            if timedelta(0) <= now - datetime.fromisoformat(item['finished']) <= BASELINE_MAX_AGE
            and (first is None or datetime.fromisoformat(started) >= first)}


def last_write(trials):
    """Start of the readback after the latest real job that wrote; without a readback, its last report update."""
    times = [(trial.get('verified_reading') or {}).get('started') or trial.get('updated_at')
             for trial in trials if trial.get('write_attempted')]
    times = [value for value in times if value]
    return max(times, key=datetime.fromisoformat) if times else None


def assess_baseline(snapshot, readings=(), now=None, *, since=None):
    """Judge from data whether the archive source is a fresh, repeatable capture. Reads no device."""
    now = now or datetime.now(timezone.utc)
    try:
        recent = _recent_captures(snapshot, readings, now, since)
    except (KeyError, TypeError, ValueError):  # a capture without a usable start or end time proves nothing
        recent = None
    if recent is None:
        recent, reason = {}, 'unreadable_capture'
    elif snapshot['started'] not in recent:
        reason = 'archive_capture_too_old'
    elif not all(_usable_capture(item) for item in recent.values()):
        reason = 'incomplete_capture'
    elif len(recent) < BASELINE_MIN_CAPTURES:
        reason = 'single_capture'
    else:
        try:
            keys = {_baseline_key(item) for item in recent.values()}
        except (KeyError, TypeError):
            keys, reason = None, 'unreadable_capture'
        else:
            reason = 'captures_differ' if len(keys) > 1 else None
    return {'fresh': reason is None, 'reason': reason or 'identical_recent_captures',
            'recent_captures': len(recent), 'max_age_hours': BASELINE_MAX_AGE.total_seconds() / 3600,
            'min_captures': BASELINE_MIN_CAPTURES, 'capture_started': sorted(recent)}


@dataclass(frozen=True)
class GateEvidence:
    """Data the gate may use to lift a blocker. Without it every blocker stays closed."""
    readings: tuple = ()
    serial_number: str | None = None
    identity: dict | None = None
    path: dict | None = None  # path_capacity of a read-only preflight (downloads.path.summarize_path)
    trials: tuple = ()  # report.json of real jobs with their stored readings (real_job_trials)
    gateway: dict | None = None  # endpoint of the active tunnel; path and transport evidence count only for it
    device_id: str | None = None

    @classmethod
    def from_project(cls, project, device_id, readings=(), *, jobs_folder=None, path=None, gateway=None):
        """Take the stored serial identity of a project device (ProjectStore.data and read_project format).

        The project's application id is not used: the project file can be outdated and the device data wins.
        Real job reports come from the job folders of the device, the path from the caller's preflight.
        """
        device = project['devices'][device_id]
        return cls(tuple(readings), device.get('knx_serial_number'), device.get('knx_identity'), path,
                   real_job_trials(jobs_folder, device_id), gateway, device_id)


def _read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def real_job_trials(folder, device_id):
    """report.json of the device's real jobs with the readings before and after. Unreadable jobs are skipped."""
    trials = []
    for report_path in sorted(folder.glob('*/report.json')) if folder is not None and folder.is_dir() else []:
        report = _read_json(report_path)
        if not isinstance(report, dict) or report.get('device_id') != device_id or report.get('simulated') is not False:
            continue
        verified = _read_json(report_path.parent / 'verified-reading.json')
        source = _read_json(report_path.parent / 'source.json')
        try:
            candidate = (report_path.parent / 'candidate.zip').read_bytes()
        except OSError:
            candidate = None
        trials.append({**report, 'before_reading': _read_json(report_path.parent / 'before.json'),
                       'verified_reading': verified.get('snapshot') if isinstance(verified, dict) else None,
                       'candidate_archive': candidate,
                       'candidate_language': source.get('language') if isinstance(source, dict) else None})
    return tuple(trials)


def _candidate_context(report):
    """Offline context of the job's own candidate, or None when the candidate is not the approved archive.

    The offline execution of the same archive builds the same candidate and accepts every download mode.
    """
    from knxplain.programming.job import context_for
    try:
        if sha256(report['candidate_archive']) != report['archive_sha256']:
            return None  # the candidate is not the archive the job was approved for
        return context_for(report['candidate_archive'], report['parameters'], report['serial_number'],
                           simulated=True, download_mode=report.get('download_mode', 'full'))
    except Exception:  # any unreadable record simply proves nothing
        return None


def _matches(context, reading, *, desired):
    """Check a stored reading against the candidate again (desired: its image, else its source state); stored flags
    alone prove nothing."""
    from knxplain.programming.job import check_snapshot
    try:
        check_snapshot(context, reading, desired=desired)
    except Exception:  # any unreadable or differing record simply proves nothing
        return False
    return True


def _endpoint(path):
    local = path.get('local_interface')
    return local.get('endpoint') if isinstance(local, dict) else None


def _path_is_direct_line(path):
    """Re-check what downloads.path.summarize_path writes for a verified same-line path (decisions E5, K12).

    Tunnel address, router address and the description's router address must be recorded, agree and
    leave no coupler candidate towards the target.
    """
    budget = path.get('usable_download_budget')
    return (path.get('route_verified') is True and path.get('status') == 'direct_line'
            and path.get('session_consistent') is True and path.get('candidates') == []
            and path.get('address_conflict') is False
            and gateway_lines_clear(path.get('local_interface'), path.get('target_address'))
            and type(budget) is int and budget == path.get('observed_minimum'))


def path_proven(path, address, now, gateway=None):
    """The observed active path counts for the very device and gateway and only while the observation is fresh.

    A bare route_verified flag is not enough: every invariant of the same-line proof is checked again.
    """
    if (not isinstance(path, dict) or not _path_is_direct_line(path) or path.get('target_address') != address
            or gateway is None or _endpoint(path) != gateway):
        return False
    try:
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(path['finished'])
    except (KeyError, TypeError, ValueError):
        return False
    return timedelta(0) <= age <= BASELINE_MAX_AGE


def _identity_problem(snapshot, evidence, now):
    observed = evidence.identity
    if not observed or not evidence.serial_number:
        return 'no_identity_observation'
    try:
        value = serial_hex(bytes.fromhex(evidence.serial_number))
        probe = observed['serial_address_read']
        confirmed = (observed['complete'] is True and observed['read_only'] is True
                     and observed['written'] is False and observed['count_hex'] == '0001'
                     and observed['serial_number'] == value == observed['serial_repeat_hex']
                     == observed['serial_after_probe_hex']
                     and probe['status'] == 'confirmed_at_expected_address'
                     and probe['addresses'] == [observed['address']])
        bound = (observed['address'] == snapshot['address'] and observed['program'] == snapshot['program']
                 and observed['mask'].lower() == snapshot['mask'].lower())
        age = now - datetime.fromisoformat(observed['finished'])
    except (KeyError, TypeError, ValueError, AttributeError):
        return 'unreadable_identity'
    if not confirmed:
        return 'identity_not_confirmed'
    if not bound:
        return 'identity_differs_from_archive'
    return None if timedelta(0) <= age <= BASELINE_MAX_AGE else 'identity_too_old'


def assess_identity(snapshot, evidence, now=None):
    """Device binding: one serial answered at the archive address with the archive mask and program."""
    reason = _identity_problem(snapshot, evidence, now or datetime.now(timezone.utc))
    return {'proven': reason is None, 'reason': reason or 'serial_confirmed_at_expected_address',
            'serial_number': evidence.serial_number}


PRODUCT_LIMITATION = ('The device does not report the application hash suffix. Equal manufacturer, number, '
                      'version and mask do not prove an identical memory layout.')


def assess_product_id(app, snapshot):
    """Product binding from device data: the reported program and mask equal those of the product file."""
    try:
        product = {'manufacturer': int(app.id.split('_', 1)[0][2:], 16),
                   'number': int(app.program.get('ApplicationNumber')),
                   'version': int(app.program.get('ApplicationVersion'))}
        reported, mask = dict(snapshot['program']), int(snapshot['mask'], 16)
    except (KeyError, TypeError, ValueError, AttributeError):
        reason = 'unreadable_program'
        product = reported = None
    else:
        reason = ('device_program_differs_from_product' if reported != product
                  else 'device_mask_differs_from_product' if mask != app.mask_version else None)
    return {'proven': reason is None, 'reason': reason or 'device_program_and_mask_match_product',
            'device_program': reported, 'product_program': product, 'product_application': app.id,
            'limitation': PRODUCT_LIMITATION}


PARTIAL_MODES = ('par', 'grp', 'par,grp')
FIRST_TRIAL_WAIVED = ('RETENTION_AND_BASE', 'COMPLETION', 'REAL_TRANSPORT', 'PARTIAL_SELECTION')  # decision E3


def _same_device(report, image, device_id, serial_number):
    """Decision E4: device id, serial, mask and program of a successful, settled real job."""
    after, source = report.get('verified_reading'), image['source_snapshot']
    return (report.get('simulated') is False and report.get('status') == 'completed' and report.get('success') is True
            and report.get('verified') is True and report.get('hardware_verified') is True
            and report.get('state_uncertain') is False and bool(serial_number) and device_id is not None
            and report.get('serial_number') == serial_number and report.get('device_id') == device_id
            and isinstance(after, dict) and str(after.get('mask')).lower() == source['mask'].lower()
            and after.get('program') == source['program'])


def _serial_confirmed(identity, serial_number):
    return (isinstance(identity, dict) and identity.get('serial_number') == serial_number
            and (identity.get('serial_address_read') or {}).get('status') == 'confirmed_at_expected_address')


def _layout(snapshot):
    return [(row.get('id'), row.get('address'), row.get('base_address'), row.get('size'))
            for row in snapshot.get('segments', [])]


def _trial_codes(report, serial_number, gateway, before_is_source):
    after, before = report['verified_reading'], report.get('before_reading')
    codes = set()
    if (
        gateway is not None
        and report.get('endpoint') == gateway
        and report.get('connection_epoch') not in {None, 'None'}
        and all(
            _serial_confirmed(report.get(key), serial_number)
            for key in ('identity_before_capture', 'identity_after_capture')
        )
    ):
        codes.add('REAL_TRANSPORT')
    if report.get('restart_dispatched') is True and after.get('application_load_state_before') == \
            after.get('application_load_state_after') == LOADED:
        codes.add('COMPLETION')
    if before_is_source and _layout(before) == _layout(after):
        codes.add('RETENTION_AND_BASE')
    if report.get('download_mode') in PARTIAL_MODES:
        codes.add('PARTIAL_SELECTION:' + report['download_mode'])
    return codes


def trial_proves(report: dict, image: dict, *, device_id=None, serial_number=None, gateway=None) -> frozenset[str]:
    """Hardware evidence a completed real job of the same device gives (decision E4).

    REAL_TRANSPORT needs the gateway of the current tunnel and a confirmed serial before and after. COMPLETION needs
    the dispatched restart and Loaded states in the verified reading; the job sets verified only after the fresh
    reading equals its image. RETENTION_AND_BASE needs unchanged segment base addresses; the verification covers the
    unwritten regions; the stored reading before the write must be the candidate's source state (plan C5). A partial
    job adds PARTIAL_SELECTION:<mode>.
    """
    try:
        if not _same_device(report, image, device_id, serial_number):
            return frozenset()
        with using_language(report.get('candidate_language')):
            context = _candidate_context(report)
            if context is None or not _matches(context, report['verified_reading'], desired=True):
                return frozenset()
            before = report.get('before_reading')
            before_is_source = isinstance(before, dict) and _matches(context, before, desired=False)
        return frozenset(_trial_codes(report, serial_number, gateway, before_is_source))
    except (KeyError, TypeError, AttributeError):
        return frozenset()


def _trial_evidence(evidence, image):
    rows = [(report, trial_proves(report, image, device_id=evidence.device_id, serial_number=evidence.serial_number,
                                  gateway=evidence.gateway)) for report in evidence.trials if isinstance(report, dict)]
    return [{'job_id': report.get('job_id'), 'endpoint': report.get('endpoint'), 'proves': sorted(codes)}
            for report, codes in rows if codes]


def proven_partial_modes(evidence: GateEvidence, image: dict) -> frozenset[str]:
    """Partial modes a completed real job of the same device proved (PARTIAL_SELECTION:<mode>, decision E4)."""
    return frozenset(code.split(':', 1)[1] for row in _trial_evidence(evidence, image) for code in row['proves']
                     if code.startswith('PARTIAL_SELECTION:'))


def _catalog(product, application):
    from xml.etree import ElementTree as E
    result = []
    for name in product.namelist():
        if not name.endswith('/Hardware.xml'):
            continue
        raw = product.read(name)
        for hardware in E.fromstring(raw).iter():
            if _local_name(hardware.tag) != 'Hardware' or not hardware.get('Id'):
                continue
            mappings = [node for node in hardware.iter() if _local_name(node.tag) == 'Hardware2Program'
                        and any(_local_name(ref.tag) == 'ApplicationProgramRef' and ref.get('RefId') == application
                                for ref in node.iter())]
            for mapping in mappings:
                result.append({'member': name, 'member_sha256': sha256(raw),
                    'hardware': dict(hardware.attrib), 'hardware_to_program': dict(mapping.attrib),
                    'products': [dict(node.attrib) for node in hardware.iter() if _local_name(node.tag) == 'Product'],
                    'loaded_image_present': bool(mapping.get('LoadedImage')),
                    'checksums_present': bool(mapping.get('CheckSums'))})
    return result


def inspect_release_evidence(raw: bytes, evidence: GateEvidence | None = None, now=None, *, first_hardware_trial=False):
    """Reverify archive and emit an inert evidence inventory and gates.

    Four blockers follow the data and open only when it proves them:
    FRESH_BASELINE (recent identical captures, needs evidence), HARDWARE_IDENTITY
    (serial, mask and program confirmed at the archive address, needs evidence),
    PRODUCT_ID_EQUIVALENCE (the program and mask the device reported equal
    those of the product file, taken from the archive itself) and ACTIVE_PATH
    (a verified path observed for this archive's address over the active gateway).
    REAL_TRANSPORT, COMPLETION and RETENTION_AND_BASE open only by completed real
    jobs of the same device (trial_proves). A first hardware trial (decision E3)
    waives the four hardware-evidence blockers; USER_WRITE_APPROVAL stays closed.
    """
    evidence = evidence or GateEvidence()
    image, contract = archive_input(raw)
    from knxplain.configuration.image import IMAGE_VERSION
    if contract is None or image['version'] != IMAGE_VERSION or image['parameters'] or image['changes']:
        raise ValueError(t("The evidence gate requires an unchanged System B restore archive with a contract."))
    snapshot = image['source_snapshot']
    baseline = assess_baseline(snapshot, evidence.readings, now, since=last_write(evidence.trials))
    identity = assess_identity(snapshot, evidence, now)
    app, catalog, app_sha, product_bytes = _archive_product(raw, image)
    product_id = assess_product_id(app, snapshot)
    allocations, pid27 = _recipe_inventory(app)
    modes = _mode_diagnostics(app, image)
    try:
        crc = crc_observations(image)
    except ValueError as error:  # the capture has no complete MCB evidence: say so instead of inventing any
        crc = {'status': 'unavailable', 'reason': str(error)}
    hardware_type = next((dict(p) for p in snapshot.get('properties', [])
                          if (p['object_index'], p['property_id']) == (0, 78)), None)
    trials = _trial_evidence(evidence, image)
    proven = {
        code
        for code, check in (
            ('FRESH_BASELINE', baseline['fresh']),
            ('HARDWARE_IDENTITY', identity['proven']),
            ('PRODUCT_ID_EQUIVALENCE', product_id['proven']),
            ('ACTIVE_PATH', path_proven(evidence.path, image['address'], now, evidence.gateway)),
        )
        if check
    } | {code for row in trials for code in row['proves']}
    waived = set(FIRST_TRIAL_WAIVED) if first_hardware_trial else set()
    return {
        'format': 'knxplain-real-profile-evidence',
        'version': 1,
        'offline_only': True,
        'address': image['address'],
        'application': app.id,
        'mask': snapshot['mask'],
        'archive_sha256': sha256(raw),
        'image_sha256': image['sha256'],
        'snapshot_sha256': image['snapshot_sha256'],
        'product_sha256': sha256(product_bytes),
        'application_member_sha256': app_sha,
        'master_data_sha256': app.master_data_sha256,
        'historical_capture': {
            'started': snapshot.get('started'),
            'finished': snapshot.get('finished'),
            'program': snapshot['program'],
            'application_object': snapshot['application_object'],
            'hardware_type': hardware_type,
            'fresh': baseline['fresh'],
        },
        'baseline_assessment': baseline,
        'identity_assessment': identity,
        'product_id_assessment': product_id,
        'catalog': catalog,
        'catalog_is_not_device_attestation': True,
        'recipe_allocations': allocations,
        'pid27_recipe': pid27,
        'mode_diagnostics': modes,
        'verified_archived_full_plan': {
            'resource_binding_complete': image['bound_load_plan']['resource_binding_complete'],
            'instruction_graph_complete': image['bound_load_plan']['instruction_graph_complete'],
            'blockers': image['bound_load_plan']['blockers'],
            'note': (
                'Already bound unchanged full candidate; separate from the unbound mode diagnostics. Not real '
                'execution approval.'
            ),
        },
        'partial_bypasses_pid27': modes['par']['pid27_write_count'] == 0,
        'pid27_wire_lengths_valid': all(row['wire_length_validation']['valid'] for row in pid27),
        'crc_observations': crc,
        'crc_algorithm_conventions': convention_evidence(),
        'basic_restart_contract': basic_restart_contract(),
        'selected_execution_crc': None,
        'prepared_pid27_write_bytes': [row['prepared_write_bytes'] for row in pid27],
        'mcb_lifecycle': dict(MCB_LIFECYCLE),
        'resolved_source_rules': ['PID27_REPRESENTATION', 'CRC_SOURCE_CONFLICT', 'MCB_LAYOUT_BINDING'],
        'partial_requirements': _partial_requirements(app),
        'trial_evidence': trials,
        'partial_selection_proven': sorted(
            {code.split(':', 1)[1] for code in proven if code.startswith('PARTIAL_SELECTION:')}
        ),
        'first_hardware_trial': bool(first_hardware_trial),
        'waived_for_first_hardware_trial': sorted(waived),
        'blockers': [
            {'code': code, 'reason': reason}
            for code, reason in _gate_reasons(identity, product_id, baseline)
            if code not in proven | waived
        ],
        'real_profile_ready': False,
        'hardware_verified': False,
        'spec_conformant': False,
        'transport_binding': None,
        'download_ready': False,
        'restore_ready': False,
        'written': False,
    }


def _archive_product(raw: bytes, image: dict):
    """(application, catalog, application member hash, product bytes) of the product file inside the archive."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        product_bytes = archive.read('product.knxprod')
    with zipfile.ZipFile(io.BytesIO(product_bytes)) as product:
        app = Application.from_archive(product, image['application'])
        catalog = _catalog(product, app.id)
        app_member = app.id.split('_', 1)[0] + '/' + app.id + '.xml'
        app_sha = sha256(product.read(app_member))
    return app, catalog, app_sha, product_bytes


def _recipe_inventory(app) -> tuple[list, list]:
    """Relative segment allocations and PID 27 writes of the product's load procedures (inert, not device proof)."""
    allocations, pid27 = [], []
    for node in _child(_child(app.program, 'Static'), 'LoadProcedures'):
        for control in node.iter():
            name = _local_name(control.tag)
            if name == 'LdCtrlRelSegment':
                allocations.append({'merge_id': node.get('MergeId'), 'attributes': dict(control.attrib),
                                    'source': 'embedded_product_xml', 'device_behavior_proven': False})
            if name == 'LdCtrlWriteProp' and control.get('PropId') == '27':
                pid27.append(_pid27_row(node, control))
    return allocations, pid27


def _pid27_row(node, control) -> dict:
    payload = bytes.fromhex(control.get('InlineData', ''))
    count = int(control.get('Count', '1'))
    description = PropertyDescription(int(control.get('ObjIdx')), 27, 0, 24, True, 4095, 15, 15)
    try:
        validation = description.validate_write_data(payload, count)
    except PropertyDataLengthError as error:
        validation = error.as_dict()
    prepared = prepare_mcb_recipe(payload, count=count)
    wire_validation = description.validate_write_data(prepared, count)
    return {'merge_id': node.get('MergeId'), 'attributes': dict(control.attrib),
            'inline_bytes': len(payload), 'inline_sha256': sha256(payload),
            'start_element': int(control.get('StartElement', '1')),
            'count_source': 'explicit' if control.get('Count') is not None else 'default_1',
            'raw_wire_length_validation': validation,
            'wire_length_validation': wire_validation,
            'applies_to': control.get('AppliesTo', 'auto'),
            'prepared_write_bytes': len(prepared), 'prepared_data_hex': prepared.hex(),
            'preparation_authority': 'ETS6.4.8718.0 bounded recipe prefix; not raw wire truncation'}


def _mode_diagnostics(app, image) -> dict:
    """Unbound compilation of every download mode, for diagnosis only."""
    modes = {}
    for mode in ('full', 'par', 'grp', 'par,grp'):
        plan = compile_load_plan(app, image, mode=mode)
        operations = plan['operations']
        modes[mode] = {
            'operation_count': len(operations),
            'compiler_blocker_counts': dict(Counter(row['code'] for row in plan['blockers'])),
            'allocations': [dict(op['attributes']) for op in operations if op['operation'] == 'LdCtrlRelSegment'],
            'pid27_write_count': sum(
                op['operation'] == 'LdCtrlWriteProp' and op['attributes'].get('PropId') == '27' for op in operations
            ),
            'pid7_compare_objects': [
                int(op['attributes']['ObjIdx'])
                for op in operations
                if op['operation'] == 'LdCtrlCompareProp' and op['attributes'].get('PropId') == '7'
            ],
            'executable': False,
            'view': 'diagnostic_unbound_compilation_not_a_transfer_plan',
        }
    return modes


def _gate_reasons(identity, product_id, baseline) -> list[tuple[str, str]]:
    return [
        (
            'HARDWARE_IDENTITY',
            'Device binding unproven (serial, mask and program at the archive address): ' + identity['reason'],
        ),
        (
            'PRODUCT_ID_EQUIVALENCE',
            'Complete project/product application ids not proven equal, numeric version equality is insufficient: '
            + product_id['reason'],
        ),
        (
            'PARTIAL_SELECTION',
            'Partial selection and local execution are tested; fresh real baselines and hardware partial execution '
            'remain unproven.',
        ),
        ('FRESH_BASELINE', 'No fresh stable acquisition proven: ' + BASELINE_REASONS.get(baseline['reason'], '')),
        (
            'RETENTION_AND_BASE',
            'System B specifies Mode=0 as keep memory contents; actual content/base retention for this device remains '
            'unproven.',
        ),
        (
            'ACTIVE_PATH',
            'No observed active path over the active gateway: the target must sit on the gateway line without coupler '
            'candidates, '
            'with local and target capacity read in one session, observed within the baseline age. Over couplers it '
            'stays closed.',
        ),
        (
            'COMPLETION',
            'Loaded-state/MCB and local reconnect-readback rules are implemented; real adapter execution and device '
            'evidence are still unbound.',
        ),
        (
            'REAL_TRANSPORT',
            'UDP tunnel, connected exchanges and Basic Restart are implemented and loopback-tested; actual gateway '
            'binding, active path and hardware behavior remain unproven.',
        ),
        ('USER_WRITE_APPROVAL', 'No concrete real write/restart operation has been authorized.'),
    ]


MCB_LIFECYCLE = {'crc_owner': 'device_on_loaded', 'host_crc_required_before_write': False,
                 'range_binding': 'current_PID7_plus_preceding_sizes',
                 'source': 'Resources4.2.27; ETS6.4.8718.0 static implementation',
                 'hardware_verified': False}


def _partial_requirements(app) -> dict:
    return {
        'source': 'Configuration Procedures v02.01.01 §§3.5.1.2, 3.5.3; additional KNXplain safety policy',
        'profile_mask': f'0x{app.mask_version:04X}',
        'source_scopes': [
            {
                'section': '3.5.1.2',
                'scope': 'System B',
                'rule': 'Mode=0 keeps allocated memory contents; unsuccessful allocation returns a zero base.',
                'directly_applicable_to_profile': True,
            },
            {
                'section': '3.5.3',
                'scope': 'System B',
                'rule': (
                    'Partial AP download includes load-state/allocation steps, CRC comparison and completion; it is '
                    'not synonymous with differential transfer.'
                ),
                'directly_applicable_to_profile': True,
            },
            {
                'section': '3.9.3.6',
                'scope': 'Mask 57B0h only',
                'rule': 'parameter-partial procedure and its same-base/pre-download checks.',
                'directly_applicable_to_profile': False,
                'use': 'Comparison only; not a normative 07B0 profile binding',
            },
        ],
        'check_lists_authority': (
            'Conservative KNXplain gates informed by sources; not a verbatim universal KNX sequence.'
        ),
        'checks_before_mutation': [
            'Loaded and matching application IDs',
            'Current CRC versus trusted baseline',
            'Hardware/product/profile binding',
            'Known active path and capacity',
        ],
        'checks_after_allocation_before_memory_write': [
            'Allocation succeeded',
            'Same base and bounded size',
            'Do-not-fill preserves physical memory',
        ],
        'on_mismatch': 'Stop; no automatic full download, reset, parameter default or CRC-rule substitution',
    }


class ReleaseBlocked(ValueError):
    def __init__(self, report):
        self.report = report
        super().__init__('Hardware release real execution blocked before transport binding: ' +
                         ', '.join(row['code'] for row in report['blockers']))


def require_release(raw, evidence: GateEvidence | None = None, now=None, *, first_hardware_trial=False):
    """Regenerate the gate; stored success flags cannot authorize a connection."""
    report = inspect_release_evidence(raw, evidence, now, first_hardware_trial=first_hardware_trial)
    if report['blockers'] or not report['real_profile_ready']:
        raise ReleaseBlocked(report)
    return report
