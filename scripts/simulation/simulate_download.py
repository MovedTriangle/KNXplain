"""Rehearse the unchanged Schneider 1.1.7 archive using an in-memory device only."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from knxplain.downloads.runtime import WaitPolicy  # noqa: E402
from knxplain.transport.apdu import APDUCapacity  # noqa: E402
from knxplain.simulation.download import Fault
from knxplain.simulation.adapter.simulator import simulate_archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='Verified v5 offline ZIP for 1.1.7')
    parser.add_argument('--output', type=Path, help='New JSON report file')
    parser.add_argument('--fault', help='SERVICE:OCCURRENCE:KIND, e.g. UserMemoryWrite:1:timeout_after_apply')
    parser.add_argument('--request-apdu-limit', type=int, default=16, help='Simulator request capacity in APCI/data bytes (default: 16)')
    parser.add_argument('--response-apdu-limit', type=int, default=16, help='Simulator response capacity in APCI/data bytes (default: 16)')
    parser.add_argument('--transition-delay', type=float, default=0, help='Simulated Unloading/LoadCompleting delay in seconds')
    parser.add_argument('--state-timeout', type=float, default=30.0)
    parser.add_argument('--poll-interval', type=float, default=.1)
    parser.add_argument('--max-state-polls', type=int, default=4096)
    parser.add_argument('--stuck-transitions', action='store_true')
    parser.add_argument('--memory-verify-mode', action='store_true', help='Select RCoV: establish and confirm PID14 Verify Mode per simulated connection')
    args = parser.parse_args()
    if args.output and args.output.exists(): parser.error('Report already exists')
    try:
        fields = args.fault.split(':') if args.fault else None
        if fields is not None and len(fields) != 3: parser.error('Fault format: SERVICE:OCCURRENCE:KIND')
        faults = [Fault(fields[0], int(fields[1]), fields[2])] if fields else []
        report = asyncio.run(simulate_archive(args.archive.read_bytes(), faults=faults,
                                               capacity=APDUCapacity(args.request_apdu_limit, args.response_apdu_limit),
                                               transition_delay=args.transition_delay, stuck_transitions=args.stuck_transitions,
                                               wait_policy=WaitPolicy(args.state_timeout, args.poll_interval, args.max_state_polls),
                                               memory_verify_mode=args.memory_verify_mode))
    except (ValueError, IndexError) as error:
        parser.error(str(error))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    print(json.dumps({k: v for k, v in report.items() if k not in {'trace', 'property_reads', 'property_descriptions', 'state_waits'}}, ensure_ascii=False, indent=2))
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
