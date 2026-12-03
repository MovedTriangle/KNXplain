"""Reproduce local profile/partial evidence from pinned fixtures, without a bus."""
import argparse
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC_VERSION = (0, 0)  # master data version of the temporary store for synthetic mask files
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tests'))  # fixture_data: rebuilds pinned archives in the current image format
from knxplain.simulation.adapter.system7 import simulate_system7_archive
from knxplain.simulation.adapter.system_b import simulate_system_b
from knxplain.simulation.partial import simulate_partial_archive
from fixture_data import current_fixture_archive


async def verify(fixtures):
    manifest = json.loads((fixtures / 'manifest.json').read_text())
    hashes = {row['source']: row['sha256'] for row in manifest['files']}

    def archive(relative):
        """The pinned archive, checked against the manifest, with its image rebuilt in the current format."""
        original = (fixtures / relative).read_bytes()
        if hashlib.sha256(original).hexdigest() != hashes[relative]:
            raise ValueError('Fixture hash mismatch: ' + relative)
        return current_fixture_archive(fixtures / relative).read_bytes(), hashes[relative]

    cases = []
    for address in ('1.1.1', '1.1.4', '1.1.7', '1.1.11', '1.1.14', '1.1.19'):
        raw, pinned = archive('archives/download-compiler-v5/' + address + '.zip')
        function = simulate_system7_archive if address in {'1.1.1', '1.1.4', '1.1.14'} else simulate_system_b
        report = await function(raw, cemi=True)
        cases.append({'address': address, 'mode': 'full', 'archive_sha256': pinned,
            **{key: report.get(key) for key in ('success', 'bytes_verified', 'simulation_only',
                'hardware_verified', 'written', 'channel_closed', 'error')}})
    raw, pinned = archive('archives/download-compiler-v5/1.1.7.zip')
    for mode in ('par', 'grp', 'par,grp'):
        report = await simulate_partial_archive(raw, mode=mode, transport=True,
            patches=() if mode == 'grp' else ((10, 42),))
        cases.append({'address': '1.1.7', 'mode': mode, 'archive_sha256': pinned,
            **{key: report.get(key) for key in ('success', 'bytes_verified', 'simulation_only',
                'hardware_verified', 'written', 'channel_closed', 'error')},
            'retention_checks': len(report.get('retention_checks', [])),
            'base_comparisons': len(report.get('partial_comparisons', []))})
    families = await verify_families(fixtures / 'families')
    return {'format': 'knxplain-offline-programming-verification', 'version': 2,
        'success': all(c['success'] and c['simulation_only'] and c['hardware_verified'] is False
                       and c['written'] is False and c['channel_closed'] for c in cases)
                   and all(c['success'] for c in families),
        'hardware_verified': False, 'bus_accessed': False,
        'limitations': ['Historical captures; no fresh device or active-path evidence',
            'Captures re-read in the simulator for object resolution (tests/fixtures/evidence/regenerated-b3.json); '
            'their values are not verified',
            'Partial modes proven only for the local Schneider 1.1.7 model',
            'Family cases are synthetic products and peers (tests/family_evidence.py), never hardware',
            'The coupler case uses a synthetic mask file in a temporary master data store; real coupler jobs stay refused',
            'No real write or restart authorization; no full KNX conformance claim'],
        'cases': cases, 'family_cases': families}


async def verify_families(folder):
    """One synthetic archive per mask family: capture before, local execution, fresh capture against the image."""
    manifest = json.loads((folder / 'manifest.json').read_text())
    if manifest.get('synthetic') is not True or manifest.get('hardware_verified') is not False:
        raise ValueError('Family evidence must be marked synthetic and not hardware verified')
    cases = []
    for row in manifest['files']:
        source = folder / row['source']
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('Fixture hash mismatch: ' + row['source'])
        with synthetic_mask_store(folder, row):
            run = await family_run(current_fixture_archive(source).read_bytes())
        cases.append({'source': row['source'], 'family': row['family'], 'table_change': row['table_change'],
                      'archive_sha256': row['sha256'], **run})
    return cases


@contextmanager
def synthetic_mask_store(folder, row):
    """A case with a synthetic mask file (e.g. coupler 0910) runs against a temporary master data store: the active
    mask definitions plus that file. The real store is never written."""
    if 'mask_file' not in row:
        yield
        return
    text = (folder / row['mask_file']).read_bytes()
    if hashlib.sha256(text).hexdigest() != row['mask_sha256']:
        raise ValueError('Fixture hash mismatch: ' + row['mask_file'])
    from knxplain.devices.masks import registry
    from knxplain.devices.masks.master_store import MasterStore
    definitions = {key: value.DEFINITION_XML for key, value in registry.definitions().items()}
    definitions[ElementTree.fromstring(text).get('Id')] = text.decode()
    previous = os.environ.get('KNXPLAIN_CATALOG')
    with tempfile.TemporaryDirectory(prefix='knxplain-synthetic-catalog-') as root:
        MasterStore(Path(root)).install(SYNTHETIC_VERSION, definitions,
                                        {'product': row['mask_file'], 'sha256': row['mask_sha256']}, {})
        os.environ['KNXPLAIN_CATALOG'] = root
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop('KNXPLAIN_CATALOG', None)
            else:
                os.environ['KNXPLAIN_CATALOG'] = previous


async def family_run(raw):
    from knxplain.downloads.execution_profile import execution_model
    from knxplain.programming.job import check_snapshot, context_for
    from knxplain.programming.offline import OfflineProgrammingBackend
    context = context_for(raw, {}, '', simulated=True)
    app, _ = context.source()
    backend = OfflineProgrammingBackend(context)
    case = {'model': execution_model(app), 'mask': app.program.get('MaskVersion'), 'execution': type(context).__name__,
            'before_matches_source': False, 'fresh_tables_equal_image': False}
    try:
        check_snapshot(context, await backend.acquire(context), desired=False)
        case['before_matches_source'] = True
        report = await backend.execute(context, lambda audit: None)
        case.update({key: report.get(key) for key in ('success', 'bytes_verified', 'simulation_only',
                     'hardware_verified', 'written', 'error')})
        if report['success']:
            check_snapshot(context, await backend.acquire(context), desired=True)
            case['fresh_tables_equal_image'] = True
    except ValueError as error:
        case.update(success=False, error=f'{type(error).__name__}: {error}')
    case['success'] = bool(case.get('success') and case.get('simulation_only') and case.get('hardware_verified') is False
                           and case.get('written') is False and case['fresh_tables_equal_image'])
    return case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', type=Path, default=ROOT / 'tests/fixtures/evidence')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Output already exists')
    report = asyncio.run(verify(args.fixtures))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(report, stream, indent=2)
        stream.write('\n')
    print(json.dumps({'success': report['success'], 'cases': len(report['cases']),
                      'family_cases': len(report['family_cases']),
                      'hardware_verified': False, 'bus_accessed': False}))
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
