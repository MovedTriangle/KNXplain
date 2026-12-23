"""Publication of a verified address change into the project, drafts and device profile."""
import json

from knxplain.commissioning.project_update import (pending_configuration, plan_from_report, readdress_any,
                                                   remap_link_plans)
from knxplain.devices.profile_store import DeviceProfileStore
from knxplain.i18n import t
from knxplain.projects.format import read_project
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore
from knxplain.storage.atomic import ProjectTransaction, durable_write, file_digest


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


def recover_local_files(store, configuration_path, draft_path):
    """Finish an authorized, staged publication before draft loaders can touch it.

    Only a verified real result can have a local transaction. This sends nothing
    to a device; a third-party file change fails closed instead of being replaced.
    """
    if store is None or configuration_path is None or draft_path is None:
        return False
    recovered = False
    for manifest in sorted((store.folder / 'address-jobs').glob('*/project-transaction.json')):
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


class PublishingMixin:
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
