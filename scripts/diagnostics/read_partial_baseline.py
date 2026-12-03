"""Read fresh 1.1.7 evidence without writes, restart, project import or activation."""
import argparse
import asyncio
import fcntl
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
from xknx import XKNX
from xknx.io import ConnectionConfig, ConnectionType
from knxplain.downloads.partial_baseline import collect_partial_baseline
from knxplain.downloads.partial import PartialExecution


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--gateway',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output already exists')
    raw = args.archive.read_bytes()
    PartialExecution(raw,'par').source()  # Reject invalid archives before opening a tunnel.
    async def acquire():
        from knxplain.downloads.partial_baseline import now
        started = now()
        config = ConnectionConfig(connection_type=ConnectionType.TUNNELING,
            gateway_ip=args.gateway,route_back=True,auto_reconnect=False)
        try:
            async with XKNX(connection_config=config) as xknx:
                return await collect_partial_baseline(raw,xknx.management)
        except Exception as error:
            return {'format':'knxplain-partial-baseline','version':1,'gateway':args.gateway,
                'started':started,'finished':now(),'complete':False,'read_only':True,'written':False,
                'download_ready':False,'observations':[],
                'error':{'type':type(error).__name__,'message':str(error)}}
    with open('/tmp/knxplain-production-configuration-read.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        report = asyncio.run(acquire())
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    print(json.dumps({k:report.get(k) for k in ('complete','address','error','written')},indent=2))
    return 0 if report['complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
