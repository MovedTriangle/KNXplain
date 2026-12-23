"""Read-only: list the management steps of one device in a capture, or compare them with a simulator run.

A capture is an ETS bus monitor export (.xml) or a Wireshark capture. A Wireshark capture needs tshark. Never talks to a bus and never writes a device.
Usage: compare_capture.py CAPTURE --device 1.1.5 [--simulation CALLS.json] [--port 3671]
CALLS.json is a list of simulator requests (`SimulatedSystemBDevice.calls`, or the `trace` of a download report)
with `data` as a hex string. Differences do not change the exit code.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from knxplain.diagnostics.capture import (  # noqa: E402
    compare,
    format_step,
    frames_from_tshark,
    steps_from_communication_log,
    steps_from_frames,
    steps_from_simulation,
    to_device_only,
)


def tshark_fields(capture: Path, port: int) -> str:
    command = ["tshark", "-r", str(capture), "-T", "fields",
               "-e", "tcp.stream", "-e", "tcp.srcport", "-e", "tcp.payload", "-e", "udp.payload",
               "-Y", f"(tcp.port == {port} || udp.port == {port}) && !tcp.analysis.retransmission"]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def capture_steps(capture: Path, device: str, port: int):
    """An ETS bus monitor export (.xml) is read directly, a Wireshark capture through tshark."""
    if capture.suffix.lower() == ".xml":
        return steps_from_communication_log(capture.read_text(encoding="utf-8"), device=device)
    return steps_from_frames(frames_from_tshark(tshark_fields(capture, port)), device=device)


def load_calls(path: Path) -> list[dict]:
    calls = json.loads(path.read_text())
    return [{**call, "data": bytes.fromhex(call["data"])} if isinstance(call.get("data"), str) else call
            for call in calls]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("capture", type=Path)
    parser.add_argument("--device", required=True, help="individual address, for example 1.1.5")
    parser.add_argument("--simulation", type=Path)
    parser.add_argument("--port", type=int, default=3671)
    args = parser.parse_args()
    steps = capture_steps(args.capture, args.device, args.port)
    if args.simulation is None:
        print("\n".join(format_step(step) for step in steps))
        return
    simulated = steps_from_simulation(load_calls(args.simulation), device=args.device)
    differences = compare(to_device_only(steps), simulated)
    for difference in differences:
        shown = [format_step(s) for s in (difference.reference, difference.candidate) if s]
        print(f"{difference.kind:<8}", " | ".join(shown))
    print(f"{len(differences)} difference(s)")


if __name__ == "__main__":
    main()
