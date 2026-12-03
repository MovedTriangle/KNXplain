"""Rehearse a verified memory-mapped0705 archive, with no real-device adapter."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.simulation.adapter.system7 import simulate_system7_archive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--cemi',action='store_true')
    parser.add_argument('--parameters',type=Path,help='JSON mapping of known parameter IDs to values')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('Output already exists')
    parameters=json.loads(args.parameters.read_text()) if args.parameters else {}
    report=asyncio.run(simulate_system7_archive(args.archive.read_bytes(),parameters=parameters,cemi=args.cemi))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as stream:json.dump(report,stream,indent=2)
    print(json.dumps({k:report.get(k) for k in ('success','bytes_verified','error','written','hardware_verified')},indent=2))
    return 0 if report['success'] else 1


if __name__=='__main__':raise SystemExit(main())
