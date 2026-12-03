"""CLI client for the same reviewed programming API; no direct bus writer."""
import argparse
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def main(argv=None):
    parser = argparse.ArgumentParser(description='KNXplain: check, confirm or clarify (read-only) a programming job.')
    parser.add_argument(
        '--server',
        default=None,
        help='Address of the server, else from KNXPLAIN_HOST/KNXPLAIN_PORT, knxplain.toml or http://127.0.0.1:5697',
    )
    commands = parser.add_subparsers(dest='command', required=True)
    preview = commands.add_parser('preview')
    preview.add_argument('device_id', help='Permanent device ID')
    preview.add_argument('--parameters', required=True, help='JSON with the parameter reference and the wanted value')
    preview.add_argument('--mode', choices=['simulation', 'real'], default='simulation')
    preview.add_argument('--download-mode', choices=['full', 'par', 'grp', 'par,grp', 'auto'], default='full')
    preview.add_argument('--download-options',help='JSON with explicitly chosen memoryless download selectors')
    preview.add_argument('--first-hardware-trial', action='store_true',
                         help='First hardware trial: null job without a change, no write approval')
    execute = commands.add_parser('execute')
    execute.add_argument('device_id', help='Permanent device ID')
    execute.add_argument('--review-token', required=True)
    execute.add_argument('--approval-digest', required=True)
    execute.add_argument('--confirm-programming-and-restart', required=True, action='store_true')
    batch_preview = commands.add_parser('batch-preview', help='Check a batch list. Each device is checked on its own.')
    batch_preview.add_argument(
        '--device',
        nargs=2,
        action='append',
        required=True,
        metavar=('DEVICE_ID', 'PARAMETER_JSON'),
        help='Device ID and parameters as JSON, give it once per device',
    )
    batch_preview.add_argument('--mode', choices=['simulation', 'real'], default='simulation')
    batch_preview.add_argument('--download-mode', choices=['full', 'par', 'grp', 'par,grp', 'auto'], default='full')
    batch_execute = commands.add_parser(
        'batch-execute', help='Program the checked batch list one device after another with one confirmation.'
    )
    batch_execute.add_argument('--batch-token', required=True)
    batch_execute.add_argument('--batch-digest', required=True)
    batch_execute.add_argument('--confirm-programming-and-restart', required=True, action='store_true')
    commands.add_parser('batch-status', help='Show a batch list or the latest one.').add_argument('batch_id', nargs='?')
    commands.add_parser('status').add_argument('job_id', nargs='?')
    commands.add_parser('recover').add_argument('job_id')
    args = parser.parse_args(argv)
    from knxplain.devices.keys import require_device_id
    try:
        for device_id in (
            [args.device_id] if hasattr(args, 'device_id') else [d for d, _ in getattr(args, 'device', None) or []]
        ):
            require_device_id(device_id)
    except ValueError as error:
        parser.error(str(error))
    if args.command == 'batch-preview' and len({d for d, _ in args.device}) != len(args.device):
        parser.error('Each device may be in the batch list only once.')
    if args.server is None:
        from knxplain.settings import SettingsError, server_url
        try:
            args.server = server_url()
        except SettingsError as error:
            parser.error(str(error))

    def call(path, data=None):
        request = Request(args.server.rstrip('/') + path + '?language=en',
            data=json.dumps(data).encode() if data is not None else None,
            headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=30) as response:
                return json.load(response)
        except HTTPError as error:
            try:
                detail = json.load(error).get('detail', str(error))
            except (ValueError, AttributeError):
                detail = str(error)
            parser.exit(2, f'{detail}\n')
        except (URLError, TimeoutError, OSError):
            parser.exit(2, 'Request interrupted. First check the job state with status; no automatic retry.\n')
    if args.command == 'preview':
        current = call(f'/api/devices/{args.device_id}/configuration')
        body = {'fingerprint':current['fingerprint'], 'parameters':json.loads(args.parameters), 'mode':args.mode}
        if args.download_mode != 'full':
            body['download_mode'] = args.download_mode
        if args.download_options is not None:
            body['download_options']=json.loads(args.download_options)
        if args.first_hardware_trial:
            body['first_hardware_trial'] = True
        result = call(f'/api/devices/{args.device_id}/programming/preview', body)
    elif args.command == 'batch-preview':
        devices = []
        for device_id, parameters in args.device:
            devices.append(
                {
                    'device_id': device_id,
                    'fingerprint': call(f'/api/devices/{device_id}/configuration')['fingerprint'],
                    'parameters': json.loads(parameters),
                    'download_mode': args.download_mode,
                }
            )
        result = call('/api/programming/batch/preview', {'mode': args.mode, 'devices': devices})
    elif args.command == 'batch-execute':
        result = call('/api/programming/batch/execute', {
            'batch_token': args.batch_token, 'batch_digest': args.batch_digest, 'confirmed': True})
    elif args.command == 'batch-status':
        result = (
            call(f'/api/programming/batch/{args.batch_id}')
            if args.batch_id
            else (call('/api/programming').get('batch') or {})
        )
    elif args.command == 'execute':
        result = call(f'/api/devices/{args.device_id}/programming/execute', {
            'review_token':args.review_token, 'approval_digest':args.approval_digest, 'confirmed':True})
    elif args.command == 'recover':
        result = call(f'/api/programming/{args.job_id}/recover', {})
    else:
        result = call(f'/api/programming/{args.job_id}' if args.job_id else '/api/programming')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
