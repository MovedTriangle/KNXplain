"""Real-profile gate report for a project device, built from its current reading and product file.

No archive file is needed: the sealed archive is built in memory and the evidence comes from
the project and the stored reading history. Nothing is written to a device and no bus is opened.
"""
from datetime import datetime, timedelta, timezone
import json

from knxplain.configuration.service import ConfigurationDraft
from knxplain.devices.keys import reading_name
from knxplain.programming.release_gate import BASELINE_MAX_AGE, GateEvidence, inspect_release_evidence
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

HISTORY_MARGIN = timedelta(hours=1)


def open_project_configuration(project_path):
    """Open a project with its readings and product folders. Returns the store and the configuration service."""
    store = ProjectStore.open(project_path)
    model = ProjectModel(store.data)
    return store, ConfigurationDraft(lambda: model, store.product_directories(), None,
                                     profiles_directory=store.device_profiles_folder)


def recent_history_snapshots(configuration, device_id, now):
    """Stored captures of the device young enough to count for the baseline. Unreadable files are skipped."""
    folder = configuration.profile_store.log_folder
    prefix = reading_name(configuration.model().device_configuration_identity(device_id)) + '-'
    limit = (BASELINE_MAX_AGE + HISTORY_MARGIN).total_seconds()
    found = []
    for path in sorted(folder.glob(prefix + '*.json')) if folder.is_dir() else []:
        try:
            if now.timestamp() - path.stat().st_mtime > limit:
                continue
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        snapshot = data.get('snapshot', data) if isinstance(data, dict) else None
        if isinstance(snapshot, dict):
            found.append(snapshot)
    return found


def inspect_device(configuration, project, device_id, now=None, *, jobs_folder=None):
    """Gate report of one project device. The device reading and product file have priority over project data.

    Real job reports from `jobs_folder` show what they prove; offline no gateway is active, so path and transport
    evidence stay bound to a later preview over the tunnel.
    """
    now = now or datetime.now(timezone.utc)
    fingerprint = configuration.describe(device_id)['fingerprint']
    raw = configuration.offline_archive(device_id, {}, fingerprint)
    evidence = GateEvidence.from_project(project, device_id, recent_history_snapshots(configuration, device_id, now),
                                         jobs_folder=jobs_folder)
    return inspect_release_evidence(raw, evidence, now)
