"""Print KNX bus telegrams, read-only. Usage: monitor_bus.py [--ip IP] [--tcp] [--seconds N] [--project projects/haus/project.json]."""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from knxplain.projects.format import read_project  # noqa: E402
from knxplain.transport.monitor import BusMonitor  # noqa: E402


def load_names(path: Path) -> tuple[dict, dict, dict]:
    if not path.exists():
        return {}, {}, {}
    project = read_project(path)
    gas = project["group_addresses"]
    dpts = {ga: v["dpt"] for ga, v in gas.items() if v.get("dpt")}
    ga_names = {ga: v["name"] for ga, v in gas.items()}
    dev_names = {d["individual_address"]: d["name"] for ia, d in project["devices"].items()}
    return dpts, ga_names, dev_names


async def run(args: argparse.Namespace) -> None:
    dpts, ga_names, dev_names = load_names(Path(args.project))
    async with BusMonitor(args.ip, tcp=args.tcp, group_address_dpts=dpts) as bus:
        print(f"connected to {args.ip}, listening (read-only)", flush=True)
        async for ev in bus.events():
            shown = f"{ev.value} {ev.unit or ''}".strip() if ev.value is not None else ev.raw
            print(
                f"{ev.timestamp:%H:%M:%S.%f}"[:-3],
                f"{ev.source:<9}{dev_names.get(ev.source, ''):<32.32}",
                f"-> {ev.destination:<8}{ga_names.get(ev.destination, ''):<36.36}",
                f"{ev.service.replace('GroupValue', ''):<9}{shown}",
                flush=True,
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", default="10.10.1.61")
    parser.add_argument("--tcp", action="store_true")
    parser.add_argument("--seconds", type=float, default=0)
    parser.add_argument("--project", default="projects/haus/project.json")
    args = parser.parse_args()
    try:
        asyncio.run(asyncio.wait_for(run(args), args.seconds or None))
    except (KeyboardInterrupt, asyncio.TimeoutError):
        pass


if __name__ == "__main__":
    main()
