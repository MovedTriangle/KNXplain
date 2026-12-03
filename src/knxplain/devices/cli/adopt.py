"""Take over a device into the project from the device itself and the product databases (.knxprod) of the project.

Reads the device (read-only) and changes only the local project file. Without --apply nothing is saved.
Usage: python -m knxplain.devices.cli.adopt ADDRESS [--project projects/haus/project.json] [--apply] [--ip IP]
"""
import argparse
import asyncio
import sys
from pathlib import Path


from xknx import XKNX
from xknx.io import ConnectionConfig, ConnectionType

from knxplain.devices.acquisition import AdoptionError, adoption_for_report, read_device_report
from knxplain.projects.object_flags import settings_update
from knxplain.projects.storage import ProjectStore


async def read(address: str, ip: str, directories):
    config = ConnectionConfig(
        connection_type=ConnectionType.TUNNELING, gateway_ip=ip, route_back=True, auto_reconnect=False
    )
    async with XKNX(connection_config=config) as xknx:
        from knxplain.devices.masks.catalog import MaskCatalog
        from knxplain.products.database import product_files
        catalog = MaskCatalog.from_products(product_files(directories))
        return await read_device_report(xknx.management, address, catalog=catalog)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    parser.add_argument("--device-id", help="Select an existing project device explicitly by its ID")
    parser.add_argument("--project", default="projects/haus/project.json")
    parser.add_argument("--ip", default="10.10.1.61")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    store = ProjectStore.open(Path(args.project))
    report = asyncio.run(read(args.address, args.ip, store.product_directories()))
    try:
        new, messages = adoption_for_report(
            store.data, args.address, report, store.product_directories(), device_id=args.device_id
        )
    except AdoptionError as err:
        sys.exit(f"{err} Nothing changed.")
    print(f"order info reported by the device: {report.order_info!r}")
    for message in messages:
        print(" -", message)
    if not args.apply:
        print("dry run, nothing saved (use --apply to change the project file)")
        return
    store.save(
        "adopt_device",
        [
            f"{args.address}: {next(
                d['name'] for d in new['devices'].values() if d['individual_address'] == args.address
            )}"
        ],
        data=new,
        meta_update=settings_update(new, store.settings),
    )
    print(f"saved to {store.path}, backup in {store.folder / 'backups'}")


if __name__ == "__main__":
    main()
