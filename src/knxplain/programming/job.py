"""Durable, single-use programming with read-only resolution of uncertain delivery."""
import asyncio
import copy
import hashlib
import json
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from knxplain.storage.atomic import durable_write
from knxplain.configuration.decoding import decode_snapshot
from knxplain.devices.readings import reading_bytes
from knxplain.i18n import t
from knxplain.programming.release_gate import BASELINE_MAX_AGE


def require_recent_reading(snapshot, now=None):
    """A real job is built from the reading of the device. That reading must not be older than 24 hours."""
    try:
        age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(snapshot['finished'])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(t("The time of the saved reading is missing or invalid.")) from error
    if not timedelta(0) <= age <= BASELINE_MAX_AGE:
        raise ValueError(t("The saved reading is older than 24 hours. Read the device again first."))


def _device_content(image):
    """What a job would leave on the device. Properties by reference: the image names it, a reading also holds the
    runtime index."""
    return (
        [(s.get('id'), s['address'], s['size'], s['data_hex']) for s in image.get('segments', [])],
        [(p['object_reference'], p['property_id'], p['data_hex']) for p in image.get('properties', [])],
        [(s.get('id'), s.get('address'), s.get('size'), s.get('data_hex')) for s in image.get('table_segments') or []],
        image.get('tables'),
        (image.get('group_object_table') or {}).get('sha256'),
    )


MCB = '27'  # memory control block: a load recipe the device completes with its own CRC on Loaded


def first_trial_changes_nothing_text() -> str:
    return t("A first hardware trial must not change anything.")


def _captured_properties(snapshot):
    """Property values of the reading by (object reference, property id), as decimal strings like the load plan,
    which names the product reference. The runtime index it was read at stays in the reading."""
    rows = [*snapshot.get('properties', []),
            *(r['after'] for key in ('resource_properties', 'write_properties') for r in snapshot.get(key, [])
              if r.get('state') != 'empty')]  # zero elements: no value for a write to repeat
    values = {(str(r['object_reference']), str(r['property_id'])): r['data_hex'].lower() for r in rows}
    loads = {(str(r['after']['object_reference']), MCB) for r in snapshot.get('load_properties', [])}
    return values, loads


def _require_planned_writes_unchanged(image):
    """Every product property write of the bound plan must repeat the read value of its target."""
    from knxplain.downloads.property_transfers import data_bytes
    values, loads = _captured_properties(image['source_snapshot'])
    for op in image['bound_load_plan']['operations']:
        if op['operation'] in {'LdCtrlWriteMem', 'LdCtrlWriteRelMem'} and op.get('inline_data_hex') is not None:
            # These bytes come from the product, not from the image segments, so no comparison covers them
            raise ValueError(
                t(
                    "A first hardware trial writes memory with data from the product file that are not compared with "
                    "the reading."
                )
            )
        if op['operation'] != 'LdCtrlWriteProp':
            continue
        attrs = op.get('prepared_attributes', op['attributes'])
        target = (attrs['ObjIdx'], attrs['PropId'])
        if target[1] == MCB and target in loads:
            continue  # load recipe, not configuration data: the device sets size and CRC itself on Loaded
        if target not in values or attrs.get('StartElement', '1') != '1':
            raise ValueError(
                t(
                    "A first hardware trial writes property {object_index}/{property_id} that the reading does not "
                    "contain.",
                    object_index=target[0],
                    property_id=target[1],
                )
            )
        if data_bytes(op).hex() != values[target]:
            raise ValueError(first_trial_changes_nothing_text())


def require_unchanged(image):
    """A first hardware trial (decision E3) writes back exactly what the device holds."""
    if (
        image.get('parameters')
        or image.get('changes')
        or _device_content(image) != _device_content(image['source_snapshot'])
    ):
        raise ValueError(first_trial_changes_nothing_text())
    _require_planned_writes_unchanged(image)


def _require_partial_evidence(download_mode, *, first_hardware_trial, proven_partial_modes):
    """A real partial mode needs its own hardware evidence of the device or is a first trial (E3)."""
    if download_mode != 'full' and not first_hardware_trial and download_mode not in proven_partial_modes:
        raise ValueError(
            t(
                "Real partial programming in mode {mode} is not released for the device without hardware evidence of "
                "this mode.",
                mode=download_mode,
            )
        )


def _real_approval(executor, download_mode):
    """Approval fields of the real execution: a full download, or exactly the selected partial mode."""
    if download_mode == 'full':
        return {'approve_full_download': True}
    if 'download_mode' not in {field.name for field in fields(executor)}:
        raise ValueError(t("Real partial programming is not planned for this management model."))
    return {'approve_full_download': False, 'download_mode': download_mode, 'approved_download_mode': download_mode}


def context_for(raw, parameters, serial, *, simulated=False, download_mode='full', first_hardware_trial=False,
                proven_partial_modes=frozenset()):
    """Job execution of an archive. A real partial mode needs PARTIAL_SELECTION:<mode> of the release gate
    (release_gate.proven_partial_modes, passed in by the caller) or is a first hardware trial."""
    from knxplain.devices.profile import archive_application
    from knxplain.downloads.execution_profile import execution_model
    from knxplain.programming.execution_policy import require_hardware_evidence, require_trial_mask
    from knxplain.programming.execution_registry import execution_for
    app = archive_application(raw)[0]
    model = execution_model(app)
    if first_hardware_trial:
        require_trial_mask(app, download_mode)
    if simulated:
        context = execution_for(model, real=False)(raw, tuple(sorted(parameters.items())), serial_number=serial,
                                                   download_mode=download_mode)
        image = context.candidate()
        if first_hardware_trial:
            require_unchanged(image)
        return context
    _require_partial_evidence(download_mode, first_hardware_trial=first_hardware_trial,
                              proven_partial_modes=proven_partial_modes)
    require_hardware_evidence(app, first_hardware_trial=first_hardware_trial, download_mode=download_mode)
    executor = execution_for(model, real=True)
    ctx = executor(raw, tuple(sorted(parameters.items())), serial_number=serial or '',
        approved_archive_sha256=hashlib.sha256(raw).hexdigest(), approve_basic_restart=True,
        **_real_approval(executor, download_mode))
    image = ctx.candidate()
    if first_hardware_trial:
        require_unchanged(image)
    ctx.validate_scope(image)
    return ctx


def check_snapshot(context, snapshot, *, desired):
    check_reading = getattr(context, 'check_reading', None)
    if check_reading is not None:  # couplers: the reading is only the group filter table
        return check_reading(snapshot, desired=desired)
    app, original = context.source()
    image = context.candidate()
    expected = image if desired else image['source_snapshot']
    if snapshot['address'] != image['address'] or snapshot['program'] != image['source_snapshot']['program']:
        raise ValueError(t("The fresh snapshot does not belong to the released device/program."))
    if context.snapshot_regions(snapshot, expected) != context.snapshot_regions(expected, expected):
        raise ValueError(t("The fresh memory regions do not match the released state."))
    context.check_group_objects(snapshot, expected)
    if snapshot['tables'] != expected['tables']:
        raise ValueError(t("The group tables have changed."))
    decoded = decode_snapshot(
        app, snapshot, address=image['address'], product_sha256=original['product_sha256'], decode_text=True
    )
    baseline = decode_snapshot(
        app,
        image['source_snapshot'],
        address=image['address'],
        product_sha256=original['product_sha256'],
        decode_text=True,
    )
    values = dict(baseline['values'])
    if desired:
        # A5 (1.1.7): a parameter sharing memory with a requested one changes with it; its old value is no expectation.
        # A5 (1.1.11): memory values a formula derives from the request are expected like requested ones, and values
        # derived from memory (configuration.derivation) follow the written bytes, so only requested ones are expected.
        values = expected_values(baseline, dict(context.parameters), image.get('derived_parameters', {}))
        from knxplain.programming.execution_registry import offline_executions
        if type(context) in offline_executions():
            # The exact compiled bytes above cover aliases and derived policy
            # fields too; only requested semantic values must remain active.
            values = dict(context.parameters)
        # Fields without device memory (local texts, job 757635a5, and memoryless choices) are never written: the device
        # keeps no value.
        from knxplain.products.parameters import unwritten_parameter_ids
        unwritten = unwritten_parameter_ids(app)
        values = {key: value for key, value in values.items() if key not in unwritten}
    from knxplain.configuration.parameter_context import contexts
    from knxplain.configuration.legacy_image import _encoded
    fields={f['id']:f for c in contexts(app) for f in c['fields']}
    rows={r['id']:r for r in decoded['parameters']}

    def equal(key, expected):
        observed=decoded['values'].get(key)
        field=fields.get(key)
        if field and field['info']['kind']=='float' and observed is not None:
            return same_float(field, observed, expected)
        if field and field['info']['kind']=='text' and desired:
            encoding=image.get('load_context',{}).get('text_encoding')
            if encoding and rows.get(key,{}).get('raw_hex') is not None:
                raw=bytes.fromhex(rows[key]['raw_hex'])
                if int.from_bytes(raw,'big')==_encoded(field,expected,text_encoding=encoding):
                    decoded['values'][key]=expected
                    return True
        return observed==expected
    if any(not equal(k,v) for k, v in values.items()):
        raise ValueError(t("The parameters read back do not match the job."))
    return decoded


def expected_values(baseline, requested, derived):
    """Values the readback after a write must show: the baseline with requested and derived memory values applied,
    without memory aliases of those and without values derived from memory that were not requested."""
    expected = {**derived, **requested}
    values = dict(baseline['values'])
    for key in _memory_aliases(baseline['parameters'], expected):
        values.pop(key, None)
    for row in baseline['parameters']:
        if row.get('derivation') and row['id'] not in requested:
            values.pop(row['id'], None)
    return {**values, **expected}


def same_float(field, observed, expected):
    """Memory-backed floats compare by their encoding; a storage-free (derived) float has none and compares as a
    number."""
    from knxplain.configuration.legacy_image import _encoded
    if field.get('memory_backed') and 'bits' in field:
        return _encoded(field, observed) == _encoded(field, expected)
    try:
        return Decimal(str(observed)) == Decimal(str(expected))
    except InvalidOperation:
        return observed == expected


def _memory_aliases(rows, requested):
    """Ids of other memory-backed parameters whose bits overlap a requested parameter in the same segment."""
    def span(row):
        if not row.get('memory_backed') or row.get('address') is None or not row.get('size_in_bit'):
            return None
        start = row['address'] * 8 + (row.get('bit_offset') or 0)
        return row.get('code_segment'), start, start + row['size_in_bit']
    spans = {row['id']: span(row) for row in rows}
    targets = [spans[key] for key in requested if spans.get(key)]
    return {key for key, place in spans.items() if place and key not in requested
            and any(place[0] == seg and place[1] < end and start < place[2] for seg, start, end in targets)}


class ProgrammingJob:
    def __init__(
        self, folder, backend, *, guard=lambda: None, publish=lambda job: None, proven_partial_modes=frozenset()
    ):
        self.folder, self.backend = Path(folder), backend
        self.guard, self.publish = guard, publish
        self.report = json.loads((self.folder / 'report.json').read_text())
        source = json.loads((self.folder / 'source.json').read_text())
        from knxplain.devices.keys import require_device_id
        require_device_id(source.get('device_id'))
        expected_digest = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
        if (
            self.report['approval_digest'] != expected_digest
            or any(
                self.report[k] != source[k]
                for k in ['device_id', 'profile_name', 'address', 'serial_number', 'parameters', 'archive_sha256']
            )
            or self.report['simulated'] != (source['mode'] == 'simulation')
        ):
            raise ValueError(t("The stored job does not match the concrete release."))
        if self.report.get('download_mode', 'full') != source.get('download_mode', 'full'):
            raise ValueError(t("The stored download scope was changed."))
        if self.report.get('download_options',{}) != source.get('download_options',{}):
            raise ValueError(t("The stored download options were changed."))
        trial = source.get('first_hardware_trial', False)
        if self.report.get('first_hardware_trial', False) != trial:
            raise ValueError(t("The stored kind of the hardware trial was changed."))
        gate = source.get('release_gate')
        if trial and isinstance(gate, dict) and gate.get('archive_sha256') != self.report['archive_sha256']:
            raise ValueError(t("The gate of the first hardware trial belongs to another archive."))
        raw = (self.folder / 'candidate.zip').read_bytes()
        if hashlib.sha256(raw).hexdigest() != self.report['archive_sha256']:
            raise ValueError(t("The released programming archive was changed."))
        self.context = context_for(
            raw,
            self.report['parameters'],
            self.report['serial_number'],
            simulated=self.report['simulated'],
            download_mode=source.get('download_mode', 'full'),
            first_hardware_trial=trial,
            proven_partial_modes=proven_partial_modes,
        )
        if self.report['simulated'] is not backend.simulated:
            raise ValueError(t("The execution type of the job does not match the counterpart."))

    def save(self, **changes):
        self.report.update(changes, updated_at=datetime.now(timezone.utc).isoformat())
        durable_write(self.folder / 'report.json', json.dumps(self.report, indent=2).encode())

    async def capture(self, name):
        identity_before = await self.backend.identity(self.context)
        snapshot = await self.backend.acquire(self.context)
        identity_after = await self.backend.identity(self.context)
        durable_write(self.folder / name, json.dumps(snapshot, indent=2).encode())
        self.save(identity_before_capture=identity_before, identity_after_capture=identity_after)
        return snapshot

    def journal(self, audit):
        # A local conflict blocks transmission before the adapter sends an intent.
        self.guard()
        self.save(
            write_attempted=bool(audit['mutations']) or audit['restart_attempted'],
            restart_attempted=audit['restart_attempted'],
            restart_dispatched=audit.get('restart_dispatched', False),
            mutation_intent_count=len(audit['mutations']),
        )
        durable_write(self.folder / 'adapter-journal.json', json.dumps(audit, indent=2).encode())

    async def verified(self, snapshot):
        decoded = await asyncio.to_thread(check_snapshot, self.context, snapshot, desired=True)
        durable_write(self.folder / 'verified-reading.json', reading_bytes({
            'format': 'knxplain-device-reading', 'version': 2,
            'device_id': self.report['device_id'], 'profile_name': self.report['profile_name'], 'snapshot': snapshot}))
        self.save(status='device_verified', verified=True, hardware_verified=not self.backend.simulated,
                  written=not self.backend.simulated, state_uncertain=False,
                  actual_values={k: decoded['values'].get(k) for k, _ in self.context.parameters})  # local fields: None
        if self.backend.simulated:
            from knxplain.downloads.differential import save_state
            try:
                state=self.context.difference_baseline(snapshot,device_id=self.report['device_id'])
                if state is not None:
                    path=save_state(self.folder/'difference-baselines',state)
                    self.save(difference_baseline={'sha256':state['sha256'],'path':str(path.relative_to(self.folder)),
                        'simulation_only':True,'hardware_evidence':False})
            except (ValueError,OSError) as error:
                self.save(difference_baseline_error=str(error))
            self.save(status='simulation_completed', success=True, local_published=False)
        else:
            self.publish(self)
            self.save(status='completed', success=True, local_published=True)

    async def failure(self, error):
        self.save(
            status='local_pending'
            if self.report.get('verified')
            else 'delivery_unknown'
            if self.report.get('write_attempted')
            else 'failed_before_write',
            success=False,
            state_uncertain=bool(self.report.get('write_attempted') and not self.report.get('verified')),
            error=f'{type(error).__name__}: {error}',
            automatic_write_retry=False,
        )
        if not self.report.get('verified'):
            try:
                diagnosis = await self.backend.diagnose(self.context)
                durable_write(self.folder / 'diagnosis.json', json.dumps(diagnosis, indent=2).encode())
            except Exception as diagnostic_error:
                self.save(diagnostic_error=f'{type(diagnostic_error).__name__}: {diagnostic_error}')

    async def run(self):
        if self.report['status'] != 'queued':
            raise ValueError(t("A programming job can run only once."))
        try:
            self.save(status='reading_before')
            self.guard()
            before = await self.capture('before.json')
            await asyncio.to_thread(check_snapshot, self.context, before, desired=False)
            self.guard()
            self.save(status='programming')
            result = await self.backend.execute(self.context, self.journal)
            durable_write(self.folder / 'workflow.json', json.dumps(result, indent=2).encode())
            if not result['success']:
                raise ValueError(str(result.get('error')))
            self.save(status='reading_after', bytes_verified=result['bytes_verified'])
            await self.verified(await self.capture('after.json'))
        except asyncio.CancelledError as error:
            # Preserve the last durable intent; request/server cancellation never replays a write.
            self.save(status='delivery_unknown' if self.report.get('write_attempted') else 'failed_before_write',
                      state_uncertain=bool(self.report.get('write_attempted')), error=t("Job interrupted."))
            raise
        except Exception as error:
            await self.failure(error)
        return copy.deepcopy(self.report)

    async def recover(self):
        """Only acquire, compare and publish. Never calls execute/restart/write."""
        if self.report.get('error'):
            # The error belongs to the earlier run; this recovery reports its own outcome (A5, job afe36936)
            self.save(previous_error=self.report['error'], error=None)
        try:
            if self.report.get('simulated'):
                raise ValueError(t("A model job cannot confirm a real device state."))
            if self.report.get('verified'):
                snapshot = json.loads((self.folder / 'verified-reading.json').read_text())['snapshot']
                await asyncio.to_thread(check_snapshot, self.context, snapshot, desired=True)
                self.publish(self)
                self.save(status='completed', success=True, local_published=True)
            elif not self.report.get('write_attempted'):
                self.save(status='failed_before_write', state_uncertain=False)
            else:
                self.save(status='resolving')
                snapshot = await self.capture('resolution.json')
                try:
                    await asyncio.to_thread(check_snapshot, self.context, snapshot, desired=True)
                except ValueError:
                    await asyncio.to_thread(check_snapshot, self.context, snapshot, desired=False)
                    self.save(status='original_confirmed', state_uncertain=False, target_applied=False,
                              success=False, written=False)
                else:
                    if not self.report.get('restart_dispatched'):
                        self.save(status='completion_pending', content_verified=True, target_applied=True,
                                  completion_restart_required=True, state_uncertain=False, success=False)
                    else:
                        await self.verified(snapshot)
        except asyncio.CancelledError:
            self.save(status='delivery_unknown', state_uncertain=True)
            raise
        except Exception as error:
            await self.failure(error)
        return copy.deepcopy(self.report)
