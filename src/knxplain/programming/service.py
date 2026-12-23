"""Reviewed programming jobs, shared by HTTP and command-line callers."""
import asyncio
import contextlib
import copy
import hashlib
import json
import shutil
from pathlib import Path
import time
import uuid
from datetime import datetime, timezone
from knxplain.commissioning.service import exclusive_bus
from knxplain.storage.atomic import ProjectTransaction, durable_write, file_digest
from knxplain.commissioning.project_update import WORK_EXCLUSIONS
from knxplain.configuration.reader import save_reading
from knxplain.i18n import language, t, using_language
from knxplain.products.database import xml_database
from knxplain.programming.job import (ProgrammingJob, check_snapshot, context_for, first_trial_changes_nothing_text,
                                      require_recent_reading)
from knxplain.programming.gate_report import recent_history_snapshots
from knxplain.downloads.candidate import archive_input
from knxplain.programming.release_gate import GateEvidence, inspect_release_evidence, proven_partial_modes
from knxplain.programming.backend import ProgrammingBackend
from knxplain.programming.offline import OfflineProgrammingBackend
from knxplain.programming.execution_registry import simulation_profiles
from knxplain.devices.facts import dummy_device_text, identity_only_text, is_identity_only, objects_of
from knxplain.projects.format import read_project
from knxplain.projects.model import ProjectModel
from knxplain.projects.object_flags import settings_update
from knxplain.projects.storage import ProjectStore


def nothing_to_write_text(app, parameters) -> str:
    """Why a job that writes nothing is refused: only local fields, only fields without device memory, or values the
    device has."""
    from knxplain.products.parameters import describe_parameters
    rows = {row["id"]: row for row in describe_parameters(app)}
    if parameters and all(rows.get(key, {}).get("local") is True for key in parameters):
        return t("The draft holds only local fields. They stay in the project.")
    if parameters and all(rows.get(key, {}).get("written") is False for key in parameters):
        names = ", ".join(sorted(rows[key]["text"] or key for key in parameters))
        return t(
            "The draft holds only fields without memory in the device ({names}). They stay in the project and are not "
            "written to the device. There is nothing to program.",
            names=names,
        )
    return t("The chosen value is already in the saved snapshot.")


def finish_job_first_text() -> str:
    return t("Finish the active or unresolved programming job first.")


def confirmation_missing_text() -> str:
    return t("A concrete confirmation is missing, has expired or was already used.")


def tunnel_changed_since_preview_text() -> str:
    return t("The tunnel connection has changed since the preview.")


TERMINAL = {'completed', 'simulation_completed', 'failed_before_write', 'original_confirmed'}
SUCCESS = {'completed', 'simulation_completed'}
BATCH_MAX_DEVICES = 50


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def nothing_to_write(image):
    """Parameters, tables and group object table equal the reading. A flag change alone is a change (A4 Step 6)."""
    source = image['source_snapshot']

    def placed(segments):
        return [(s['address'], s['size'], s['data_hex']) for s in segments or []]

    def table_bytes(record):
        return (record or {}).get('data_hex')
    return (placed(image['segments']) == placed(source['segments'])
            and placed(image.get('table_segments')) == placed(source.get('table_segments'))
            and image.get('tables') == source.get('tables')
            and table_bytes(image.get('group_object_table')) == table_bytes(source.get('group_object_table')))


def state_notes(image, contract):
    """Load-state changes the bytes do not show: an AP2 the plan reloads may start Unloaded (A4, 1.1.7). The note
    names the program id the patched PID 13 write sends (A5 Step 3: 1.1.11 keeps its PEI program 0007312042)."""
    from knxplain.downloads.property_transfers import data_bytes
    operations = image['bound_load_plan']['operations']
    reloaded = {op['attributes'].get('LsmIdx') for op in operations if op['operation'] == 'LdCtrlLoadCompleted'}

    def program(ref):
        ids = [data_bytes(op) for op in operations if op['operation'] == 'LdCtrlWriteProp'
               and op.get('prepared_attributes', op['attributes']).get('ObjIdx') == str(ref)
               and op.get('prepared_attributes', op['attributes']).get('PropId') == '13']
        if not ids or not any(ids[-1]):
            return t("an empty program identity")
        return t("the program identity {identity}", identity=ids[-1].hex())
    return [t("The job loads AP2 (object {ref}) with {program}. The final state is Loaded.",
              ref=ref, program=program(ref))
            for ref, kind in sorted(contract['types'].items())
            if kind == 4 and str(ref) in reloaded]


def scope_text():
    """Programming scope; models and real masks come from the execution registry and the hardware evidence list."""
    from knxplain.downloads.execution_profile import ROUTER
    from knxplain.programming import execution_policy, execution_registry
    proven = ', '.join(f'0x{mask:04X}' for mask in sorted(execution_policy.HARDWARE_PROVEN_MASKS))
    models = ', '.join(m for m in execution_registry.management_models() if m != ROUTER)
    return ' '.join(
        [
            t(
                "Virtual: device profile from product and reading, native sequences of the management models {models} "
                "for the masks of the simulation profiles. The partial modes follow product data and reading.",
                models=models,
            ),
            t("Real: download for devices with mask {masks}, only from a reading of the last 24 hours.", masks=proven),
            t("A partial mode needs its own hardware evidence of the device or runs as a first hardware trial."),
            t("All other masks are virtual only."),
            t("Coupler: only the filter table, virtual. The coupler job changes its address."),
        ]
    )


class Programming:
    def __init__(
        self, ctx, configuration, draft_path, connected_bus, bus_lock, edit_lock, draft=None, bus_available=None
    ):
        self.ctx, self.configuration, self.draft_path, self.draft = ctx, configuration, draft_path, draft
        self.connected_bus, self.bus_lock, self.edit_lock = connected_bus, bus_lock, edit_lock
        # A gateway is set: the real mode is offered before a connection stands (the web connects on demand)
        self.bus_available = bus_available or (lambda: connected_bus() is not None)
        self.root = ctx.store.folder / 'programming-jobs' if ctx.store else None
        self.reviews, self.tasks = {}, set()
        self.busy, self.active_job = False, None
        self.batch_running, self.batch_reviews, self.last_batch, self.last_task = False, {}, None, None
        self.observed_paths, self.clock = {}, lambda: datetime.now(timezone.utc)

    def observe_path(self, device_id, path):
        """Keep the path_capacity of the latest read-only preflight of a device for its release gate."""
        self.observed_paths[device_id] = copy.deepcopy(path)

    @staticmethod
    def _path_of_current_connection(path, bus):
        """Only a path observed in the bus's current connection epoch counts; an older one would open ACTIVE_PATH
        (E5)."""
        local_interface = (path or {}).get('local_interface')
        if not isinstance(local_interface, dict):
            return None
        epoch = local_interface.get('connection_epoch')
        if bus.connection_epoch is None or epoch is None or epoch != str(bus.connection_epoch):
            return None
        return path

    def trial_gate(self, address, raw, bus):
        """Release gate of a first hardware trial: everything but the user approval must be proven (decision E3)."""
        now = self.clock()
        path = self._path_of_current_connection(self.observed_paths.get(address), bus)
        evidence = GateEvidence.from_project(
            self.ctx.store.data, address, recent_history_snapshots(self.configuration, address, now),
            jobs_folder=self.root, path=path, gateway=copy.deepcopy(bus.gateway_endpoint))
        report = inspect_release_evidence(raw, evidence, now, first_hardware_trial=True)
        blockers = sorted(row['code'] for row in report['blockers'])
        missing = [code for code in blockers if code != 'USER_WRITE_APPROVAL']
        if missing:
            raise ValueError(
                t("The first hardware trial is blocked, evidence is missing: {codes}.", codes=', '.join(missing))
            )
        return {'blockers': blockers, 'waived_for_first_hardware_trial': report['waived_for_first_hardware_trial'],
                'trial_evidence': report['trial_evidence'], 'archive_sha256': report['archive_sha256']}

    def proven_partial_modes(self, address, raw):
        """Partial modes the completed real jobs of this device proved (release gate PARTIAL_SELECTION:<mode>)."""
        evidence = GateEvidence.from_project(self.ctx.store.data, address, jobs_folder=self.root)
        return proven_partial_modes(evidence, archive_input(raw)[0])

    def partial_evidence(self, address, raw, *, simulated, download_mode, first_hardware_trial, recovery=False):
        """Only a real partial job outside a first trial needs the mode evidence of its device.

        The recovery of a started job only reads, compares and publishes (ProgrammingJob.recover) and never writes,
        so it admits the job's own approved mode even if the evidence has gone since the start.
        """
        if simulated or download_mode == 'full':
            return frozenset()
        if first_hardware_trial:
            # A5: the first trial of a partial mode exists only while the device has not proved that mode
            if download_mode in self.proven_partial_modes(address, raw):
                raise ValueError(
                    t(
                        "The partial mode {mode} is already proven for this device; a first hardware trial is no "
                        "longer planned.",
                        mode=download_mode,
                    )
                )
            return frozenset()
        if recovery:
            return frozenset({download_mode})
        return self.proven_partial_modes(address, raw)

    def folder(self, job_id):
        if not self.root or len(job_id) != 32 or any(c not in '0123456789abcdef' for c in job_id):
            raise ValueError(t("Invalid programming job id."))
        return self.root / job_id

    def report(self, job_id):
        r = json.loads((self.folder(job_id) / 'report.json').read_text())
        if (
            r['status'] in {'queued', 'reading_before', 'programming', 'reading_after', 'resolving'}
            and job_id != self.active_job
        ):
            r['status'] = 'interrupted'
        elif (
            job_id == self.active_job
            and getattr(self, 'active_recovery', False)
            and r['status'] not in {'queued', 'reading_before', 'programming', 'reading_after'}
        ):
            # A started recovery prepares in a worker thread before it writes its own status; until then it is
            # running, not the outcome of the earlier run
            r['status'] = 'resolving'
        audit = self.folder(job_id) / 'adapter-journal.json'
        if audit.exists():
            data = json.loads(audit.read_text())
            if data.get('mutations') or data.get('restart_attempted'):
                r['write_attempted'] = True
                if r['status'] == 'failed_before_write':
                    r.update(status='delivery_unknown', state_uncertain=True)
        diagnosis = self.folder(job_id) / 'diagnosis.json'
        if diagnosis.exists():
            r['diagnosis'] = json.loads(diagnosis.read_text())
        return r

    def jobs(self):
        if not self.root:
            return []
        return [self.report(p.parent.name) for p in sorted(self.root.glob('*/report.json'))]

    def pending(self):
        return [r for r in self.jobs() if not r['simulated'] and r['status'] not in TERMINAL]

    def capabilities(self):
        return {'real_available': self.bus_available(), 'simulation_available': self.root is not None,
                'busy': self.busy or self.batch_running, 'pending_jobs': self.pending(),
                'batch': self.batch_report(self.last_batch) if self.last_batch else None,
                'jobs': sorted(self.jobs(), key=lambda r: r.get('updated_at', ''), reverse=True)[:20],
                'simulation_profiles': simulation_profiles(),
                'scope': scope_text()}

    def paths(self, address):
        if (
            not self.root
            or self.configuration.path is None
            or self.draft_path is None
            or self.configuration.profile_store is None
        ):
            raise ValueError(t("Programming needs a saved project, drafts and a saved snapshot."))
        paths = [self.ctx.store.path, self.configuration.path, self.draft_path,
                 self.configuration.profile_path(address)]
        if len({p.resolve() for p in paths}) != 4:
            raise ValueError(t("Project, drafts and profile need different file paths."))
        return paths

    def basis(self, address):
        paths = self.paths(address)
        _, product, _, _, _ = self.configuration._catalog(address)
        # The profile counts by its reading: the derived cache of the same file is rebuilt without a change of state.
        reading = self.configuration.profile_store.reading_digest(self.ctx.model.device_configuration_identity(address))
        digests = {str(p.resolve()): file_digest(p) for p in paths[:3] + [xml_database(product)]}
        return {**digests, str(paths[3].resolve()): reading}

    def prepare(
        self,
        address,
        fingerprint,
        parameters,
        mode,
        download_options=None,
        download_mode='full',
        *,
        batch=False,
        first_hardware_trial=False,
    ):
        """Checked preview of a programming job: archive, context, plan and a five-minute review token."""
        bus = self._require_preparable(address, parameters, mode, download_options, download_mode, batch=batch,
                                       first_hardware_trial=first_hardware_trial)
        raw = self.configuration.offline_archive(address, parameters, fingerprint, download_options)
        automatic_selection = None
        if download_mode == 'auto':
            raw, download_mode, automatic_selection = self._automatic_mode(
                address, raw, parameters, mode, download_options
            )
        serial = self.ctx.store.data['devices'][address].get('knx_serial_number')
        proven = self.partial_evidence(address, raw, simulated=mode == 'simulation', download_mode=download_mode,
                                       first_hardware_trial=first_hardware_trial)
        context = context_for(raw, parameters, serial, simulated=mode == 'simulation', download_mode=download_mode,
                              first_hardware_trial=first_hardware_trial, proven_partial_modes=proven)
        image = context.candidate()
        if image.get('table_configuration'):
            # The rebuilt archive may reuse a stored table configuration: check it against the current project.
            self.configuration.refuse_secure_links(context.source()[0], image['table_configuration']['links'])
        if mode == 'real':
            require_recent_reading(image['source_snapshot'])
        if (download_mode == 'full' and (mode == 'real' or parameters) and not first_hardware_trial
                and nothing_to_write(image)):
            raise ValueError(nothing_to_write_text(self.configuration._catalog(address)[0], parameters))
        release_gate = self.trial_gate(address, raw, bus) if mode == 'real' and first_hardware_trial else None
        plan = self._review_plan(address, fingerprint, parameters, mode, download_mode, download_options, raw, image,
                                 context, bus, serial, release_gate, automatic_selection, first_hardware_trial)
        approval, token = digest(plan), self._remember_review(plan, raw, bus)
        device = self.ctx.store.data['devices'][address]
        return {
            'review_token': token,
            'approval_digest': approval,
            'device_id': address,
            'address': device['individual_address'],
            'serial_number': serial,
            'parameters': parameters,
            'mode': mode,
            'download_mode': download_mode,
            'expires_in_seconds': 300,
            'completion_restart': True,
            'address_change': False,
            'first_hardware_trial': bool(first_hardware_trial),
            'release_gate': release_gate,
            'execution_contract': plan['execution_contract'],
            'automatic_selection': automatic_selection,
            'communication_changes': [
                c for c in image.get('changes', []) if c.get('kind') == 'communication_table_rebuild'
            ],
            'state_notes': plan['state_notes'],
            # Fields without device memory are skipped, not refused: the review names them (decision of the user,
            # 29.11.2026)
            'not_written': [entry['text'] for entry in image.get('not_written', [])],
            'changes': [
                edit
                for edit in self.configuration.describe(address, parameters, fingerprint, download_options)['plan'][
                    'edits'
                ]
                if edit.get('written') is not False
            ],
        }

    def _require_preparable(
        self, address, parameters, mode, download_options, download_mode, *, batch, first_hardware_trial
    ):
        """Refuse what may never be prepared; returns the connected bus."""
        if download_mode not in {'full', 'par', 'grp', 'par,grp', 'auto'}:
            raise ValueError(t("Unknown programming scope."))
        if self.ctx.model.is_dummy(address):
            raise ValueError(dummy_device_text())
        if is_identity_only(self.ctx.store.data['devices'].get(address, {})):
            raise ValueError(identity_only_text())
        if first_hardware_trial and (parameters or download_options or download_mode == 'auto'):
            raise ValueError(first_trial_changes_nothing_text())
        if (
            mode not in {'real', 'simulation'}
            or self.ctx.model.individual_address(address) in WORK_EXCLUSIONS
            or self.ctx.store.data['devices'][address].get('work_excluded')
        ):
            raise ValueError(t("The execution type or device is not released."))
        if self.busy or self.pending() or (self.batch_running and not batch):
            raise ValueError(finish_job_first_text())
        if read_project(self.ctx.store.path) != self.ctx.store.data:
            raise ValueError(t("The project was changed."))
        bus = self.connected_bus()
        if mode == 'real' and (bus is None or bus.gateway_endpoint.get('transport') != 'TUNNELING'
                               or bus.gateway_endpoint.get('port') != 3671):
            raise ValueError(t("The checked real programming path needs an existing UDP tunnel connection."))
        existing = self.configuration.entries().get(address)
        if existing and (
            existing.get('parameters') != parameters or existing.get('download_options', {}) != (download_options or {})
        ):
            raise ValueError(t("A different saved parameter draft must be reconciled first."))
        if download_options and mode == 'real':
            raise ValueError(t("This checked programming path does not support additional download options."))
        return bus

    def _automatic_mode(self, address, raw, parameters, mode, download_options):
        """(archive, download mode, selection) of the local differential choice; a partial mode rebuilds a sparse
        image."""
        if mode != 'simulation' or download_options:
            raise ValueError(
                t("Automatic scope selection needs a local difference contract without additional recipe selectors.")
            )
        from knxplain.devices.profile import DeviceProfile
        from knxplain.configuration.image import build_image
        from knxplain.configuration.archive import package_image
        from knxplain.downloads.partial import partial_modes
        from knxplain.downloads.differential import baseline_state, difference_plan
        import io
        import zipfile
        profile = DeviceProfile.from_archive(raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as outer:
            desired = json.loads(outer.read('offline-image.json'))
            product_bytes = outer.read('product.knxprod')
            reading_bytes = outer.read('reading.json')
        baseline = build_image(
            profile.application,
            desired['source_snapshot'],
            {},
            address=desired['address'],
            product_sha256=desired['product_sha256'],
        )
        session={'connection_epoch':'offline:'+desired['snapshot_sha256'],'route_evidence_digest':'local-model-only',
                 'apdu_capacity':{'request_limit':16,'response_limit':16},'simulation_only':True}
        state=baseline_state(baseline,device_id=address,session=session)
        selection=difference_plan(desired,state,device_id=address,session=session,
            available_modes=('full',*partial_modes(profile.application,desired)))
        download_mode=selection['mode']
        if download_mode=='none':raise ValueError(t("The checked difference state contains no change."))
        if download_mode in {'par','par,grp'}:
            desired = build_image(
                profile.application,
                desired['source_snapshot'],
                parameters,
                address=desired['address'],
                product_sha256=desired['product_sha256'],
                load_context={**desired.get('load_context', {}), 'sparse_transfer': True},
                table_configuration=desired.get('table_configuration'),
            )
            raw=package_image(desired,product_bytes,reading_bytes)
        return raw, download_mode, selection

    def _review_plan(self, address, fingerprint, parameters, mode, download_mode, download_options, raw, image, context,
                     bus, serial, release_gate, automatic_selection, first_hardware_trial) -> dict:
        """The plan the approval digest covers (source.json of the job)."""
        device = self.ctx.store.data['devices'][address]
        plan = {
            'device_id': address,
            'profile_name': device['profile_name'],
            'address': device['individual_address'],
            'serial_number': serial,
            'parameters': parameters,
            'mode': mode,
            'download_mode': download_mode,
            'archive_sha256': hashlib.sha256(raw).hexdigest(),
            'image_sha256': digest(image),
            'basis': self.basis(address),
            'completion_restart': True,
            'address_change': False,
            'fingerprint': fingerprint,
            'connection_epoch': str(getattr(bus, 'connection_epoch', None)),
            'endpoint': copy.deepcopy(getattr(bus, 'gateway_endpoint', None)),
            'first_hardware_trial': bool(first_hardware_trial),
            'release_gate': release_gate,
        }
        plan['language'] = language()
        if download_options:
            plan['download_options'] = dict(download_options)
        from knxplain.downloads.contracts import execution_preview

        plan['execution_contract'] = execution_preview(
            image,
            # Only a real job binds the connection: a virtual batch must not stop when the tunnel changes
            session={'connection_epoch': str(bus.connection_epoch) if mode == 'real' else 'offline'},
            contract=context.contract(),
        )
        plan['state_notes'] = state_notes(image, context.contract())
        if automatic_selection: plan['automatic_selection'] = automatic_selection
        return plan

    def _remember_review(self, plan, raw, bus) -> str:
        """Keep the plan and archive for five minutes under a fresh token; at most 64 open previews."""
        self.reviews = {k: v for k, v in self.reviews.items() if v['expires'] > time.monotonic()}
        if len(self.reviews) >= 64:
            raise ValueError(t("Too many open programming previews."))
        token = uuid.uuid4().hex
        self.reviews[token] = {'plan': copy.deepcopy(plan), 'raw': raw, 'approval_digest': digest(plan),
            'expires': time.monotonic() + 300, 'epoch': getattr(bus, 'connection_epoch', None),
            'endpoint': copy.deepcopy(getattr(bus, 'gateway_endpoint', None))}
        return token

    def start(self, address, token, approval, confirmed, *, batch=False):
        review = self.reviews.pop(token, None)
        if (
            review is None
            or review['expires'] < time.monotonic()
            or confirmed is not True
            or approval != review['approval_digest']
        ):
            raise ValueError(confirmation_missing_text())
        plan = review['plan']
        if (
            self.busy
            or self.pending()
            or (self.batch_running and not batch)
            or address != plan['device_id']
            or self.basis(address) != plan['basis']
        ):
            raise ValueError(t("A job is running or the checked basis was changed."))
        bus = self.connected_bus()
        if plan['mode'] == 'real' and (
            bus is None or bus.connection_epoch != review['epoch'] or bus.gateway_endpoint != review['endpoint']
        ):
            raise ValueError(tunnel_changed_since_preview_text())
        job_id = uuid.uuid4().hex
        folder = self.folder(job_id)
        folder.mkdir(parents=True, exist_ok=False)
        report = {
            'job_id': job_id,
            'device_id': address,
            'profile_name': plan['profile_name'],
            'address': plan['address'],
            'serial_number': plan['serial_number'],
            'parameters': plan['parameters'],
            'archive_sha256': plan['archive_sha256'],
            'approval_digest': approval,
            'download_mode': plan.get('download_mode', 'full'),
            'simulated': plan['mode'] == 'simulation',
            'status': 'queued',
            'updated_at': datetime.now(timezone.utc).isoformat(),
            'success': False,
            'verified': False,
            'hardware_verified': False,
            'written': False,
            'write_attempted': False,
            'restart_attempted': False,
            'restart_dispatched': False,
            'state_uncertain': False,
            'local_published': False,
            'first_hardware_trial': plan['first_hardware_trial'],
            'endpoint': plan['endpoint'],
            'connection_epoch': plan['connection_epoch'],
        }
        if plan.get('download_options'):report['download_options']=dict(plan['download_options'])
        durable_write(folder / 'candidate.zip', review['raw'])
        durable_write(folder / 'source.json', json.dumps(plan, indent=2).encode())
        durable_write(folder / 'report.json', json.dumps(report, indent=2).encode())
        self.launch(job_id, recovery=False)
        return report

    # A batch approval binds, per device, what the single approval binds: archive, parameters, mode, execution plan.
    # The archive differs by its timestamps on every build, so the image content is compared instead. The shared files
    # (configuration drafts) change with each finished job, so every device is prepared again right
    # before its own start and must still match what was approved. Every guard of the single flow runs for each device.

    @staticmethod
    def batch_summary(plan):
        return {'device_id': plan['device_id'], 'address': plan['address'], 'serial_number': plan['serial_number'],
                'profile_name': plan['profile_name'], 'parameters': plan['parameters'], 'mode': plan['mode'],
                'download_mode': plan['download_mode'], 'download_options': plan.get('download_options', {}),
                'image_sha256': plan['image_sha256'], 'execution_contract': digest(plan['execution_contract'])}

    def prepare_batch(self, items, mode):
        """Check each device like a single preview. Devices that cannot be checked are reported and left out."""
        if mode not in {'real', 'simulation'}:
            raise ValueError(t("Unknown execution type."))
        if not items or len(items) > BATCH_MAX_DEVICES or len({item['device_id'] for item in items}) != len(items):
            raise ValueError(t("A batch list needs 1 to {count} different devices.", count=BATCH_MAX_DEVICES))
        if self.batch_running or self.busy or self.pending():
            raise ValueError(finish_job_first_text())
        bus = self.connected_bus()
        accepted, summaries, devices, rejected = [], [], [], []
        for item in items:
            name = (
                self.ctx.model.device_name(item['device_id'])
                if self.ctx.model.has_device(item['device_id'])
                else item['device_id']
            )
            try:
                review = self.prepare(item['device_id'], item['fingerprint'], item['parameters'], mode,
                                      item.get('download_options'), item.get('download_mode', 'full'), batch=True)
            except (ValueError, KeyError, OSError) as error:
                rejected.append(
                    {
                        'device_id': item['device_id'],
                        'name': name,
                        'detail': str(error.args[0] if error.args else error),
                    }
                )
                continue
            plan = self.reviews.pop(review['review_token'])['plan']
            accepted.append(item)
            summaries.append(self.batch_summary(plan))
            devices.append(
                {
                    **{
                        k: v
                        for k, v in review.items()
                        if k not in {'review_token', 'approval_digest', 'expires_in_seconds'}
                    },
                    'name': name,
                }
            )
        if not accepted:
            reasons = '; '.join(f"{r['name']}: {r['detail']}" for r in rejected)
            raise ValueError(t("No device of the batch list can be programmed: {reasons}", reasons=reasons))
        epoch, endpoint = getattr(bus, 'connection_epoch', None), copy.deepcopy(getattr(bus, 'gateway_endpoint', None))
        approval = digest({'mode': mode, 'devices': summaries, 'epoch': str(epoch), 'endpoint': endpoint})
        self.batch_reviews = {k: v for k, v in self.batch_reviews.items() if v['expires'] > time.monotonic()}
        if len(self.batch_reviews) >= 8:
            raise ValueError(t("Too many open batch previews."))
        token = uuid.uuid4().hex
        self.batch_reviews[token] = {
            'items': accepted,
            'mode': mode,
            'summaries': summaries,
            'approval_digest': approval,
            'expires': time.monotonic() + 300,
            'epoch': epoch,
            'endpoint': endpoint,
            'language': language(),
        }
        return {'batch_token': token, 'batch_digest': approval, 'mode': mode, 'expires_in_seconds': 300,
                'devices': devices, 'rejected': rejected}

    def start_batch(self, token, approval, confirmed):
        review = self.batch_reviews.pop(token, None)
        if (
            review is None
            or review['expires'] < time.monotonic()
            or confirmed is not True
            or approval != review['approval_digest']
        ):
            raise ValueError(confirmation_missing_text())
        if self.busy or self.pending() or self.batch_running:
            raise ValueError(t("A job is running or a job is unresolved."))
        bus = self.connected_bus()
        if review['mode'] == 'real' and (
            bus is None or bus.connection_epoch != review['epoch'] or bus.gateway_endpoint != review['endpoint']
        ):
            raise ValueError(tunnel_changed_since_preview_text())
        batch_id = uuid.uuid4().hex
        report = {
            'batch_id': batch_id,
            'mode': review['mode'],
            'approval_digest': approval,
            'status': 'running',
            'created_at': datetime.now(timezone.utc).isoformat(),
            'devices': [
                {
                    'device_id': s['device_id'],
                    'name': self.ctx.model.device_name(s['device_id']),
                    'address': s['address'],
                    'status': 'waiting',
                    'detail': None,
                    'job_id': None,
                }
                for s in review['summaries']
            ],
        }
        self.save_batch(report)
        self.batch_running, self.last_batch = True, batch_id
        with using_language(review['language']):
            task = asyncio.create_task(self.run_batch(report, review))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return report

    def batch_folder(self):
        if not self.root:
            raise ValueError(t("No project folder for batch jobs."))
        return self.root / 'batches'

    def save_batch(self, report):
        report['updated_at'] = datetime.now(timezone.utc).isoformat()
        durable_write(self.batch_folder() / (report['batch_id'] + '.json'), json.dumps(report, indent=2).encode())

    def batch_report(self, batch_id):
        if len(batch_id) != 32 or any(c not in '0123456789abcdef' for c in batch_id):
            raise ValueError(t("Invalid batch job id."))
        report = json.loads((self.batch_folder() / (batch_id + '.json')).read_text())
        if report['status'] == 'running' and not (self.batch_running and self.last_batch == batch_id):
            report['status'] = 'interrupted'
        return report

    async def run_batch(self, report, review):
        """Program the devices one after the other. The first device that fails stops the batch before the next one."""
        def prepare_one(item):
            with self.edit_lock:
                return self.prepare(item['device_id'], item['fingerprint'], item['parameters'], review['mode'],
                                    item.get('download_options'), item.get('download_mode', 'full'), batch=True)
        try:
            for index, (item, approved) in enumerate(zip(review['items'], review['summaries'])):
                entry = report['devices'][index]
                entry['status'] = 'preparing'
                self.save_batch(report)
                try:
                    prepared = await asyncio.to_thread(prepare_one, item)
                    plan = self.reviews[prepared['review_token']]['plan']
                    if self.batch_summary(plan) != approved:
                        self.reviews.pop(prepared['review_token'], None)
                        raise ValueError(
                            t(
                                "The job of this device differs from the release. The batch list was stopped before "
                                "this device."
                            )
                        )
                    bus = self.connected_bus()
                    if review['mode'] == 'real' and (
                        bus is None
                        or bus.connection_epoch != review['epoch']
                        or bus.gateway_endpoint != review['endpoint']
                    ):
                        self.reviews.pop(prepared['review_token'], None)
                        raise ValueError(t("The tunnel connection has changed since the release."))
                    with self.edit_lock:
                        started = self.start(
                            item['device_id'], prepared['review_token'], prepared['approval_digest'], True, batch=True
                        )
                except (ValueError, KeyError, OSError) as error:
                    entry.update(status='stopped', detail=str(error.args[0] if error.args else error))
                    break
                entry.update(status='running', job_id=started['job_id'])
                self.save_batch(report)
                await self.last_task
                final = self.report(started['job_id'])
                entry.update(status=final['status'], detail=final.get('error'))
                if final['status'] not in SUCCESS:
                    break
        finally:
            for entry in report['devices']:
                if entry['status'] == 'waiting':
                    entry['status'] = 'not_started'
            done = all(entry['status'] in SUCCESS for entry in report['devices'])
            report['status'] = 'completed' if done else 'stopped'
            self.save_batch(report)
            self.batch_running = False

    def guard(self, job_id, *, check_connection=True):
        plan = json.loads((self.folder(job_id) / 'source.json').read_text())
        if check_connection and plan['mode'] == 'real':
            bus = self.connected_bus()
            if (
                bus is None
                or str(bus.connection_epoch) != plan['connection_epoch']
                or bus.gateway_endpoint != plan['endpoint']
            ):
                raise ValueError(t("The released tunnel connection was interrupted or changed."))
        if self.basis(plan['device_id']) != plan['basis']:
            raise ValueError(t("Project, product file, draft or snapshot was changed since the release."))

    def backend(self, context, simulated, *, offline=False):
        if simulated:
            return OfflineProgrammingBackend(context)  # refuses each other context
        bus = self.connected_bus()
        if bus is None:
            if offline:
                return ProgrammingBackend(None, None)
            raise ValueError(t("A bus connection is required to clarify the device state."))
        return bus.programming_backend(context)

    def launch(self, job_id, *, recovery):
        if self.busy:
            raise ValueError(t("A programming job is active."))
        self.busy, self.active_job = True, job_id
        self.active_recovery = recovery
        task = asyncio.create_task(self.run(job_id, recovery=recovery))
        self.last_task = task
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run(self, job_id, *, recovery=False):
        folder = self.folder(job_id)
        r = self.report(job_id)
        durable_write(folder / 'report.json', json.dumps(r, indent=2).encode())
        try:
            async with self.bus_lock:
                raw = (folder / 'candidate.zip').read_bytes()
                trial, mode = r.get('first_hardware_trial', False), r.get('download_mode', 'full')
                # Regenerating the approved archive also compares its localized warnings.
                source = json.loads((folder / 'source.json').read_text())
                with using_language(source.get('language')):
                    proven = await asyncio.to_thread(
                        self.partial_evidence, r['device_id'], raw, simulated=r['simulated'], download_mode=mode,
                        first_hardware_trial=trial, recovery=recovery)
                    ctx = await asyncio.to_thread(
                        context_for, raw, r['parameters'], r['serial_number'], simulated=r['simulated'],
                        download_mode=mode, first_hardware_trial=trial, proven_partial_modes=proven)
                    offline = recovery and (r.get('verified') or not r['write_attempted'])
                    backend = self.backend(ctx, r['simulated'], offline=offline)
                    job = await asyncio.to_thread(
                        ProgrammingJob, folder, backend, guard=lambda: self.guard(job_id), publish=self.publish,
                        proven_partial_modes=proven)
                    bus_access = not r['simulated'] and backend.xknx is not None
                    with exclusive_bus() if bus_access else contextlib.nullcontext():
                        return await (job.recover() if recovery else job.run())
        except Exception as error:
            r = json.loads((folder / 'report.json').read_text())
            r.update(status='delivery_unknown' if r.get('write_attempted') else 'failed_before_write',
                state_uncertain=bool(r.get('write_attempted')), error=f'{type(error).__name__}: {error}')
            durable_write(folder / 'report.json', json.dumps(r, indent=2).encode())
            return r
        finally:
            self.busy, self.active_job, self.active_recovery = False, None, False

    def recover(self, job_id):
        r = self.report(job_id)
        if r['simulated'] or r['status'] in TERMINAL:
            raise ValueError(t("This job needs no real state clarification."))
        self.launch(job_id, recovery=True)
        return {'job_id': job_id, 'status': 'resolving', 'read_only': True}

    def publish(self, job):
        with self.edit_lock:
            report = job.report
            if report['simulated'] or not report.get('hardware_verified') or not report.get('verified'):
                raise ValueError(t("Only a fully verified real device state may be taken over."))
            source = json.loads((job.folder / 'source.json').read_text())
            address = report['device_id']
            paths = self.paths(address)
            transaction = ProjectTransaction(job.folder, [paths[0], paths[1], paths[3]])
            record = json.loads((job.folder / 'verified-reading.json').read_text())
            check_snapshot(job.context, record['snapshot'], desired=True)
            if not transaction.path.exists():
                notes = self.prepare_publication(job, transaction, record, paths)
            else:
                notes = list(report.get('project_changes') or [])  # saved before the transaction was prepared
                prepared = {entry['target'] for entry in json.loads(transaction.path.read_text())['entries']}
                for path, expected_hash in source['basis'].items():
                    if str(Path(path).resolve()) not in prepared and file_digest(Path(path)) != expected_hash:
                        raise ValueError(t("Project, product file or links were changed during the takeover."))
            transaction.commit()
            # drop what earlier edits left; the reload below reconciles the drafts with the reading
            self.take_draft_notes()
            self.ctx.reload(lambda model: self.configuration.reload())
            notes += self.take_draft_notes()
            if notes:
                job.save(project_changes=notes)

    def prepare_publication(self, job, transaction, record, paths):
        """Stage reading, drafts and the reconciled project. Returns the notes, saved before the transaction exists."""
        address = job.report['device_id']
        self.guard(job.report['job_id'], check_connection=False)
        entries = self.configuration.entries()
        entry = entries.get(address)
        if entry and entry.get('parameters') == job.report['parameters'] and not entry.get('download_options'):
            del entries[address]
        app, _ = job.context.source()
        device = self.ctx.store.data['devices'][address]
        save_reading(self.configuration.profiles_directory, record['snapshot'], app, device=device, activate=False)
        project, notes = self.project_after_reading(address, app, record['snapshot'])
        replacements = {
            paths[3]: self.configuration.profile_store.with_reading(device, record, objects_of(project, address)),
            paths[1]: json.dumps(
                {'format': 'knxplain-configuration-draft', 'version': 2, 'devices': entries}, indent=2
            ).encode(),
        }
        if project is not self.ctx.store.data:
            replacements[paths[0]] = self.staged_project(job.folder, project, notes)
            durable_write(self.ctx.store.folder / 'backups' / f"project-reading-{job.report['job_id']}.json",
                          self.ctx.store.path.read_bytes())
        if notes:
            job.save(project_changes=notes)
        transaction.prepare(replacements)
        return notes

    def take_draft_notes(self):
        return self.configuration.take_notes() + (self.draft.take_notes() if self.draft is not None else [])

    def project_after_reading(self, address, app, snapshot):
        """The project with objects, links and flags of the device following the verified reading (the device wins).

        The reading is published in any case: if the project cannot follow it, the project stays as it is and the
        notes say so (the device was written and read back, a blocked publication would block all further jobs)."""
        from knxplain.configuration.decoding import decode_snapshot
        from knxplain.configuration.reading_reconcile import reconcile_project_with_reading
        current = self.ctx.store.data
        try:
            values = decode_snapshot(app, snapshot, address=current['devices'][address]['individual_address'],
                                     product_sha256=snapshot['source_sha256'])['values']
            new, notes = reconcile_project_with_reading(current, address, app, snapshot, values)
            ProjectModel(new)  # a project that cannot be built must never be staged
        except (ValueError, KeyError) as error:
            return current, [t("The project could not be adapted to the device state: {error}", error=error)]
        return (current if new == current else new), notes

    def staged_project(self, folder, project, notes):
        """The bytes the project file has after the reconciliation. Saved like a project edit, but in the job folder."""
        staging = folder / 'staging' / 'project.json'
        durable_write(staging, self.ctx.store.path.read_bytes())
        staged = ProjectStore.open(staging, profiles_folder=self.ctx.store.device_profiles_folder, write_profiles=False)
        staged.save('reading_reconcile', notes, project, settings_update(project, self.ctx.store.settings))
        shutil.rmtree(staging.parent / 'backups', ignore_errors=True)  # the project's backups/ holds the previous file
        return staging.read_bytes()

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        self.busy, self.active_job = False, None
