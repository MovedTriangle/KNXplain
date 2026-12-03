"""Versioned local master data store.

The mask modules are the shipped base. Newer master data from products lives
outside the source tree under `catalog/<schema>/<version>/`. A version is
complete before `active.json` points to it; older versions stay for rollback.
"""
import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from knxplain.i18n import t
from knxplain.storage.atomic import durable_write

Version = tuple[int, int]


def default_root() -> Path:
    explicit = os.environ.get('KNXPLAIN_CATALOG')
    if explicit:
        return Path(explicit)
    return Path(os.environ.get('KNXPLAIN_PROJECTS', 'projects')).resolve().parent / 'catalog'


def _dump(value) -> bytes:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False).encode('utf-8')


class MasterStore:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else default_root()

    def _folder(self, version: Version) -> Path:
        return self.root / str(version[0]) / str(version[1])

    def _read(self, path: Path, default=None):
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default

    def active(self) -> Version | None:
        record = self._read(self.root / 'active.json')
        return (int(record['schema']), int(record['version'])) if record else None

    def versions(self) -> list[Version]:
        if not self.root.is_dir():
            return []
        found = [(int(s.name), int(v.name)) for s in self.root.iterdir() if s.is_dir() and s.name.isdigit()
                 for v in s.iterdir() if v.is_dir() and v.name.isdigit() and (v / 'masks.json').exists()]
        return sorted(found)

    def definitions(self, version: Version) -> dict[str, str]:
        return self._read(self._folder(version) / 'masks.json', {})

    def source(self, version: Version) -> dict:
        return self._read(self._folder(version) / 'source.json', {})

    def review(self, version: Version) -> dict[str, str]:
        return self._read(self._folder(version) / 'review.json', {})

    def install(self, version: Version, definitions: dict[str, str], source: dict, review: dict[str, str]) -> None:
        folder = self._folder(version)
        installed = datetime.now(timezone.utc).isoformat(timespec='seconds')
        durable_write(folder / 'masks.json', _dump(definitions))
        durable_write(folder / 'source.json', _dump({**source, 'installed': installed}))
        durable_write(folder / 'review.json', _dump(review))
        self.activate(version)

    def activate(self, version: Version) -> None:
        if not (self._folder(version) / 'masks.json').exists():
            raise ValueError(
                t('Master data {schema}/{version} are not in the store.', schema=version[0], version=version[1])
            )
        durable_write(self.root / 'active.json', _dump({'schema': version[0], 'version': version[1]}))

    def deactivate(self) -> None:
        """Fall back to the base modules; stored versions stay."""
        (self.root / 'active.json').unlink(missing_ok=True)

    def accept(self, identifier: str) -> None:
        version = self.active()
        if version is None:
            raise ValueError(t('No active master data version in the store.'))
        review = self.review(version)
        if identifier not in review:
            raise ValueError(
                t(
                    '{identifier} is not waiting for review in master data {schema}/{version}.',
                    identifier=identifier,
                    schema=version[0],
                    version=version[1],
                )
            )
        durable_write(self._folder(version) / 'review.json', _dump({**review, identifier: 'accepted'}))

    def journal(self, entry: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        stamped = {'time': datetime.now(timezone.utc).isoformat(timespec='seconds'), **entry}
        with (self.root / 'journal.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(stamped, sort_keys=True, ensure_ascii=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())

    @contextmanager
    def lock(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / '.lock').open('a') as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
