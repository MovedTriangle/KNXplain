"""Read-only: read address and association tables of devices and compare them with the project.

Sends only connect, descriptor, property and memory READ requests. Never writes. Uses the same code as the web app.
Usage: scan_tables.py [--ip IP] [--only 1.1.2 ...] [--project projects/haus/project.json] [--out projects/haus/scan.json]
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402

from knxplain.projects.model import ProjectModel  # noqa: E402
from knxplain.devices.scan import scan_device  # noqa: E402


def summarize(row: dict) -> str:
    base = f"{row['address']:<8}{row['name'][:34]:<36}{row['mask'] or '-':<8}{row['status']:<8}"
    if row["status"] == "differs":
        return f"{base} missing={len(row['missing_in_device'])} extra={len(row['extra_in_device'])} ({row['seconds']}s)"
    return f"{base} {row.get('error', '')} ({row['seconds']}s)"


async def run(args: argparse.Namespace) -> list[dict]:
    model = ProjectModel.load(Path(args.project))
    wanted = args.only or model.scannable_devices()
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    rows = []
    async with XKNX(connection_config=config) as xknx:
        for address in wanted:
            rows.append(await scan_device(xknx.management, model, address))
            print(summarize(rows[-1]), flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", default="10.10.1.61")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--project", default="projects/haus/project.json")
    parser.add_argument("--out", default="projects/haus/scan.json")
    args = parser.parse_args()
    rows = asyncio.run(run(args))
    Path(args.out).write_text(json.dumps({"finished": None, "rows": rows}, indent=1, ensure_ascii=False))
    counts = {s: sum(r["status"] == s for r in rows) for s in ("match", "differs", "error")}
    print(f"\n{counts} -> {args.out}")


if __name__ == "__main__":
    main()
