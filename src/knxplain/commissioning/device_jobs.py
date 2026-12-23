"""Address job previews of ordinary project devices."""
import hashlib

from knxplain.commissioning.project_update import project_plan
from knxplain.commissioning.reviews import digest
from knxplain.devices.facts import dummy_device_text, is_identity_only
from knxplain.i18n import t
from knxplain.projects.format import read_project
from knxplain.storage.atomic import file_digest


class DeviceJobsMixin:
    def basis(self, plan):
        if plan.plan_kind == 'new_device':
            return None  # a new device changes no project data, so no local basis binds its review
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

    def _refuse_dummy(self, address):
        if self.ctx.model.is_dummy(address):
            raise ValueError(dummy_device_text())

    def is_coupler(self, address):
        """A project device without application (identity device) is addressed by the coupler plan."""
        row = self.ctx.store.data['devices'].get(address)
        return isinstance(row, dict) and is_identity_only(row)

    def prepare(self, address, target, mode):
        self._check_mode(mode)
        self._refuse_dummy(address)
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
        token = self._open_review(plan, mode, bus)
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
