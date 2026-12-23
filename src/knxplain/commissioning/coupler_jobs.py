"""Address job previews of couplers and the rollback of own-gateway jobs."""
import json

from knxplain.commissioning.coupler import choose_path, coupler_plan, rollback_plan, simulated_inputs
from knxplain.commissioning.reviews import _job_open, _unknown_mode
from knxplain.devices.facts import is_identity_only
from knxplain.i18n import t
from knxplain.storage.atomic import durable_write


class CouplerJobsMixin:
    async def read_coupler_inputs(self, address, mode):
        """Readings a coupler plan is made from. Real: read-only access to description, local management and router."""
        self._check_mode(mode)
        self._refuse_dummy(address)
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
        self._refuse_dummy(address)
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
        token = self._open_review(plan, mode, bus, rollback_of=job_id)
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
