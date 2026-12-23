"""Single-use web reviews, socket-free simulation and local address reconciliation."""
import copy
from contextlib import contextmanager
import json
import threading
import uuid

from knxplain.commissioning.adapter.virtual import VirtualAddressAdapter, VirtualGatewayAdapter, VirtualNewDeviceAdapter
from knxplain.commissioning.coupler import CouplerAddressJob, GatewaySelfJob
from knxplain.commissioning.coupler_jobs import CouplerJobsMixin
from knxplain.commissioning.device_jobs import DeviceJobsMixin
from knxplain.commissioning.new_device_button import NewDeviceButtonJob
from knxplain.commissioning.new_devices import NewDeviceJobsMixin, NewDeviceSerialJob
from knxplain.commissioning.project_update import readdress_any
from knxplain.commissioning.publishing import PublishingMixin, recover_local_files
from knxplain.commissioning.recovery import OPEN_STATUSES, RecoveryMixin, _bus_adapter
from knxplain.commissioning.reviews import ReviewMixin
from knxplain.commissioning.serial import AddressJob, WriteNotSent
from knxplain.i18n import t
from knxplain.projects.format import encode_project
from knxplain.storage.atomic import Journal, durable_write, file_digest
from knxplain.storage.locks import exclusive_reader

__all__ = ['AddressCommissioning', 'exclusive_bus', 'recover_local_files']


@contextmanager
def exclusive_bus():
    """Share the nonblocking lock used by the production acquisition CLI."""
    with exclusive_reader():
        yield


class AddressCommissioning(ReviewMixin, DeviceJobsMixin, CouplerJobsMixin, NewDeviceJobsMixin, PublishingMixin,
                           RecoveryMixin):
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
            # A verified new-device job is closed: it never takes a project change over.
            if not r.get('simulated') and (r.get('status') in OPEN_STATUSES
                    or r.get('status') == 'verified' and not r.get('project_address_updated')
                    and r.get('plan_kind') != 'new_device'):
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

    async def run(self, review):
        rollback_of = review.get('rollback_of')
        if self.busy or [j for j in self.jobs() if j['job_id'] != rollback_of]:
            raise ValueError(t('An address job is already active or unresolved.'))
        self.busy = True
        plan = review['plan']
        job_id = uuid.uuid4().hex
        try:
            journal = Journal(self.root / job_id)
            new_device = plan.plan_kind == 'new_device'
            source = None if new_device else self._save_source(journal, plan, review, rollback_of)
            adapter = self._guarded_adapter(plan, review)
            report = await _job_class(plan)(plan, adapter, journal).run(plan.digest)
            report['job_id'] = job_id
            if report['status'] == 'verified' and not new_device:
                self._settle(job_id, journal, review, report, source)
            journal(report)
            return report
        finally:
            self.busy = False

    def _save_source(self, journal, plan, review, rollback_of):
        if self.basis(plan) != review['basis']:
            raise ValueError(t('The preview is no longer current.'))
        source = {'project': copy.deepcopy(self.ctx.store.data),
                  'configuration': self.configuration.entries(), 'links': self.draft.plans(),
                  'basis': review['basis'], 'files': {str(p.resolve()): file_digest(p) for p in self.paths}}
        if rollback_of:
            source['rollback_of'] = rollback_of
        durable_write(journal.folder / 'source.json', json.dumps(source, indent=2).encode())
        return source

    def _guarded_adapter(self, plan, review):
        """The job adapter; its single write rechecks the local basis and the tunnel epoch right before sending."""
        simulated = review['mode'] == 'simulation'
        gateway = _is_gateway(plan)
        groups = sorted(self.ctx.store.data.get('group_addresses', {}))
        adapter = (VirtualGatewayAdapter(plan, project_groups=groups or ('0/0/1',)) if simulated and gateway
                   else VirtualNewDeviceAdapter(plan) if simulated and plan.plan_kind == 'new_device'
                   else VirtualAddressAdapter(plan) if simulated
                   else _bus_adapter(self.connected_bus(), plan, groups))
        write_name = 'write_step' if gateway else 'write'
        original_write = getattr(adapter, write_name)

        async def guarded_write(*args):
            # Both refusals happen before the telegram leaves; the job then ends as rejected (WriteNotSent).
            if self.basis(plan) != review['basis']:
                raise WriteNotSent(t('The local basis was changed during the check.'))
            if not simulated and getattr(self.connected_bus(), 'connection_epoch', None) != review['connection_epoch']:
                raise WriteNotSent(t('The tunnel connection was set up again during the check.'))
            return await original_write(*args)
        setattr(adapter, write_name, guarded_write)
        return adapter

    def _settle(self, job_id, journal, review, report, source):
        """Close a rollback, write a simulated project candidate, or publish a real address change."""
        plan, simulated, rollback_of = review['plan'], review['mode'] == 'simulation', source.get('rollback_of')
        if rollback_of and simulated:
            report['project_preview'] = {'rollback_of': rollback_of, 'project_unchanged': True}
        elif rollback_of:
            self._close_rollback(job_id, rollback_of, report)
        elif simulated:
            candidate, mapping = readdress_any(source['project'], report, simulated=True)
            durable_write(journal.folder / 'project-candidate.json',
                          json.dumps(encode_project(candidate), indent=2).encode())
            report['project_preview'] = {'previous_address': plan.current_address,
                'address': plan.target_address, 'objects_remapped': len(mapping),
                'historical_reading_preserved': True, 'parameter_proposal_requires_fresh_read':
                    plan.device_id in source['configuration']}
        else:
            self.publish(job_id, report)


def _is_gateway(plan):
    return plan.plan_kind == 'coupler' and plan.gateway_self


def _job_class(plan):
    if plan.plan_kind == 'new_device':
        return NewDeviceButtonJob if plan.method == 'button' else NewDeviceSerialJob
    if plan.plan_kind == 'coupler':
        return GatewaySelfJob if plan.gateway_self else CouplerAddressJob
    return AddressJob
