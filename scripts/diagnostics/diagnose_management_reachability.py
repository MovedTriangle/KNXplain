"""Read DD0 only from the two known No-ACK targets and a control device."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from xknx import XKNX
from xknx.io import ConnectionConfig, ConnectionType
from xknx.telegram import IndividualAddress, apci
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.storage.locks import exclusive_reader

TARGETS=('1.1.16','1.1.21')
REFERENCE='1.1.20'


def now():
    return datetime.now(timezone.utc).isoformat()


async def probe(management,address,role):
    request=apci.DeviceDescriptorRead(descriptor=0)
    row={'address':address,'role':role,'started':now(),'written':False,
        'request_hex':bytes(request.to_knx()).hex(),'audit':[],'status':'pending'}
    start=time.monotonic()
    try:
        async with asyncio.timeout(25):
            async with management.connection(IndividualAddress(address)) as connection:
                conn=ReadOnlyConnection(connection)
                row['audit']=conn.audit
                response=(await conn.request(request)).payload
                row['response_hex']=bytes(response.to_knx()).hex()
                if type(response) is not apci.DeviceDescriptorResponse or response.descriptor != 0:
                    raise ValueError('Unexpected descriptor response')
                row.update(status='answered',mask=f'0x{response.value:04X}')
    except Exception as error:
        row.update(status='failed',error_type=type(error).__name__,error=str(error))
    finally:
        row.update(finished=now(),elapsed_seconds=round(time.monotonic()-start,3))
    return row


async def acquire(args):
    if type(args.rounds) is not int or not 1 <= args.rounds <= 2:
        raise ValueError('One or two bounded rounds required')
    args.output.mkdir(parents=True,exist_ok=False)
    path=args.output/'report.json'
    report={'format':'knxplain-management-reachability-diagnostic','version':1,
        'started':now(),'gateway':args.gateway,'targets':list(TARGETS),'reference':REFERENCE,
        'diagnostic_only':True,'configuration_complete':False,'written':False,
        'rounds':[],'status':'pending',
        'limitation':'Application requests and decoded responses only; no raw bus capture. '
                     'No ACK alone does not identify a physical, address, routing or contention cause.'}
    def save():
        path.write_text(json.dumps(report,indent=2)+'\n')
    save()
    try:
        for number in range(1,args.rounds+1):
            record={'round':number,'started':now(),'probes':[]}
            report['rounds'].append(record)
            save()
            config=ConnectionConfig(connection_type=ConnectionType.TUNNELING,
                gateway_ip=args.gateway,route_back=True,auto_reconnect=False)
            try:
                async with asyncio.timeout(110):
                    async with XKNX(connection_config=config) as xknx:
                        record['assigned_source_address']=str(xknx.current_address)
                        for address,role in [(REFERENCE,'control_before'),
                            *[(target,'target') for target in TARGETS],(REFERENCE,'control_after')]:
                            print(json.dumps({'round':number,'address':address,'event':'start'}),flush=True)
                            row=await probe(xknx.management,address,role)
                            record['probes'].append(row)
                            save()
                            print(json.dumps({'round':number,'address':address,
                                'status':row['status'],'error':row.get('error')}),flush=True)
            except Exception as error:
                record['error']=f'{type(error).__name__}: {error}'
            finally:
                record['finished']=now()
                save()
        report['status']='diagnosis_recorded'
    finally:
        report['finished']=now()
        save()
    print(json.dumps({'report':str(path),'status':report['status']}),flush=True)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway',default='10.10.1.61')
    parser.add_argument('--rounds',type=int,default=2)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    with exclusive_reader():
        asyncio.run(acquire(args))


if __name__=='__main__':
    main()
