"""Take newer product master data over.

An update happens only for the same schema, a higher MasterData version and
at least one changed or new MaskVersion. It replaces the whole master data,
so the new store version holds every mask of the product. No signature check.
"""
import copy
import hashlib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as E
from xml.etree.ElementTree import Element

from knxplain.devices.masks import registry
from knxplain.devices.masks.catalog import _semantic
from knxplain.devices.masks.master_store import MasterStore, Version
from knxplain.i18n import t, t_plural
from knxplain.products.application import _local_name, master_data_version
from knxplain.products.database import xml_database

KNX_NAMESPACE = '{http://knx.org/xml/project/'
TRIGGERS = ('changed', 'new')


@dataclass(frozen=True)
class MaskChange:
    identifier: str
    kind: str


@dataclass(frozen=True)
class UpdateResult:
    status: str
    version: Version | None
    changes: tuple[MaskChange, ...]
    message: str


def _masks(root: Element) -> dict[str, Element]:
    found = {}
    for element in root.iter():
        if _local_name(element.tag) != 'MaskVersion':
            continue
        identifier = (element.get('Id') or '').upper()
        if not identifier.startswith('MV-') or identifier in found:
            raise ValueError(
                t("Invalid or duplicate mask identifier {identifier}.", identifier=identifier or t("without Id"))
            )
        found[identifier] = element
    return found


def _text(element: Element) -> str:
    element = copy.deepcopy(element)
    element.tail = None
    return E.tostring(element, encoding='unicode')


def compare(root: Element, store: MasterStore | None = None) -> tuple[MaskChange, ...]:
    active, product = registry.definitions(store), _masks(root)
    changes = [MaskChange(i, 'new' if i not in active else 'changed') for i, element in product.items()
               if i not in active or _semantic(element) != _semantic(E.fromstring(active[i].DEFINITION_XML))]
    changes += [MaskChange(i, 'removed') for i in active if i not in product]
    return tuple(sorted(changes, key=lambda c: c.identifier))


def _count(changes, kind):
    return sum(c.kind == kind for c in changes)


def _label(version) -> str:
    return f'{version[0]}/{version[1]}'


def _summary(version, changes, *, done=True):
    counts = {
        'changed': _count(changes, 'changed'),
        'new': _count(changes, 'new'),
        'removed': _count(changes, 'removed'),
    }
    if done:
        return t_plural(
            "Master data {version} adopted, {changed} mask changed, {new} new, {removed} removed.",
            "Master data {version} adopted, {changed} masks changed, {new} new, {removed} removed.",
            counts['changed'],
            version=_label(version),
            **counts,
        )
    return t_plural(
        "Master data {version} would be adopted, {changed} mask changed, {new} new, {removed} removed.",
        "Master data {version} would be adopted, {changed} masks changed, {new} new, {removed} removed.",
        counts['changed'],
        version=_label(version),
        **counts,
    )


def _rule(version: Version, store: MasterStore) -> str | None:
    """Status that ends the check before comparing masks, else None."""
    active = registry.master_data_version(store)
    if version[0] != active[0]:
        return 'other_schema'
    if version == store.active():
        return 'already_active'
    return 'not_newer' if version[1] <= active[1] else None


def _message(status, v, a) -> str:
    if status == 'other_schema':
        return t("Master data {v}: other schema than the active master data {a}, not adopted.", v=v, a=a)
    if status == 'already_active':
        return t("Master data {v} are already active.", v=v)
    if status == 'not_newer':
        return t("Master data {v} are not newer than the active master data {a}.", v=v, a=a)
    return t("Master data {v} checked, masks unchanged.", v=v)


def _result(status, version, store, changes=()):
    text = _message(status, _label(version), '/'.join(map(str, registry.master_data_version(store))))
    return UpdateResult(status, version, tuple(changes), text)


def _read(product: Path) -> tuple[Element | None, str | None]:
    with zipfile.ZipFile(xml_database(product)) as archive:
        if 'knx_master.xml' not in archive.namelist():
            return None, None
        raw = archive.read('knx_master.xml')
    return E.fromstring(raw), hashlib.sha256(raw).hexdigest()


def _unconfirmed_removal(version, changes) -> UpdateResult:
    removed = [c.identifier for c in changes if c.kind == 'removed']
    listed = ', '.join(removed[:5])
    if len(removed) > 5:
        listed = t("{names} and {count} more", names=listed, count=len(removed) - 5)
    return UpdateResult(
        'removal_unconfirmed',
        version,
        changes,
        t(
            "Master data {version}: {count} masks would be removed ({names}).",
            version=_label(version),
            count=len(removed),
            names=listed,
        )
        + ' '
        + t("The knx_master.xml may be incomplete. Adopt it only with --allow-removed."),
    )


def _evaluate(root, version, store, allow_removed) -> UpdateResult:
    """Rule without writing: 'update_required' when the masks differ."""
    status = _rule(version, store)
    if status is not None:
        return _result(status, version, store)
    changes = compare(root, store)
    if not any(c.kind in TRIGGERS for c in changes):
        return _result('no_difference', version, store, changes)
    if not allow_removed and any(c.kind == 'removed' for c in changes):
        return _unconfirmed_removal(version, changes)
    return UpdateResult('update_required', version, changes,
                        _summary(version, changes, done=False))


def _install(product, root, digest, version, store, allow_removed) -> UpdateResult:
    with store.lock():
        result = _evaluate(root, version, store, allow_removed)
        if result.status == 'no_difference':
            store.journal({'event': 'check', 'status': 'no_difference', 'version': list(version),
                           'product': str(product), 'sha256': digest})
        if result.status != 'update_required':
            return result
        changes = result.changes
        store.install(version, {i: _text(e) for i, e in _masks(root).items()},
                      {'product': str(product), 'sha256': digest},
                      {c.identifier: c.kind for c in changes if c.kind in TRIGGERS})
        store.journal({'event': 'update', 'status': 'updated', 'version': list(version), 'product': str(product),
                       'sha256': digest, 'changes': [[c.identifier, c.kind] for c in changes]})
        return UpdateResult('updated', version, changes, _summary(version, changes))


def consider(product: Path, store: MasterStore | None = None, *, apply: bool = True,
             allow_removed: bool = False) -> UpdateResult:
    """Check a product's knx_master.xml and take newer master data over. Never raises.

    Without `apply` nothing is written; a due update is reported as 'update_required'.
    An update that drops masks needs `allow_removed`: a product may carry only part of the master data.
    """
    store = store or MasterStore()
    product = Path(product)
    try:
        root, digest = _read(product)
        version = master_data_version(root) if root is not None and root.tag.startswith(KNX_NAMESPACE) else None
        if version is None:
            return UpdateResult(
                'not_checkable',
                None,
                (),
                t("{name}: master data cannot be checked (no KNX master data version).", name=product.name),
            )
        result = _evaluate(root, version, store, allow_removed)
        if not apply or result.status not in ('update_required', 'no_difference'):
            return result
        return _install(product, root, digest, version, store, allow_removed)
    except Exception as error:  # noqa: BLE001 - callers get a result with the error text
        return UpdateResult(
            'failed', None, (), t("Master data check failed for {name}: {error}", name=product.name, error=error)
        )
