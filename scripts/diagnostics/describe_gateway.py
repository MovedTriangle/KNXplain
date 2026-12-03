"""Unicast KNXnet/IP description request (read-only, uses no tunnel slot). Usage: describe_gateway.py IP [PORT]."""
import socket
import sys

FAMILIES = {2: "core", 3: "device_mgmt", 4: "tunnelling", 5: "routing", 6: "remote_log", 7: "remote_conf", 8: "objsrv", 9: "security"}
HEADER = bytes([0x06, 0x10, 0x02, 0x03, 0x00, 0x0E])
ROUTE_BACK_HPAI = bytes([0x08, 0x01, 0, 0, 0, 0, 0, 0])


def parse(data: bytes) -> None:
    pos = 6
    while pos < len(data):
        length, kind = data[pos], data[pos + 1]
        body = data[pos + 2 : pos + length]
        if kind == 1:
            area, line, dev = body[2] >> 4, body[2] & 0xF, body[3]
            print(f"name={body[28:58].split(b'\0')[0].decode(errors='replace')}")
            print(f"individual_address={area}.{line}.{dev} medium=0x{body[0]:02x}")
            print(f"serial={body[6:12].hex()} mac={body[16:22].hex(':')}")
            print(f"multicast={'.'.join(map(str, body[12:16]))}")
        elif kind == 2:
            print("services:", ", ".join(f"{FAMILIES.get(body[i], body[i])} v{body[i + 1]}" for i in range(0, len(body), 2)))
        pos += length


def main() -> None:
    ip, port = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3671
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(3)
        sock.sendto(HEADER + ROUTE_BACK_HPAI, (ip, port))
        data, _ = sock.recvfrom(1024)
    parse(data)


if __name__ == "__main__":
    main()
