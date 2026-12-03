"""Sequential read-only acquisition of known native-project devices. No KNXproj.

Writes only a new output directory. Device requests use the existing strict
ReadOnlyConnection/reader; unsupported profiles receive a bounded identity/table
observation, never a guessed parameter-memory read.
"""
import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from xknx import XKNX
from xknx.io import ConnectionConfig, ConnectionType
from xknx.telegram import IndividualAddress
from knxplain.products.application import Application, list_applications
from knxplain.configuration.reader import ReadOnlyConnection, ConfigurationReadError, read_configuration, save_reading, compile_read_plan
from knxplain.devices.reader import read_device_mask, read_program_version, read_raw_tables
from knxplain.products.database import product_files, file_hash
from knxplain.projects.format import read_project
from knxplain.storage.locks import exclusive_reader


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def targets(project, discovery):
    result = {d['individual_address']: {'name': d.get('name'), 'project_application': d.get('application'),
              'device_id': key, 'profile_name': d['profile_name'], 'individual_address': d['individual_address'],
              'source': 'native_project'} for key, d in project['devices'].items() if d.get('hardware_name') != 'Dummy'}
    # Unadopted discoveries have no project identity and cannot supply a native
    # profile. Adopt them explicitly before a production configuration capture.
    for a in result:
        if str(IndividualAddress(a)) != a or IndividualAddress(a).raw == 0:
            raise ValueError('Invalid known device address')
    return sorted(result.items(), key=lambda item: IndividualAddress(item[0]).raw)


def catalog(directories):
    rows = []
    for path in product_files(directories):
        for header in list_applications(path):
            rows.append((path, header))
    return rows


def selected_targets(known, addresses):
    """Limit a retry to known devices; never turn a typo into a new bus target."""
    if not addresses:
        return known
    unknown = set(addresses) - {target['device_id'] for _, target in known}
    if unknown:
        raise ValueError(f'Unknown or removed target addresses: {sorted(unknown)}')
    return [(address, target) for address, target in known if target['device_id'] in addresses]


def select_product(rows, program, project_application):
    if program is None:
        raise ValueError('No fresh application identity; no parameter ranges selected')
    if program == {'manufacturer': 65535, 'number': 65535, 'version': 255}:
        raise ValueError('Device reports program identity FFFFFFFFFF; no verified application description can be selected')
    matches = [(path, h) for path, h in rows
        if int(h['Id'].split('_', 1)[0][2:], 16) == program['manufacturer']
        and int(h['ApplicationNumber']) == program['number']
        and int(h['ApplicationVersion']) == program['version']]
    exact = [(path, h) for path, h in matches if h['Id'] == project_application]
    if len(exact) == 1:
        return exact[0]
    if len(matches) != 1:
        available = sorted({int(h['ApplicationVersion']) for _, h in rows
            if int(h['Id'].split('_', 1)[0][2:], 16) == program['manufacturer']
            and int(h['ApplicationNumber']) == program['number']})
        raise ValueError(f'Expected one description for freshly observed program/version; found {len(matches)}; '
                         f'observed version=0x{program["version"]:02X}, available versions={[f"0x{v:02X}" for v in available]}')
    return matches[0]


async def observe(management, address):
    record = {'address': address, 'started': now(), 'written': False, 'audit': []}
    try:
        async with asyncio.timeout(75):
            async with management.connection(IndividualAddress(address)) as connection:
                conn = ReadOnlyConnection(connection)
                record['audit'] = conn.audit
                record['mask'] = f'0x{await read_device_mask(conn):04X}'
                program = await read_program_version(conn, int(record['mask'], 16))
                record['program'] = asdict(program) if program is not None else None
                try:
                    tables = await read_raw_tables(conn, int(record['mask'], 16))
                    record['tables'] = {'layout': tables.layout, 'address_hex': tables.address.hex(),
                        'association_hex': tables.association.hex(), 'address_location': tables.address_location,
                        'association_location': tables.association_location,
                        'links': sorted([number, group] for number, group in tables.decode().links)}
                except Exception as error:
                    record['table_error'] = f'{type(error).__name__}: {error}'
    except Exception as error:
        record['error'] = f'{type(error).__name__}: {error}'
    finally:
        record['finished'] = now()
    return record


def compare_previous(snapshot, path):
    if not path.exists():
        return {'status': 'no_previous_reading'}
    previous = (json.loads(path.read_text()).get('reading') or {}).get('snapshot')
    if previous is None:
        return {'status': 'no_previous_reading'}
    if previous.get('application') != snapshot['application']:
        return {'status': 'different_application', 'previous_application': previous.get('application')}
    old = {s['id']: s for s in previous.get('segments', [])}
    new = {s['id']: s for s in snapshot.get('segments', [])}
    return {'status': 'compared', 'previous_finished': previous.get('finished'),
        'segment_content_changed': [key for key in old.keys() & new.keys() if old[key]['data_hex'] != new[key]['data_hex']],
        'segment_address_changed': [key for key in old.keys() & new.keys() if old[key].get('address') != new[key].get('address')],
        'added_segments': sorted(new.keys() - old.keys()), 'missing_segments': sorted(old.keys() - new.keys()),
        'tables_changed': previous.get('tables') != snapshot.get('tables')}


async def acquire(args, known, products):
    root = args.output
    root.mkdir(parents=True, exist_ok=False)
    report = {'format': 'knxplain-production-configuration-acquisition', 'version': 1,
        'started': now(), 'gateway': args.gateway, 'project_sha256': file_hash(args.project),
        'read_only': True, 'written': False, 'old_readings_modified': False,
        'target_count': len(known), 'devices': [], 'complete': False,
        'allowed_apci': ['DeviceDescriptorRead', 'PropertyValueRead', 'PropertyDescriptionRead', 'MemoryRead', 'MemoryExtendedRead']}
    write(root / 'report.json', report)
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.gateway,
                              route_back=True, auto_reconnect=False)
    try:
        async with XKNX(connection_config=config) as xknx:
            for address, target in known:
                filename = target['profile_name'] + '.json'
                row = {'address': address, **target, 'started': now(), 'status': 'pending'}
                report['devices'].append(row)
                print(json.dumps({'event': 'start', 'address': address, 'name': target['name']}), flush=True)
                write(root / 'report.json', report)
                try:
                    basic = await observe(xknx.management, address)
                    write(root / 'observations' / filename, basic)
                    row.update(mask=basic.get('mask'), program=basic.get('program'),
                               observation_requests=len(basic['audit']))
                    if basic.get('error'):
                        raise ValueError(basic['error'])
                    path, header = select_product(products, basic.get('program'), target['project_application'])
                    app = Application.load(path, header['Id'])
                    plan = compile_read_plan(app)
                    row.update(product=str(path), application=app.id, product_sha256=file_hash(path),
                               planned_bytes=sum(s['size'] for s in plan['segments']))
                    if f"0x{app.mask_version:04X}" != basic['mask']:
                        raise ValueError('Fresh device mask differs from description')
                    try:
                        snapshot = await read_configuration(xknx.management, address, app, row['product_sha256'])
                    except ConfigurationReadError as error:
                        if error.snapshot is not None:
                            write(root / 'captures' / filename, error.snapshot)
                            row['capture_requests'] = len(error.snapshot.get('audit', []))
                            if error.snapshot.get('error_details'):
                                row['error_details'] = error.snapshot['error_details']
                        raise
                    write(root / 'captures' / filename, snapshot)
                    row.update(status='captured', capture_requests=len(snapshot['audit']),
                        configuration_capture_complete=True, coverage_complete=snapshot.get('coverage_complete'),
                        previous_comparison=compare_previous(snapshot, args.project.parent / 'device-profiles' / filename))
                    try:
                        saved = save_reading(root / 'readings', snapshot, app, device=target)
                        decoded = saved['decoded']
                        row.update(status='captured_and_decoded', decoded_count=decoded['decoded_count'],
                            reference_count=decoded['reference_count'], visibility_reliable=decoded['visibility_reliable'],
                            parameter_reconstruction_complete=decoded['visible_parameters_complete'])
                    except Exception as error:
                        row['decode_error'] = f'{type(error).__name__}: {error}'
                except Exception as error:
                    row.update(status='partial_or_unavailable', error=f'{type(error).__name__}: {error}')
                finally:
                    row['finished'] = now()
                    write(root / 'report.json', report)
                    print(json.dumps({'event': 'finished', **row}, ensure_ascii=False), flush=True)
                await asyncio.sleep(.25)
        report['complete'] = True  # all known targets attempted, not full reconstruction
    except BaseException as error:
        report['run_error'] = f'{type(error).__name__}: {error}'
        raise
    finally:
        report['finished'] = now()
        write(root / 'report.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path('projects/haus/project.json'))
    parser.add_argument('--discovery', type=Path, default=Path('projects/haus/discovery.json'))
    parser.add_argument('--gateway', default='10.10.1.61')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--inventory', action='store_true', help='No network: list known targets and product count')
    parser.add_argument('--only', nargs='+', help='Retry only these permanent device IDs')
    args = parser.parse_args()
    project = read_project(args.project)
    discovery = json.loads(args.discovery.read_text()) if args.discovery.exists() else {}
    known = selected_targets(targets(project, discovery), args.only)
    products = catalog([args.project.parent / 'product-data'])
    if args.inventory:
        print(json.dumps({'targets': known, 'product_descriptions': len(products)}, ensure_ascii=False, indent=2))
        return
    with exclusive_reader():
        asyncio.run(acquire(args, known, products))


if __name__ == '__main__':
    main()
