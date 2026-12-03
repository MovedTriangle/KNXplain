"""Read-only device scan: ask each device for its mask version and compare it with the project.

Sends only A_Connect, A_DeviceDescriptor_Read and A_Disconnect (rate limited by xknx). Never writes.
Usage: scan_devices.py [--ip IP] [--only DEVICE_ID ...] [--project projects/haus/project.json] [--knxproj FILE] [--out FILE]
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402
from xknx.management.procedures import dmp_connect_r_co  # noqa: E402
from xknx.telegram import IndividualAddress  # noqa: E402

from knxplain.projects.format import read_project  # noqa: E402
from knxplain.products.application import read_mask_version  # noqa: E402

DEVICE_TIMEOUT_SECONDS = 20
SKIP_HARDWARE = {"Dummy"}


def hexmask(value: int | None) -> str | None:
    return None if value is None else f"{value:#06x}"


async def scan_device(xknx: XKNX, address: str) -> dict:
    started = time.monotonic()
    try:
        async with xknx.management.connection(IndividualAddress(address)) as conn:
            mask = await asyncio.wait_for(dmp_connect_r_co(conn), DEVICE_TIMEOUT_SECONDS)
        return {"mask": hexmask(mask), "seconds": round(time.monotonic() - started, 2), "error": None}
    except Exception as err:  # report per device, keep scanning
        return {"mask": None, "seconds": round(time.monotonic() - started, 2), "error": f"{type(err).__name__}: {err}"}


async def run(args: argparse.Namespace) -> list[dict]:
    project = read_project(Path(args.project))
    wanted = args.only or [ia for ia, d in project["devices"].items() if d["hardware_name"] not in SKIP_HARDWARE]
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    results = []
    async with XKNX(connection_config=config) as xknx:
        for address in wanted:
            device = project["devices"][address]
            expected = hexmask(read_mask_version(Path(args.knxproj), device["application"]))
            outcome = await scan_device(xknx, device["individual_address"])
            row = {"device_id": address, "address": device["individual_address"], "name": device["name"], "hardware": device["hardware_name"], "expected_mask": expected, **outcome}
            row["matches_project"] = row["mask"] is not None and row["mask"].lower() == (expected or "").lower()
            results.append(row)
            print(f"{address:<8}{device['name'][:34]:<36}expected={expected} found={row['mask']} {'OK' if row['matches_project'] else 'DIFF'} "
                  f"{row['seconds']}s {row['error'] or ''}", flush=True)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", default="10.10.1.61")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--project", default="projects/haus/project.json")
    parser.add_argument("--knxproj", default="samples/home.knxproj")
    parser.add_argument("--out", default="projects/haus/device-scan.json")
    args = parser.parse_args()
    results = asyncio.run(run(args))
    Path(args.out).write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print(f"\n{sum(r['matches_project'] for r in results)}/{len(results)} match the project -> {args.out}")


if __name__ == "__main__":
    main()
