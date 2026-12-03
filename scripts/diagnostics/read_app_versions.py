"""Read-only: which application (number and version) is loaded in each device, compared with the project.

Uses the selected mask's program identity and the current project model. Never writes.
Usage: read_app_versions.py --ip IP --project PROJECT --only IA [IA ...]
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402
from xknx.telegram import IndividualAddress  # noqa: E402

from knxplain.projects.model import ProjectModel  # noqa: E402
from knxplain.devices.reader import read_device_mask, read_program_version  # noqa: E402


async def loaded_version(conn, mask) -> tuple[int, int] | None:
    """Return (application number, version) of the loaded application, or None if it cannot be read."""
    program = await read_program_version(conn, mask)
    return None if program is None else (program.number, program.version)


async def main(args: argparse.Namespace) -> None:
    model = ProjectModel.load(Path(args.project))
    scannable = set(model.scannable_devices())
    targets = []
    for address in dict.fromkeys(args.only):
        device_id = model.device_id_at_address(address)
        if device_id not in scannable:
            raise ValueError(f"No readable project device at address {address}.")
        targets.append(device_id)
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    async with XKNX(connection_config=config) as xknx:
        for device_id in targets:
            address, name = model.individual_address(device_id), model.device_name(device_id)
            expected = model.project_application_version(device_id)
            try:
                async with xknx.management.connection(IndividualAddress(address)) as conn:
                    mask = await read_device_mask(conn)
                    found = await asyncio.wait_for(loaded_version(conn, mask), 60)
            except Exception as err:
                print(f"{address:<8}{name[:32]:<34}project={expected}  device: not readable ({type(err).__name__})")
                continue
            verdict = "same" if found == expected else "DIFFERENT"
            print(f"{address:<8}{name[:32]:<34}project={expected}  device={found}  {verdict}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--only", nargs="+", required=True, help="Individual addresses of the selected project devices")
    asyncio.run(main(parser.parse_args()))
