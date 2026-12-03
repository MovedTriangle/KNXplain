"""Index product databases and match them to native project device identities."""
import hashlib
from collections import defaultdict
from pathlib import Path

from knxplain.products.application import list_applications
from knxplain.products.database import product_files

PRODUCTS_FOLDER = "product-data"
PLACEHOLDER_HARDWARE = {"Dummy"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def used_applications(raw: dict) -> dict[str, list[str]]:
    """Application id -> device IDs that use it."""
    used: dict[str, list[str]] = defaultdict(list)
    for address, device in raw["devices"].items():
        if device["hardware_name"] not in PLACEHOLDER_HARDWARE and device.get("application"):
            used[device["application"]].append(address)
    return dict(used)


def index_files(directories: list[Path]) -> dict[str, list[Path]]:
    """Application id -> files that contain it."""
    index: dict[str, list[Path]] = defaultdict(list)
    for path in product_files(directories):
        try:
            for header in list_applications(path):
                index[header["Id"]].append(path)
        except Exception as err:
            print(f"skipped {path.name}: {err}")
    return index
