"""Compile an offline partial plan from an independently verified archive.

No gateway option, transport, project import or real write capability.
"""
import argparse
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.products.application import Application
from knxplain.configuration.archive import verify_archive
from knxplain.downloads.partial import compile_partial_download


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--mode', choices=('par', 'grp', 'par,grp'), required=True)
    parser.add_argument('--evidence', type=Path, help='JSON: context, observations, baseline (object index -> hex).')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = args.archive.read_bytes()
    verify_archive(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as outer:
        image = json.loads(outer.read('offline-image.json'))
        with zipfile.ZipFile(io.BytesIO(outer.read('product.knxprod'))) as product:
            app = Application.from_archive(product, image['application'])
    evidence = json.loads(args.evidence.read_text()) if args.evidence else {}
    plan = compile_partial_download(app, image, mode=args.mode, context=evidence.get('context'),
        observations=evidence.get('observations'),
        baseline={int(k): bytes.fromhex(v) for k, v in evidence.get('baseline', {}).items()})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(plan, stream, indent=2)
        stream.write('\n')
    print(json.dumps({'output': str(args.output), 'operations':len(plan['operations']),
        'blockers':plan['blockers'], 'executable':False, 'written':False}, indent=2))


if __name__ == '__main__':
    main()
