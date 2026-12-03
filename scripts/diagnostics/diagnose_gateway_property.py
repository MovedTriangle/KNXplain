"""Separate bounded read-only probe; never saves an active configuration."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from xknx import XKNX
from xknx.io import ConnectionConfig, ConnectionType
from xknx.telegram import IndividualAddress
from knxplain.diagnostics.properties import read_system_b_group_object_sample
from knxplain.storage.locks import exclusive_reader


async def acquire(args):
    # Validate before creating output or opening a tunnel.
    address = IndividualAddress(args.address)
    if address.raw == 0 or not 1 <= args.elements <= 64:
        raise ValueError('A nonzero target and sample size 1..64 are required')
    args.output.mkdir(parents=True, exist_ok=False)
    report = {'format': 'knxplain-property-diagnostic-run', 'version': 1,
        'address': str(address), 'gateway': args.gateway,
        'started': datetime.now(timezone.utc).isoformat(),
        'complete': False, 'configuration_complete': False, 'written': False,
        'diagnostic_only': True, 'status': 'pending'}
    path = args.output / 'report.json'
    path.write_text(json.dumps(report, indent=2) + '\n')
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING,
        gateway_ip=args.gateway, route_back=True, auto_reconnect=False)
    try:
        async with asyncio.timeout(90):
            async with XKNX(connection_config=config) as xknx:
                async with xknx.management.connection(address) as connection:
                    report['diagnostic'] = {}
                    await read_system_b_group_object_sample(
                        connection, element_limit=args.elements, capture=report['diagnostic'])
                    report['status'] = report['diagnostic']['status']
    except Exception as error:
        report.update(status='diagnostic_failed', error=f'{type(error).__name__}: {error}')
    finally:
        report['finished'] = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'status': report['status'], 'report': str(path)}, indent=2))
    return 0 if report['status'] == 'stable_diagnostic_sample' else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway', default='10.10.1.61')
    parser.add_argument('--address', default='1.1.20')
    parser.add_argument('--elements', type=int, default=16)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    with exclusive_reader():
        return asyncio.run(acquire(args))


if __name__ == '__main__':
    raise SystemExit(main())
