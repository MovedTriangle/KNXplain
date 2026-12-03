"""Run the virtual configuration cycle. This command has no gateway option."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.simulation.virtual_device import run_journey  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', type=Path, required=True, help='Explicit virtual state file')
    parser.add_argument('--set', action='append', default=[], metavar='NAME=VALUE',
                        help='Known fixture field: switch, mode, delay; omit for unchanged restore')
    parser.add_argument('--add-link', action='append', default=[], metavar='OBJECT=GROUP',
                        help='Add a virtual group link within the captured table allocation')
    parser.add_argument('--cemi', action='store_true', help='Use the local cEMI/TPCI byte channel')
    parser.add_argument('--download-mode',choices=('full','par','grp','par,grp'),default='full')
    args = parser.parse_args()
    parameters = {}
    for item in args.set:
        if '=' not in item:
            parser.error('--set requires NAME=VALUE')
        name, value = item.split('=', 1)
        if name in parameters:
            parser.error('Duplicate parameter')
        parameters[name] = value
    links = []
    for item in args.add_link:
        try:
            obj, group = item.split('=', 1)
            links.append([int(obj), group])
        except ValueError:
            parser.error('--add-link requires OBJECT=MAIN/MIDDLE/SUB')
    result = asyncio.run(run_journey(args.device, parameters, table_additions=links or None, cemi=args.cemi,mode=args.download_mode))
    print(json.dumps({k: v for k, v in result.items() if k != 'workflow'}, indent=2))
    return 0 if result['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
