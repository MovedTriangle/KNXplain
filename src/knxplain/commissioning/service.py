"""Single-use web reviews, socket-free simulation and local address reconciliation."""
import copy
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import time
import threading
import uuid

from knxplain.storage.atomic import Journal, ProjectTransaction, durable_write, file_digest
from knxplain.storage.locks import exclusive_reader
from knxplain.commissioning.project_update import (pending_configuration, plan_from_report, project_plan, readdress_any,
                                                   remap_link_plans)
from knxplain.projects.model import ProjectModel
from knxplain.projects.format import encode_project, read_project
from knxplain.commissioning.coupler import (CouplerAddressJob, GatewaySelfJob, check_coupler_identity, choose_path,
                                            coupler_plan, missing_acceptance, recover_gateway_self, rollback_plan,
                                            simulated_inputs)
from knxplain.devices.facts import is_identity_only
from knxplain.commissioning.serial import AddressJob, _check_identity
from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter, VirtualGatewayAdapter
from knxplain.projects.storage import ProjectStore
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.i18n import t


def _unknown_mode() -> str:
    return t('Unknown execution type.')


def _job_open() -> str:
    return t('An address job is active or first needs a clarification of its state.')


def _too_many_previews() -> str:
    return t('Too many open previews. Let older previews expire.')


def _bus_for_clarification() -> str:
    return t('A bus connection is required for the state clarification.')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def assert_published_identity(path, report):
    plan = report['plan']
    device = read_project(path)['devices'].get(plan['device_id'], {})
    if (device.get('individual_address') != plan['target_address']
            or device.get('knx_serial_number') != plan['serial_number']) or not any(
            r.get('approval_digest') == report['approval_digest'] and r.get('serial_write_verified') is True
            for r in device.get('address_changes', [])):
        raise ValueError(
            t('The current project does not contain the confirmed address change. Clarify the external change.')
        )


OPEN_STATUSES = ('delivery_unknown', 'written_pending_restart', 'forwarding_regression')


@contextmanager
def exclusive_bus():
    """Share the nonblocking lock used by the production acquisition CLI."""
    with exclusive_reader():
        yield


def _local_address(plan):
    return plan.tunnel_address if plan.plan_kind == 'coupler' else plan.local_address


def _bus_adapter(bus, plan, project_groups=()):
    if plan.plan_kind != 'coupler':
        return bus.address_adapter(plan)
    return bus.gateway_adapter(plan, project_groups) if plan.gateway_self else bus.coupler_adapter(plan)


def recover_local_files(store, configuration_path, draft_path):
    """Finish an authorized, staged publication before draft loaders can touch it.

    Only a verified real result can have a local transaction. This sends nothing
    to a device; a third-party file change fails closed instead of being replaced.
    """
    if store is None or configuration_path is None or draft_path is None:
        return False
    recovered = False
    for manifest in sorted((store.folder / 'address-jobs').glob('*/project-transaction.json')):
        record = json.loads(manifest.read_text())
        report_path = manifest.parent / 'report.json'
        report = json.loads(report_path.read_text())
        if report.get('project_address_updated'):
            continue
        source = json.loads((manifest.parent / 'source.json').read_text())
        readdress_any(source['project'], report)  # Reject simulation or unverified evidence.
        profile = store.device_profiles_folder / (
            source['project']['devices'][report['plan']['device_id']]['profile_name'] + '.json'
        )
        transaction = ProjectTransaction(manifest.parent, [store.path, configuration_path, draft_path, profile])
        transaction.commit()
        assert_published_identity(store.path, report)
        report.update(project_address_updated=True, project_reconciliation_required=False)
        durable_write(report_path, json.dumps(report, indent=2).encode())
        recovered = True
    if recovered:
        store.data = ProjectStore.open(store.path).data
    return recovered


class AddressCommissioning:
    def __init__(self, ctx, configuration, draft, draft_path, connected_bus, publication_lock=None, bus_available=None):
        self.ctx, self.configuration, self.draft = ctx, configuration, draft
        self.draft_path, self.connected_bus = draft_path, connected_bus
        self.bus_available = bus_available or (lambda: connected_bus() is not None)
        self.root = ctx.store.folder / 'address-jobs' if ctx.store else None
        self.reviews = {}
        self.busy = False
        self.publication_lock = publication_lock or threading.RLock()

    @property
    def paths(self):
        if not self.ctx.store or self.configuration.path is None or self.draft_path is None:
            raise ValueError(t('Taking over the address needs a saved project and saved drafts.'))
        paths = [self.ctx.store.path, self.configuration.path, self.draft_path]
        if len({p.resolve() for p in paths}) != 3:
            raise ValueError(t('Project and drafts need different file paths.'))
        return paths

    def jobs(self):
        if not self.root or not self.root.exists():
            return []
        result = []
        for path in sorted(self.root.glob('*/report.json')):
            r = json.loads(path.read_text())
            if not r.get('simulated') and (r.get('status') in OPEN_STATUSES
                    or r.get('status') == 'verified' and not r.get('project_address_updated')):
                result.append({'job_id': path.parent.name, 'status': r['status'], 'plan': r['plan']})
        return result

    def capabilities(self):
        return {
            'real_available': self.bus_available(),
            'simulation_available': self.ctx.editable
            and self.configuration.path is not None
            and self.draft_path is not None,
            'pending_jobs': self.jobs(),
            'busy': self.busy,
        }

    def basis(self, plan):
        if read_project(self.ctx.store.path) != self.ctx.store.data:
            raise ValueError(t('The project file was changed outside the web server. Reload the project.'))
        return digest(
            {
                'project': self.ctx.store.data,
                'configuration': self.configuration.entries(),
                'links': self.draft.plans(),
                'files': {str(p): file_digest(p) for p in self.paths},
                'reading': hashlib.sha256(raw).hexdigest()
                if (raw := self.configuration.reading_bytes(plan.device_id))
                else None,
            }
        )

    def is_coupler(self, address):
        """A project device without application (identity device) is addressed by the coupler plan."""
        row = self.ctx.store.data['devices'].get(address)
        return isinstance(row, dict) and is_identity_only(row)

    def _check_mode(self, mode):
        if mode not in {'simulation', 'real'}:
            raise ValueError(_unknown_mode())
        if self.busy or self.jobs():
            raise ValueError(_job_open())

    def _real_bus(self):
        bus = self.connected_bus()
        if bus is None:
            raise ValueError(t('For a real job, the bus is not connected.'))
        endpoint = bus.gateway_endpoint
        if endpoint.get('transport') != 'TUNNELING' or endpoint.get('port') != 3671:
            raise ValueError(t('This address profile needs the checked UDP tunnel on port 3671.'))
        return bus

    def _open_review(self, plan, mode, bus, **extra):
        now = time.monotonic()
        self.reviews = {k: v for k, v in self.reviews.items() if v['expires'] > now}
        if len(self.reviews) >= 64:
            raise ValueError(_too_many_previews())
        token = uuid.uuid4().hex
        self.reviews[token] = {'plan': plan, 'basis': self.basis(plan), 'mode': mode, 'expires': now + 300, **extra,
                               'connection_epoch': getattr(bus, 'connection_epoch', None) if mode == 'real' else None}
        return token

    async def read_coupler_inputs(self, address, mode):
        """Readings a coupler plan is made from. Real: read-only access to description, local management and router."""
        self._check_mode(mode)
        row = self.ctx.store.data['devices'][address]
        if not is_identity_only(row):
            raise ValueError(t('Only an identity device without application can be addressed as a coupler.'))
        if mode == 'simulation':
            return simulated_inputs(row)
        bus = self._real_bus()
        return await bus.coupler_inputs(row['individual_address'], int(row['knx_identity']['mask'], 16),
                                        row['knx_serial_number'])

    def prepare_coupler(self, address, target, mode, inputs, *, tunnel_strategy='keep', path='auto'):
        """Preview of a coupler address change from already read inputs. Sends nothing."""
        self._check_mode(mode)
        bus = self._real_bus() if mode == 'real' else None
        if mode == 'real':
            if inputs['tunnel_address'] != bus.individual_address:
                raise ValueError(t('The tunnel connection has changed since the reading. Check again.'))
            gateway, tunnel = bus.gateway_endpoint['host'], bus.individual_address
        else:
            gateway, tunnel = '127.0.0.1', inputs['tunnel_address']
        row = self.ctx.store.data['devices'][address]
        plan = coupler_plan(self.ctx.store.data, address, target, gateway=gateway, tunnel_address=tunnel,
                            local_identity=inputs['local_identity'], description=inputs['description'],
                            router_state=inputs['router_state'], tunnel_strategy=tunnel_strategy,
                            path=choose_path(path, str(row['knx_serial_number']).lower(), inputs))
        token = self._open_review(plan, mode, bus)
        return {
            **plan.preview(),
            'review_token': token,
            'mode': mode,
            'expires_in_seconds': 300,
            'project_effects': [
                t('Update the individual address of the coupler (and tunnel addresses, if any) in the project'),
                t('The device stays an identity device without parameters, tables or downloads'),
            ],
        }

    def prepare(self, address, target, mode):
        self._check_mode(mode)
        bus = self.connected_bus()
        if mode == 'real':
            bus = self._real_bus()
            gateway, local = bus.gateway_endpoint['host'], bus.individual_address
        else:
            gateway, local = (
                '127.0.0.1',
                '0.0.240'
                if self.ctx.model.individual_address(address) != '0.0.240' and target != '0.0.240'
                else '0.0.241',
            )
        plan = project_plan(self.ctx.store.data, address, target, gateway, local)
        basis = self.basis(plan)
        now = time.monotonic()
        self.reviews = {k: v for k, v in self.reviews.items() if v['expires'] > now}
        if len(self.reviews) >= 64:
            raise ValueError(_too_many_previews())
        token = uuid.uuid4().hex
        self.reviews[token] = {'plan': plan, 'basis': basis, 'mode': mode, 'expires': now + 300,
                               'connection_epoch': getattr(bus, 'connection_epoch', None) if mode == 'real' else None}
        supported = any(r.get('serial_write_verified') is True and r.get('simulated') is False
                        and r.get('serial_number') == plan.serial_number
                        for r in self.ctx.store.data['devices'][address].get('address_changes', []))
        return {
            **plan.preview(),
            'device_support_verified': supported,
            'review_token': token,
            'mode': mode,
            'expires_in_seconds': 300,
            'project_effects': [
                t('Update the individual address; device and object identifiers are kept'),
                t('Keep the original recordings unchanged'),
                t('Keep the parameter draft and check it after the next reading'),
            ],
        }

    def consume(self, address, token, approval, confirmed, accept=()):
        review = self.reviews.pop(token, None)
        if review is None or review['expires'] < time.monotonic():
            raise ValueError(t('The preview has expired or was already used.'))
        plan = review['plan']
        if plan.device_id != address or approval != plan.digest or confirmed is not True:
            raise ValueError(t('The concrete confirmation does not match the preview.'))
        if self.basis(plan) != review['basis']:
            raise ValueError(t('Project, drafts or recordings have changed. Check again.'))
        if (missing := missing_acceptance(plan, accept) if plan.plan_kind == 'coupler' else []):
            raise ValueError(t('The explicit acceptance is missing: {missing}.', missing=', '.join(missing)))
        if review['mode'] == 'real':
            bus = self.connected_bus()
            if (bus is None or bus.individual_address != _local_address(plan)
                    or bus.gateway_endpoint != {'host': plan.gateway, 'port': 3671, 'transport': 'TUNNELING'}
                    or getattr(bus, 'connection_epoch', None) != review['connection_epoch']):
                raise ValueError(t('The tunnel connection has changed since the preview.'))
        return review

    async def run(self, review):
        rollback_of = review.get('rollback_of')
        if self.busy or [j for j in self.jobs() if j['job_id'] != rollback_of]:
            raise ValueError(t('An address job is already active or unresolved.'))
        self.busy = True
        plan = review['plan']
        job_id = uuid.uuid4().hex
        try:
            journal = Journal(self.root / job_id)
            if self.basis(plan) != review['basis']:
                raise ValueError(t('The preview is no longer current.'))
            source = {'project': copy.deepcopy(self.ctx.store.data),
                      'configuration': self.configuration.entries(), 'links': self.draft.plans(),
                      'basis': review['basis'], 'files': {str(p.resolve()): file_digest(p) for p in self.paths}}
            if rollback_of:
                source['rollback_of'] = rollback_of
            durable_write(journal.folder / 'source.json', json.dumps(source, indent=2).encode())
            simulated = review['mode'] == 'simulation'
            gateway = plan.plan_kind == 'coupler' and plan.gateway_self
            coupler = plan.plan_kind == 'coupler'
            groups = sorted(source['project'].get('group_addresses', {}))
            adapter = (VirtualGatewayAdapter(plan, project_groups=groups or ('0/0/1',)) if simulated and gateway
                       else VirtualAddressAdapter(plan) if simulated
                       else _bus_adapter(self.connected_bus(), plan, groups))
            write_name = 'write_step' if gateway else 'write'
            original_write = getattr(adapter, write_name)

            async def guarded_write(*args):
                if self.basis(plan) != review['basis']:
                    raise ValueError(t('The local basis was changed during the check.'))
                if (
                    not simulated
                    and getattr(self.connected_bus(), 'connection_epoch', None) != review['connection_epoch']
                ):
                    raise ValueError(t('The tunnel connection was set up again during the check.'))
                return await original_write(*args)
            setattr(adapter, write_name, guarded_write)
            job_class = GatewaySelfJob if gateway else CouplerAddressJob if coupler else AddressJob
            report = await job_class(plan, adapter, journal).run(plan.digest)
            report['job_id'] = job_id
            if report['status'] == 'verified' and rollback_of:
                if simulated:
                    report['project_preview'] = {'rollback_of': rollback_of, 'project_unchanged': True}
                else:
                    self._close_rollback(job_id, rollback_of, report)
            elif report['status'] == 'verified':
                if simulated:
                    candidate, mapping = readdress_any(source['project'], report, simulated=True)
                    durable_write(
                        journal.folder / 'project-candidate.json',
                        json.dumps(encode_project(candidate), indent=2).encode(),
                    )
                    report['project_preview'] = {'previous_address': plan.current_address,
                        'address': plan.target_address, 'objects_remapped': len(mapping),
                        'historical_reading_preserved': True, 'parameter_proposal_requires_fresh_read':
                            plan.device_id in source['configuration']}
                else:
                    self.publish(job_id, report)
            journal(report)
            return report
        finally:
            self.busy = False

    def prepare_rollback(self, job_id, mode):
        """Preview of the rollback of an own-gateway job. It needs its own approval and is never run from here."""
        if mode not in {'simulation', 'real'}:
            raise ValueError(_unknown_mode())
        report = json.loads((self.job_folder(job_id) / 'report.json').read_text())
        if self.busy or [j for j in self.jobs() if j['job_id'] != job_id]:
            raise ValueError(_job_open())
        if bool(report.get('simulated')) != (mode == 'simulation'):
            raise ValueError(t('The execution type of the rollback must match that of the job.'))
        plan = rollback_plan(self.ctx.store.data, report['plan']['device_id'], report)
        bus = self.connected_bus()
        if mode == 'real':
            if bus is None or bus.gateway_endpoint != {'host': plan.gateway, 'port': 3671, 'transport': 'TUNNELING'}:
                raise ValueError(t('For the rollback, the tunnel must be connected to the planned gateway.'))
            if bus.individual_address != plan.tunnel_address:
                raise ValueError(
                    t(
                        'The tunnel address of the connection does not match the rollback. Finish the state '
                        'clarification first.'
                    )
                )
        now = time.monotonic()
        self.reviews = {k: v for k, v in self.reviews.items() if v['expires'] > now}
        if len(self.reviews) >= 64:
            raise ValueError(_too_many_previews())
        token = uuid.uuid4().hex
        self.reviews[token] = {'plan': plan, 'basis': self.basis(plan), 'mode': mode, 'expires': now + 300,
                               'rollback_of': job_id,
                               'connection_epoch': getattr(bus, 'connection_epoch', None) if mode == 'real' else None}
        return {**plan.preview(), 'review_token': token, 'mode': mode, 'expires_in_seconds': 300, 'rollback_of': job_id,
                'project_effects': [t('The project stays on the old addresses; it is not changed.')]}

    def _close_rollback(self, job_id, rollback_of, report):
        """A verified rollback leaves the project as it is and closes the open job it reverses."""
        origin = self.job_folder(rollback_of)
        original = json.loads((origin / 'report.json').read_text())
        original.update(status='rolled_back', rolled_back_by=job_id)
        durable_write(origin / 'report.json', json.dumps(original, indent=2).encode())
        report.update(project_address_updated=True, project_reconciliation_required=False, rollback_of=rollback_of)
        durable_write(self.job_folder(job_id) / 'report.json', json.dumps(report, indent=2).encode())

    def publish(self, job_id, report):
        with self.publication_lock:
            return self._publish(job_id, report)

    def _publish(self, job_id, report):
        folder = self.job_folder(job_id)
        source = json.loads((folder / 'source.json').read_text())
        device_profile = self.ctx.store.device_profiles_folder / (
            self.ctx.store.data['devices'][report['plan']['device_id']]['profile_name'] + '.json'
        )
        transaction = ProjectTransaction(folder, self.paths + [device_profile])
        if not transaction.path.exists():
            for path in self.paths:
                if file_digest(path) != source['files'][str(path.resolve())]:
                    raise ValueError(t('A project file was changed since the job. Takeover blocked.'))
            candidate, mapping = readdress_any(source['project'], report)
            links = remap_link_plans(source['links'], mapping)
            ProjectModel(candidate).with_changes(self.draft._flatten(links))
            plan = plan_from_report(report)
            configurations = pending_configuration(source['configuration'], plan.device_id, plan.current_address)
            staging = folder / 'staging' / 'project.json'
            durable_write(staging, self.ctx.store.path.read_bytes())
            staged = ProjectStore.open(
                staging, profiles_folder=self.ctx.store.device_profiles_folder, write_profiles=False
            )
            staged.save(
                'serial_address',
                [f'{plan.current_address} -> {plan.target_address}', f'SN {plan.serial_number}'],
                candidate,
            )
            profile_bytes = DeviceProfileStore(self.ctx.store.device_profiles_folder).with_facts(
                candidate['devices'][plan.device_id]
            )
            transaction.prepare(
                {
                    self.ctx.store.path: staging.read_bytes(),
                    device_profile: profile_bytes,
                    self.configuration.path: json.dumps(
                        {'format': 'knxplain-configuration-draft', 'version': 2, 'devices': configurations}, indent=2
                    ).encode(),
                    self.draft_path: json.dumps(
                        {'format': 'knxplain-link-draft', 'version': 2, 'plans': links}, indent=2
                    ).encode(),
                }
            )
            durable_write(self.ctx.store.folder / 'backups' / f'project-address-{job_id}.json',
                          (folder / 'before-0.json').read_bytes())
        transaction.commit()
        assert_published_identity(self.ctx.store.path, report)
        self.ctx.reload(lambda model: (self.draft.reload(model), self.configuration.reload()))
        report.update(project_address_updated=True, project_reconciliation_required=False)
        durable_write(folder / 'report.json', json.dumps(report, indent=2).encode())

    def job_folder(self, job_id):
        if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in '0123456789abcdef' for c in job_id):
            raise ValueError(t('Invalid job identifier.'))
        return self.root / job_id

    async def _recover_gateway(self, folder, report):
        """Read-only reassessment of an unresolved own-gateway job; never writes and never restarts."""
        bus = self.connected_bus()
        if bus is None:
            raise ValueError(_bus_for_clarification())
        groups = sorted(self.ctx.store.data.get('group_addresses', {}))
        report = await recover_gateway_self(report, _bus_adapter(bus, plan_from_report(report), groups))
        durable_write(folder / 'report.json', json.dumps(report, indent=2).encode())
        return report

    async def recover(self, job_id):
        """Resolve delivery by reading only, then roll local files forward; no replay."""
        if self.busy:
            raise ValueError(t('An address job is already running.'))
        self.busy = True
        try:
            folder = self.job_folder(job_id)
            report = json.loads((folder / 'report.json').read_text())
            if report.get('simulated'):
                raise ValueError(t('A simulation must not be taken into the current project.'))
            if (
                report.get('status') in OPEN_STATUSES
                and report.get('plan_kind') == 'coupler'
                and plan_from_report(report).gateway_self
            ):
                report = await self._recover_gateway(folder, report)
                if report['status'] != 'verified':
                    return report
            elif report.get('status') == 'delivery_unknown':
                bus = self.connected_bus()
                if bus is None:
                    raise ValueError(_bus_for_clarification())
                plan = plan_from_report(report)
                adapter = _bus_adapter(bus, plan)
                check = check_coupler_identity if report.get('plan_kind') == 'coupler' else _check_identity
                try:
                    after = await adapter.identity(plan.target_address)
                    check(after, plan, plan.target_address)
                except Exception:
                    before = await adapter.identity(plan.current_address)
                    check(before, plan, plan.current_address)
                    report.update(status='confirmed_at_original_address', verified=False, resolution_identity=before)
                    durable_write(folder / 'report.json', json.dumps(report, indent=2).encode())
                    return report
                report.update(status='verified', verified=True, identity_after=after)
                durable_write(folder / 'report.json', json.dumps(report, indent=2).encode())
            if report.get('status') != 'verified' or report.get('verified') is not True:
                raise ValueError(t('This job is not a confirmed address change.'))
            if not report.get('project_address_updated'):
                if (rollback_of := json.loads((folder / 'source.json').read_text()).get('rollback_of')):
                    self._close_rollback(job_id, rollback_of, report)
                else:
                    self.publish(job_id, report)
            return report
        finally:
            self.busy = False
