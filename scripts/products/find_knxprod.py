"""Find product databases (.knxprod) that fit the applications used in a project. Reads files in memory only.

Matches in three levels: the exact application (same id and hash), another version of the same application
(same manufacturer and application number), and products with the same order number.
Usage: find_knxprod.py DIRECTORY [--knxproj samples/home.knxproj] [--project projects/haus/project.json]
"""
import argparse
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from knxplain.projects.format import read_project  # noqa: E402
from knxplain.products.application import application_entry  # noqa: E402
from knxplain.products.database import ProductDatabaseError, product_files, xml_database  # noqa: E402

ATTRS = ("Id", "ApplicationNumber", "ApplicationVersion", "MaskVersion", "Name", "Hash")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def application_header(archive: zipfile.ZipFile, name: str) -> dict:
    with archive.open(name) as stream:
        for _, element in ElementTree.iterparse(stream, events=("start",)):
            if _local(element.tag) == "ApplicationProgram":
                return {key: element.get(key) for key in ATTRS}
    return {}


def read_products(archive: zipfile.ZipFile) -> list[dict]:
    products = []
    for name in archive.namelist():
        if name.endswith("Hardware.xml"):
            root = ElementTree.fromstring(archive.read(name))
            for element in root.iter():
                if _local(element.tag) == "Product" and element.get("OrderNumber"):
                    products.append({"order": element.get("OrderNumber"), "text": element.get("Text", "")})
    return products


def scan_directory(directory: Path) -> tuple[list[dict], list[str]]:
    found, broken = [], []
    for path in product_files([directory]):
        try:
            with zipfile.ZipFile(xml_database(path)) as archive:
                apps = [application_header(archive, n) for n in archive.namelist() if "_A-" in n and n.endswith(".xml") and n.count("/") == 1]
                products = read_products(archive)
        except (zipfile.BadZipFile, ElementTree.ParseError, OSError, ProductDatabaseError) as err:
            broken.append(f"{path.name}: {err}")
            continue
        found.extend({"file": path.name, "app": app, "products": products} for app in apps if app)
    return found, broken


def normalize(order: str) -> str:
    return "".join(ch for ch in order.lower() if ch.isalnum())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("--knxproj", default="samples/home.knxproj")
    parser.add_argument("--project", default="projects/haus/project.json")
    args = parser.parse_args()
    project = read_project(Path(args.project))
    available, broken = scan_directory(Path(args.directory))
    print(f"{len({a['file'] for a in available})} product databases with {len(available)} applications, {len(broken)} unreadable")
    by_number = defaultdict(list)
    for entry in available:
        by_number[(entry["app"]["Id"].split("_")[0], entry["app"]["ApplicationNumber"])].append(entry)
    by_order = defaultdict(list)
    for entry in available:
        for product in entry["products"]:
            by_order[normalize(product["order"])].append((entry["file"], product["text"]))
    with zipfile.ZipFile(args.knxproj) as archive:
        project_apps = {d["application"] for d in project["devices"].values()}
        headers = {a: application_header(archive, application_entry(a)) for a in sorted(project_apps) if application_entry(a) in archive.namelist()}
    for app_id, header in headers.items():
        devices = [f"{ia} {d['name'][:26]}" for ia, d in project["devices"].items() if d["application"] == app_id]
        print(f"\n{header['Name'][:44]} [{app_id}] version {header['ApplicationVersion']}  <- {', '.join(devices)[:90]}")
        same = by_number.get((app_id.split("_")[0], header["ApplicationNumber"]), [])
        for entry in same:
            relation = "EXACT (same hash)" if entry["app"]["Hash"] == header["Hash"] else (
                f"version {entry['app']['ApplicationVersion']} ({'newer' if int(entry['app']['ApplicationVersion']) > int(header['ApplicationVersion']) else 'older'})")
            print(f"    {relation:<22}{entry['file']}  [{entry['app']['Id']}]")
        if not same:
            orders = {normalize(d["order_number"]) for d in project["devices"].values() if d["application"] == app_id}
            hits = [h for o in orders for h in by_order.get(o, [])]
            print("    no file with this application number;", f"order number matches: {hits[:3]}" if hits else "no order number match either")
    if broken:
        print("\nunreadable:", broken)


if __name__ == "__main__":
    main()
