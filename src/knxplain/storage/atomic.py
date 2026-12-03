"""Durable local files and recoverable multi-file transactions."""
import hashlib
import json
import os
from pathlib import Path

from knxplain.i18n import t


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def durable_write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.pending')
    with temporary.open('wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Journal:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=False)

    def __call__(self, report):
        durable_write(self.folder / 'report.json', json.dumps(report, indent=2).encode())


class ProjectTransaction:
    """Write-ahead roll-forward of exact local files; never invokes a bus adapter.

    Files can be at before or after state during crash recovery. Any third state
    is a conflict and cannot be overwritten. Readers/edits must be excluded while
    publishing; a durable non-complete manifest blocks new commissioning jobs.
    """

    def __init__(self, folder, allowed_paths):
        self.folder = Path(folder)
        self.allowed = {str(Path(p).resolve()) for p in allowed_paths}
        self.path = self.folder / 'project-transaction.json'

    def _save(self, record):
        durable_write(self.path, json.dumps(record, indent=2).encode())

    def prepare(self, replacements):
        if self.path.exists():
            raise ValueError(t('The project transaction already exists.'))
        entries = []
        for i, (target, raw) in enumerate(replacements.items()):
            target = Path(target).resolve()
            if str(target) not in self.allowed:
                raise ValueError(t('The project path is not allowed.'))
            before = file_digest(target)
            if before is not None:
                durable_write(self.folder / f'before-{i}.json', target.read_bytes())
            stage = self.folder / f'after-{i}.json'
            durable_write(stage, raw)
            entries.append({'target': str(target), 'before': before,
                            'after': file_digest(stage), 'stage': stage.name})
        self._save({'phase': 'prepared', 'entries': entries})

    def commit(self):
        record = json.loads(self.path.read_text())
        if record['phase'] == 'complete':
            return
        for entry in record['entries']:
            if entry['target'] not in self.allowed or Path(entry['stage']).name != entry['stage']:
                raise ValueError(t('The recovery path is not allowed.'))
            if file_digest(self.folder / entry['stage']) != entry['after']:
                raise ValueError(t('The prepared project file was changed.'))
            if file_digest(Path(entry['target'])) not in {entry['before'], entry['after']}:
                raise ValueError(t('A project file was changed outside the address job.'))
        record['phase'] = 'committing'
        self._save(record)
        for entry in record['entries']:
            target = Path(entry['target'])
            if file_digest(target) != entry['after']:
                durable_write(target, (self.folder / entry['stage']).read_bytes())
        record['phase'] = 'complete'
        self._save(record)
