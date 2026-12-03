"""Run the shared download workflow over local simulated cEMI/TPCI bytes only."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.transport.apdu import APDUCapacity  # noqa: E402
from knxplain.simulation.transport import TransportFault
from knxplain.simulation.adapter.management import simulate_transport_archive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--output',type=Path,help='New JSON report file')
    parser.add_argument('--memory-verify-mode',action='store_true')
    parser.add_argument('--timeout',type=float,default=.25)
    parser.add_argument('--request-apdu-limit',type=int,default=16)
    parser.add_argument('--response-apdu-limit',type=int,default=16)
    parser.add_argument('--fault',help='SERVICE:OCCURRENCE:KIND')
    args=parser.parse_args()
    if args.output and args.output.exists(): parser.error('Report already exists')
    try:
        fields=args.fault.split(':') if args.fault else None
        if fields is not None and len(fields)!=3: parser.error('Fault format: SERVICE:OCCURRENCE:KIND')
        faults=[TransportFault(fields[0],fields[2],int(fields[1]))] if fields else []
        report=asyncio.run(simulate_transport_archive(args.archive.read_bytes(),faults=faults,
            memory_verify_mode=args.memory_verify_mode,
            capacity=APDUCapacity(args.request_apdu_limit,args.response_apdu_limit),timeout=args.timeout))
    except (ValueError,IndexError,OSError) as error: parser.error(str(error))
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with args.output.open('x') as stream: json.dump(report,stream,ensure_ascii=False,indent=2)
    print(json.dumps({key:report[key] for key in ('format','success','bytes_verified','simulation_only',
        'spec_conformant','written','download_ready','restore_ready','channel_closed','error')},ensure_ascii=False,indent=2))
    return 0 if report['success'] else 1


if __name__=='__main__': raise SystemExit(main())
