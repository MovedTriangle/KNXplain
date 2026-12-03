"""Show, check, update, review and roll back the local master data store of the mask files.

Usage: python -m knxplain.devices.masks.cli {status,check,update,review,rollback} ...
No command touches the bus. `update`, `review --accept` and `rollback` write only the store.
"""
import argparse
import difflib
import sys
from pathlib import Path

from knxplain.devices.masks import inventory, master_update, registry
from knxplain.devices.masks.master_store import MasterStore

FAILED = {'failed', 'not_checkable', 'removal_unconfirmed'}


def _label(version):
    return f'{version[0]}/{version[1]}'


def _status(store, args):
    active = store.active()
    if active is None:
        print(f'Active: base {_label(inventory.MASTER_DATA_VERSION)} (mask modules), store {store.root}')
        return 0
    source = store.source(active)
    print(f'Active: master data {_label(active)} from {source.get("product")} '
          f'(sha256 {source.get("sha256")}, installed {source.get("installed")})')
    print(f'Store: {store.root}, versions: {", ".join(_label(v) for v in store.versions())}')
    pending = {i: s for i, s in sorted(store.review(active).items()) if s != registry.BASE_REVIEW}
    print('Open reviews:' if pending else 'No open reviews.')
    for identifier, state in pending.items():
        print(f'  {identifier}: {state}')
    return 0


def _report(result):
    print(result.message)
    for change in result.changes:
        print(f'  {change.identifier}: {change.kind}')
    return 1 if result.status in FAILED else 0


def _check(store, args):
    return _report(master_update.consider(Path(args.product), store, apply=False, allow_removed=args.allow_removed))


def _update(store, args):
    return _report(master_update.consider(Path(args.product), store, allow_removed=args.allow_removed))


def _previous(store, identifier, active):
    older = [v for v in store.versions() if v[0] == active[0] and v < active]
    for version in reversed(older):
        text = store.definitions(version).get(identifier)
        if text is not None:
            return text, f'master data {_label(version)}'
    base = inventory.DEFINITIONS.get(identifier)
    return (base.DEFINITION_XML, f'base {_label(inventory.MASTER_DATA_VERSION)}') if base else ('', 'not present')


def _review(store, args):
    identifier, active = args.mask.upper(), store.active()
    state = store.review(active).get(identifier) if active else None
    if state is None:
        print(f'{identifier} is not waiting for a review.', file=sys.stderr)
        return 1
    before, label = _previous(store, identifier, active)
    after = store.definitions(active)[identifier]
    print(f'{identifier}: {state}')
    sys.stdout.writelines(difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                               label, f'master data {_label(active)}'))
    print()
    if args.accept:
        store.accept(identifier)
        store.journal({'event': 'review', 'mask': identifier, 'version': list(active), 'previous': state})
        print(f'{identifier} accepted.')
    return 0


def _rollback(store, args):
    with store.lock():
        active = store.active()
        if active is None:
            print('No store version is active; the mask modules apply.', file=sys.stderr)
            return 1
        older = [v for v in store.versions() if v[0] == active[0] and v < active]
        if older:
            store.activate(older[-1])
        else:
            store.deactivate()
        store.journal({'event': 'rollback', 'from': list(active), 'to': list(older[-1]) if older else None})
    print(f'Active: master data {_label(older[-1])}' if older else
          f'Active: base {_label(inventory.MASTER_DATA_VERSION)} (mask modules)')
    return 0


def _parser():
    parser = argparse.ArgumentParser(prog='python -m knxplain.devices.masks.cli', description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status', help='active version, origin, open reviews').set_defaults(run=_status)
    for name, run, text in (('check', _check, 'check the rule and show the differences, without writing'),
                            ('update', _update, 'take over the master data of a product file, if newer')):
        command = commands.add_parser(name, help=text)
        command.add_argument('product', help='.knxprod file')
        command.add_argument('--allow-removed', action='store_true',
                             help='take over the masks although the new version removes masks')
        command.set_defaults(run=run)
    review = commands.add_parser('review', help='show the differences of a mask and accept them')
    review.add_argument('mask', help='mask ID, e.g. MV-0705')
    review.add_argument('--accept', action='store_true', help='accept the mask for reading and programming')
    review.set_defaults(run=_review)
    commands.add_parser('rollback', help='activate the previous version').set_defaults(run=_rollback)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(MasterStore(), args)
    except (OSError, ValueError) as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
