"""Read-only state clarification of unresolved address jobs."""
import json

from knxplain.commissioning.coupler import check_coupler_identity, recover_gateway_self
from knxplain.commissioning.new_device_button import recover_button
from knxplain.commissioning.new_devices import recover_serial
from knxplain.commissioning.project_update import plan_from_report
from knxplain.commissioning.serial import _check_identity
from knxplain.i18n import t
from knxplain.storage.atomic import durable_write


def _bus_for_clarification() -> str:
    return t('A bus connection is required for the state clarification.')


OPEN_STATUSES = ('delivery_unknown', 'written_pending_restart', 'forwarding_regression')


def _bus_adapter(bus, plan, project_groups=()):
    if plan.plan_kind == 'new_device':
        return bus.new_device_adapter(plan)
    if plan.plan_kind != 'coupler':
        return bus.address_adapter(plan)
    return bus.gateway_adapter(plan, project_groups) if plan.gateway_self else bus.coupler_adapter(plan)


class RecoveryMixin:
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

    async def _recover_new_device(self, folder, report):
        """Read-only clarification of a new-device job. Never writes, never restarts, never publishes."""
        bus = self.connected_bus()
        if bus is None:
            raise ValueError(_bus_for_clarification())
        plan = plan_from_report(report)
        recover = recover_button if plan.method == 'button' else recover_serial
        report = await recover(_bus_adapter(bus, plan), plan, report)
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
            if report.get('plan_kind') == 'new_device':
                if report.get('status') != 'delivery_unknown':
                    raise ValueError(t('This job is not a confirmed address change.'))
                return await self._recover_new_device(folder, report)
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
