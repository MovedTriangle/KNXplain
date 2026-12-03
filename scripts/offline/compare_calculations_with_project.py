"""Compare the decoded parameter values of a stored reading with the values of an ETS project. Offline, read only.

Usage: compare_calculations_with_project.py PROJECT.knxproj --profile PROFILE.json --product PRODUCT.knxprod
       --address 1.1.11 [--details OUT.json]
The project password comes from KNXPROJ_PASSWORD. ETS stores only values that differ from the default, so the
ETS value of a parameter without an entry is its default. Counts are split by where the device value comes from:
memory, or a derivation (rl, lr, inversion).
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from xknxproject.zip.extractor import extract

from knxplain.configuration.decoding import decode_snapshot
from knxplain.products.application import Application
from knxplain.products.database import xml_database
from knxplain.products.parameters import describe_parameters


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _device_instance(root, address):
    area, line, device = (int(part) for part in address.split('.'))
    for area_node in (n for n in root.iter() if _local(n.tag) == 'Area' and n.get('Address') == str(area)):
        for line_node in (n for n in area_node.iter() if _local(n.tag) == 'Line' and n.get('Address') == str(line)):
            for node in line_node.iter():
                if _local(node.tag) == 'DeviceInstance' and node.get('Address') == str(device):
                    return node
    raise SystemExit(f'Device {address} is not in the project.')


def project_values(path, address):
    """The explicit ParameterInstanceRef values of one device: reference id to value."""
    with extract(Path(path), os.environ.get('KNXPROJ_PASSWORD')) as contents, contents.open_project_0() as stream:
        root = ElementTree.parse(stream).getroot()
    device = _device_instance(root, address)
    return {node.get('RefId'): node.get('Value') for node in device.iter()
            if _local(node.tag) == 'ParameterInstanceRef' and node.get('Value') is not None}


def same_application(explicit, application):
    """Map ETS ids of a sibling application (same number and version, other hash, e.g. A-3120-32-269B) to the read one.

    Only valid when both applications declare the same parameters; check that separately before trusting the result.
    """
    stem = application.rsplit('-', 1)[0] + '-'
    mapped = {}
    for key, value in explicit.items():
        head, separator, tail = key.partition(stem)
        if separator and not head and '_' in tail:
            key = application + tail[tail.index('_'):]
        mapped[key] = value
    return mapped


def device_report(profile, product, address):
    snapshot = json.loads(Path(profile).read_text(encoding='utf-8'))['reading']['snapshot']
    app = Application.load(Path(product), snapshot['application'])
    checksum = hashlib.sha256(xml_database(Path(product)).read_bytes()).hexdigest()
    return app, decode_snapshot(app, snapshot, address=address, product_sha256=checksum)


def _same(left, right):
    try:
        return float(left) == float(right)
    except (TypeError, ValueError):
        return left == right


def compare(app, report, explicit):
    defaults = {row['id']: row.get('default') for row in describe_parameters(app, baseline=report['values'])}
    counts, details = Counter(), []
    for row in report['parameters']:
        origin = row.get('derivation') or ('memory' if row.get('memory_backed') else 'storage_free')
        ets = explicit.get(row['id'], defaults.get(row['id']))
        ets_kind = 'explicit' if row['id'] in explicit else 'default'
        if row['status'] != 'decoded':
            verdict = 'only_ets' if ets is not None else 'neither'
        elif ets is None:
            verdict = 'only_device'
        else:
            verdict = 'equal' if _same(row['value'], ets) else 'different'
        counts[(verdict, origin, ets_kind)] += 1
        if verdict == 'different':
            details.append({'id': row['id'], 'origin': origin, 'device': row['value'], 'ets': ets, 'ets_kind': ets_kind,
                            'visible': row.get('visible')})
    unmatched = sorted(set(explicit) - {row['id'] for row in report['parameters']})
    return counts, details, unmatched


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('project')
    parser.add_argument('--profile', required=True)
    parser.add_argument('--product', required=True)
    parser.add_argument('--address', required=True)
    parser.add_argument('--details', type=Path)
    args = parser.parse_args()
    if args.details is not None and args.details.exists():
        parser.exit(1, 'The target file already exists; nothing was overwritten.\n')
    app, report = device_report(args.profile, args.product, args.address)
    explicit = project_values(args.project, args.address)
    mapped = same_application(explicit, app.id)
    print('ETS entries:', len(explicit), 'mapped from a sibling application:', sum(a != b for a, b in zip(explicit, mapped)))
    counts, details, unmatched = compare(app, report, mapped)
    totals = Counter()
    for (verdict, origin, ets_kind), count in sorted(counts.items()):
        totals[verdict] += count
        print(f'{verdict:12} {origin:12} {ets_kind:9} {count:5}')
    print('total', dict(totals), 'ETS entries without a device reference:', len(unmatched))
    if args.details is not None:
        args.details.write_text(json.dumps({'different': details, 'unmatched': unmatched}, indent=1, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
