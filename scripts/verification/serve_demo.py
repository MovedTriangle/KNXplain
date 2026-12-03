"""Serve a synthetic demo project on loopback for browser checks of the web interface.

The project lives in a temporary folder and is removed on exit. There is no gateway, no `projects/` folder and no
KNXPLAIN_* variable: the server cannot reach a KNX bus. It stops when the port is taken, other servers are left alone.
`--telegrams` adds two switch functions and feeds synthetic group telegrams (one per second, now and then an unknown address and a burst)
into the bus stream `/ws/bus` through `app.state.publish_bus_event`, for the monitor view. Nothing reaches a bus.
`--with-products` adds one device with real product data: the MDT motion detector of the tracked evidence archive, its product
file and its stored reading are copied into the temporary project (library calls only, nothing from `tests/` is imported).
"""
import argparse
import asyncio
import json
import os
import socket
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

HOST = "127.0.0.1"
PRODUCT_ARCHIVE = ROOT / "tests/fixtures/evidence/archives/led-parameter-write/corrected-task-candidate.zip"
PRODUCT_DEVICE_NAME = "MDT Bewegungsmelder (Produktdaten)"
SLUG = "demo"
ROOMS_PER_FLOOR = 10
OBJECTS_PER_ROOM = 10  # button: 3 senders + 1 temperature, actuator: 4 receivers, dimmer: 2 receivers
ROOMS_PER_MIDDLE_GROUP = 200  # sub groups 0..199 of one middle group
MAX_OBJECTS = 8 * ROOMS_PER_MIDDLE_GROUP * OBJECTS_PER_ROOM
SWITCH = {"main": 1, "sub": 1}
DIMMING = {"main": 3, "sub": 7}
VALUE = {"main": 5, "sub": 1}
TEMPERATURE = {"main": 9, "sub": 1}


def _key(text: str) -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, "knxplain:demo:" + text).hex


PRODUCT_DEVICE_ID = _key("product-device")

def _individual_address(number: int) -> str:
    return f"{1 + number // (16 * 255)}.{(number // 255) % 16}.{number % 255 + 1}"


def _object(device: str, number: int, text: str, function: str, dpt: dict, sends: bool, links: list[str]) -> dict:
    flags = {"read": False, "write": not sends, "communication": True, "update": False, "read_on_init": False, "transmit": sends}
    return {"name": text, "number": number, "text": text, "function_text": function, "description": "",
            "device_id": device, "device_application": "M-0001_A-0001", "module_def": None, "channel": None,
            "dpts": [dpt], "object_size": "1 Bit", "dpas": None, "flags": flags, "group_address_links": links}


def _device(project: dict, number: int, name: str, hardware: str, order: str, objects: list[tuple]) -> str:
    """Add a device with its objects. `objects` holds (text, function, dpt, sends, group addresses)."""
    from knxplain.devices.keys import profile_name
    key = _key(f"device-{number}")
    ids = [f"{key}/O-{index}" for index in range(1, len(objects) + 1)]
    device = {"name": name, "hardware_name": hardware, "manufacturer_name": "Demo", "order_number": order,
              "communication_object_ids": ids, "device_id": key, "individual_address": _individual_address(number)}
    device["profile_name"] = profile_name(device, key)
    project["devices"][key] = device
    for index, (text, function, dpt, sends, links) in enumerate(objects, 1):
        project["communication_objects"][ids[index - 1]] = _object(key, index, text, function, dpt, sends, links)
    return key


def _address(project: dict, room_index: int, name: str, members: list[str]) -> str:
    address = f"1/{room_index // ROOMS_PER_MIDDLE_GROUP}/{room_index % ROOMS_PER_MIDDLE_GROUP}"
    project["group_addresses"][address] = {"name": name, "dpt": SWITCH, "communication_object_ids": members}
    return address


def _room(project: dict, index: int) -> str:
    """One room with a button, a switch actuator and a dimmer. Channel 1 of the actuator follows button 1."""
    name = f"Raum {index + 1}"
    first = index * 3
    address = f"1/{index // ROOMS_PER_MIDDLE_GROUP}/{index % ROOMS_PER_MIDDLE_GROUP}"
    button = _device(project, first, f"Taster {index + 1}", "Taster 4-fach", "T4", [
        ("Taste A", "Schalten", SWITCH, True, [address]), ("Taste B", "Schalten", SWITCH, True, []),
        ("Taste C", "Schalten", SWITCH, True, []), ("Temperatur", "Messwert", TEMPERATURE, True, [])])
    actuator = _device(project, first + 1, f"Schaltaktor {index + 1}", "Schaltaktor 4-fach", "S4", [
        (f"Kanal {channel}", "Schalten", SWITCH, False, [address] if channel == 1 else []) for channel in range(1, 5)])
    dimmer = _device(project, first + 2, f"Dimmaktor {index + 1}", "Dimmaktor 1-fach", "D1", [
        ("Dimmen", "Dimmen", DIMMING, False, []), ("Helligkeitswert", "Wert", VALUE, False, [])])
    _address(project, index, f"Licht {name}", [f"{actuator}/O-1", f"{button}/O-1"])
    project["rooms"].append((name, [button, actuator, dimmer]))
    return name


def _locations(rooms: list[tuple[str, list[str]]]) -> dict:
    floors: dict = {}
    for index, (name, devices) in enumerate(rooms):
        floor = f"Etage {index // ROOMS_PER_FLOOR + 1}"
        spaces = floors.setdefault(floor, {"type": "Floor", "identifier": f"F-{len(floors) + 1}", "devices": [], "spaces": {}})["spaces"]
        spaces[name] = {"type": "Room", "identifier": f"R-{index + 1}", "devices": devices, "spaces": {}}
    return {"Demohaus": {"type": "Building", "identifier": "B-1", "devices": [], "spaces": floors}}


def build_demo_project(objects: int) -> dict:
    """Format-6 project data with at least `objects` communication objects. Synthetic and deterministic."""
    if not 1 <= objects <= MAX_OBJECTS:
        raise ValueError(f"The number of objects must be between 1 and {MAX_OBJECTS}.")
    project: dict = {"info": {"name": "Demo", "group_address_style": "ThreeLevel"}, "devices": {}, "communication_objects": {},
                     "group_addresses": {}, "group_ranges": {}, "locations": {}, "topology": {},
                     "addressing": {"scheme": "trade-area-function", "version": 1, "areas": {}}, "function_units": {}, "rooms": []}
    for index in range(-(-objects // OBJECTS_PER_ROOM)):
        _room(project, index)
    project["group_addresses"]["9/0/0"] = {"name": "Unbenutzt", "dpt": None, "communication_object_ids": []}
    middles = {int(address.split("/")[1]) for address in project["group_addresses"] if address.startswith("1/")}
    project["group_ranges"] = {"1": {"name": "Licht", "group_ranges": {
        f"1/{middle}": {"name": f"Bereich {middle}", "group_ranges": {}} for middle in sorted(middles)}}}
    project["locations"] = _locations(project.pop("rooms"))
    return project


def _product_evidence() -> tuple[bytes, dict]:
    """(product file, stored snapshot) of the tracked MDT motion detector evidence. Read only: the project gets copies."""
    with zipfile.ZipFile(PRODUCT_ARCHIVE) as archive:
        return archive.read("product.knxprod"), json.loads(archive.read("reading.json"))["snapshot"]


def add_product_device(project: dict, address: str, application: str) -> str:
    """Add the device of the product evidence to the first room. Its address must be free in the synthetic project."""
    from knxplain.devices.keys import profile_name
    if any(device["individual_address"] == address for device in project["devices"].values()):
        raise ValueError(f"The address {address} is already taken in the demo project.")
    device = {"name": PRODUCT_DEVICE_NAME, "hardware_name": "SCN-BWM55.02/.G2 Motion Detector 55", "manufacturer_name": "MDT technologies",
              "order_number": "SCN-BWM55.02", "application": application, "communication_object_ids": [],
              "device_id": PRODUCT_DEVICE_ID, "individual_address": address}
    device["profile_name"] = profile_name(device, PRODUCT_DEVICE_ID)
    project["devices"][PRODUCT_DEVICE_ID] = device
    floors = project["locations"]["Demohaus"]["spaces"]
    next(iter(next(iter(floors.values()))["spaces"].values()))["devices"].append(PRODUCT_DEVICE_ID)
    return PRODUCT_DEVICE_ID


def _store_product_data(store, product: bytes, snapshot: dict) -> None:
    """The product file in the project's product folder and the snapshot as the device's stored reading (no bus)."""
    from knxplain.configuration.reader import save_reading
    from knxplain.products.application import Application
    store.ensure_folders()
    target = store.product_data_folder / "device.knxprod"
    target.write_bytes(product)
    application = Application.load(target, snapshot["application"])
    save_reading(store.device_profiles_folder, snapshot, application, device=store.data["devices"][PRODUCT_DEVICE_ID])


FEED_ROOMS = 2
UNKNOWN_ADDRESS = "7/7/7"
BURST = 120
SECONDS_BETWEEN_TELEGRAMS = 1.0


class Feed:
    """What the telegram feeder needs: the project apps the launcher built and the (sender, group address) pairs of the demo functions."""

    def __init__(self) -> None:
        self.apps: list = []
        self.scenarios: list[tuple[str, str]] = []


def add_demo_functions(project: dict, rooms: int = FEED_ROOMS) -> list[tuple[str, str]]:
    """A switch function per room on the free objects Taste B and Kanal 2, planned like the interface does. Returns the pairs
    (individual address of the button, group address of the function) for the telegram feeder."""
    from knxplain.projects.functions import plan_function
    from knxplain.projects.model import ProjectModel
    found = []
    for index in range(rooms):
        model = ProjectModel(project)
        button, actuator = _key(f"device-{index * 3}"), _key(f"device-{index * 3 + 1}")
        plan = plan_function(model, template_id="switch", name=f"Deckenlicht Raum {index + 1}", room_id=f"R-{index + 1}",
                             bindings={"switch": [f"{button}/O-2", f"{actuator}/O-2"]})
        if not plan.ok:
            raise ValueError(f"The demo function could not be planned: {plan.errors}")
        project.update(model.with_changes(list(plan.changes)).project_data())
        found.append((project["devices"][button]["individual_address"], project["function_units"][plan.function["id"]]["roles"]["switch"]["address"]))
    return found


def build_demo_app(objects: int, directory: Path, with_products: bool = False, feed: Feed | None = None):
    """The launcher with the demo project open. The project app has no gateway: the bus is unreachable.
    `with_products` adds the MDT motion detector of the evidence archive with its product file and stored reading.
    `feed` adds the demo functions and collects the project apps for the telegram feeder."""
    from knxplain.projects.storage import ProjectStore
    from knxplain.web.app import create_app
    from knxplain.web.launcher import Launcher

    def build(path: Path):
        app = create_app(store=ProjectStore.open(path), gateway_ip=None, draft_path=path.parent / "draft.json", bus=False)
        if feed is not None:
            feed.apps.append(app)
        return app

    projects = Path(directory) / "projects"
    data = build_demo_project(objects)
    evidence = _product_evidence() if with_products else None
    if evidence:
        add_product_device(data, evidence[1]["address"], evidence[1]["application"])
    if feed is not None:
        feed.scenarios = add_demo_functions(data)
    store = ProjectStore.create(projects / SLUG / "project.json", data, "Demo")
    if evidence:
        _store_product_data(store, *evidence)
    return Launcher(projects, open_at_start=store.path, build=build)


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # like uvicorn: a closing socket does not block
        try:
            probe.bind((HOST, port))
        except OSError:
            return False
    return True


def clear_knxplain_environment() -> None:
    """Drop every KNXPLAIN_* variable: the mask store reads KNXPLAIN_CATALOG and KNXPLAIN_PROJECTS from the environment."""
    for name in [name for name in os.environ if name.startswith("KNXPLAIN_")]:
        del os.environ[name]


def _event(source: str, destination: str, on: bool):
    from datetime import datetime, timezone
    from knxplain.transport.monitor import BusEvent
    return BusEvent(datetime.now(timezone.utc).astimezone(), source, destination, "GroupValueWrite", "0x01" if on else "0x00",
                    "Switch.ON" if on else "Switch.OFF", None)


async def feed_telegrams(feed: Feed) -> None:
    """One synthetic telegram per second into the stream of the open project: a demo function, every 4th time an unknown address,
    every 10th time a burst of the same address. Runs until the server stops."""
    while not feed.apps:
        await asyncio.sleep(0.2)
    tick = 0
    while True:
        publish = feed.apps[-1].state.publish_bus_event
        source, address = feed.scenarios[tick % len(feed.scenarios)]
        publish(_event(source, UNKNOWN_ADDRESS if tick % 4 == 3 else address, tick % 2 == 0))
        if tick % 10 == 9:
            for _ in range(BURST):
                publish(_event(source, address, True))
        tick += 1
        await asyncio.sleep(SECONDS_BETWEEN_TELEGRAMS)


async def serve(app, port: int, feed: Feed | None) -> None:
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port))
    task = asyncio.create_task(feed_telegrams(feed)) if feed is not None else None
    try:
        await server.serve()
    finally:
        if task is not None:
            task.cancel()


def main(argv: list[str] | None = None) -> int:
    from knxplain.i18n import DEFAULT_LANGUAGE, LANGUAGES, set_language
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8471)
    parser.add_argument("--objects", type=int, default=40, help="minimum number of communication objects")
    parser.add_argument("--with-products", action="store_true", help="add the MDT motion detector with real product data and reading")
    parser.add_argument("--telegrams", action="store_true", help="add two functions and feed synthetic group telegrams into /ws/bus (monitor view)")
    parser.add_argument("--language", choices=LANGUAGES, default=DEFAULT_LANGUAGE, help="language of the interface, like [ui] language")
    args = parser.parse_args(argv)
    set_language(args.language)
    if not port_is_free(args.port):
        print(f"Port {args.port} is in use. Nothing was started, existing processes are untouched.", file=sys.stderr)
        return 2
    clear_knxplain_environment()
    feed = Feed() if args.telegrams else None
    with tempfile.TemporaryDirectory(prefix="knxplain-demo-") as folder:
        app = build_demo_app(args.objects, Path(folder), with_products=args.with_products, feed=feed)
        print(f"Demo server: http://{HOST}:{args.port}/  (temporary folder: {folder})", flush=True)
        if args.with_products:
            print(f"Device with product data: {PRODUCT_DEVICE_NAME}, #parameters/{PRODUCT_DEVICE_ID}", flush=True)
        asyncio.run(serve(app, args.port, feed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
