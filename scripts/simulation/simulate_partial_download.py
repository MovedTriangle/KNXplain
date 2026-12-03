"""Rehearse partial downloads and explicit byte edits on a local model only."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.simulation.partial import simulate_partial_archive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--mode',choices=('par','grp','par,grp'),default='par')
    parser.add_argument('--transport',action='store_true',help='Use the local cEMI peer')
    parser.add_argument('--byte',action='append',default=[],help='Explicit AP1 offset:value (decimal), repeatable')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('Output already exists')
    try:
        patches=tuple(tuple(int(x) for x in entry.split(':')) for entry in args.byte)
        report=asyncio.run(simulate_partial_archive(args.archive.read_bytes(),mode=args.mode,
            patches=patches,transport=args.transport))
    except (ValueError,OSError) as error:parser.error(str(error))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(report,stream,indent=2)
        stream.write('\n')
    print(json.dumps({k:report.get(k) for k in ('success','partial_mode','bytes_verified','simulation_only','written','error')},indent=2))
    return 0 if report['success'] else 1


if __name__=='__main__':raise SystemExit(main())
