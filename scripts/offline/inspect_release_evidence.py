"""Offline Hardware release inventory. No gateway option and no SDK/device execution."""
import argparse
import ast
import hashlib
import importlib.metadata
import inspect
import json
from pathlib import Path
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.programming.gate_report import inspect_device, open_project_configuration  # noqa: E402
from knxplain.programming.release_gate import GateEvidence, inspect_release_evidence  # noqa: E402
from knxplain.projects.format import read_project  # noqa: E402


def load_snapshot(path):
    """Accept a stored reading file or a bare snapshot."""
    data = json.loads(path.read_text())
    return data.get('snapshot', data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, nargs='?',
                        help='Offline archive. Without it the archive is built in memory from the project: '
                             'give --project and --device-id')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline-reading', type=Path, action='append', default=[],
                        help='With an archive: further stored reading of the same device (repeatable), '
                             'for the FRESH_BASELINE check')
    parser.add_argument('--project', type=Path,
                        help='project.json with the device record: current reading, product file and serial identity')
    parser.add_argument('--device-id', help='permanent device id in the project, required with --project')
    args = parser.parse_args()
    if bool(args.project) != bool(args.device_id):
        parser.error('--project and --device-id belong together')
    if args.archive is None and not args.project:
        parser.error('give an archive or --project with --device-id')
    if args.archive is None and args.baseline_reading:
        parser.error('--baseline-reading needs an archive, without one the reading history of the project is used')
    if args.archive is None:
        store, configuration = open_project_configuration(args.project)
        result = inspect_device(configuration, store.data, args.device_id, jobs_folder=store.folder / 'programming-jobs')
    else:
        readings = [load_snapshot(path) for path in args.baseline_reading]
        evidence = (GateEvidence.from_project(read_project(args.project), args.device_id, readings)
                    if args.project else GateEvidence(tuple(readings)))
        result = inspect_release_evidence(args.archive.read_bytes(), evidence)
    from xknx.management.management import P2PConnection
    source = inspect.getsource(P2PConnection.send_data).encode()
    tree = ast.parse(textwrap.dedent(source.decode()))
    retry_loops = [node for node in ast.walk(tree) if isinstance(node, ast.For)
                   and any(isinstance(child, ast.Name) and child.id == 'MANAGEMENT_MAX_REPETITIONS'
                           for child in ast.walk(node.iter))]
    repeats_same_telegram = any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'send_telegram' and len(node.args) == 1
        and isinstance(node.args[0], ast.Name) and node.args[0].id == 'telegram'
        for loop in retry_loops for node in ast.walk(loop))
    result['installed_transport_source'] = {
        'package': 'xknx', 'version': importlib.metadata.version('xknx'),
        'source_path': inspect.getsourcefile(P2PConnection),
        'method': 'P2PConnection.send_data', 'method_sha256': hashlib.sha256(source).hexdigest(),
        'ack_retry_loop_present': bool(retry_loops),
        'same_telegram_argument_in_retry_loop': repeats_same_telegram,
        'observation': ('Static repetition loop and same telegram argument found.' if repeats_same_telegram
                        else 'Installed transport policy is not classified by this static inspection.'),
        'limitation': 'Static source inspection only; not a device retry/deduplication proof. No global retry settings changed.'}
    root = Path(__file__).resolve().parents[2]
    result['document_sources'] = []
    for name in ('03_05_01 Resources v01.10.01 AS.txt',
                 '03_05_03 Configuration Procedures v02.01.01 AS.txt'):
        path = root / 'docs/specs/knx-specifications/sources' / name
        result['document_sources'].append({'path': str(path.relative_to(root)),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(json.dumps({'report': str(args.output), 'real_profile_ready': result['real_profile_ready'],
        'partial_bypasses_pid27': result['partial_bypasses_pid27'],
        'blockers': [row['code'] for row in result['blockers']]}, indent=2))
    return 0  # Successful inventory, not successful authorization.


if __name__ == '__main__':
    raise SystemExit(main())
