"""Discover KNX/IP gateways (read-only KNXnet/IP search request). Usage: scan_gateway.py [timeout_seconds]."""
import asyncio
import sys

from xknx import XKNX
from xknx.io import GatewayScanner


async def main() -> None:
    timeout = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
    xknx = XKNX()
    for gw in await GatewayScanner(xknx, timeout_in_seconds=timeout).scan():
        print(
            f"{gw.name} ip={gw.ip_addr}:{gw.port} mac={gw.mac_address} ia={gw.individual_address} "
            f"routing={gw.supports_routing} tunnel_udp={gw.supports_tunnelling} "
            f"tunnel_tcp={gw.supports_tunnelling_tcp} secure={gw.supports_secure} "
            f"multicast={gw.multicast_address} via={gw.local_interface}/{gw.local_ip}"
        )


if __name__ == "__main__":
    asyncio.run(main())
