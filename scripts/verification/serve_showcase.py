"""Serve a showcase project on loopback: every view of the web interface has something to look at.

Base is the tracked house of the evidence fixtures (26 real devices of MDT, Busch-Jaeger, Gira, Enertex and Schneider with their product
files, stored readings, rooms and 108 group addresses). The project lives in a temporary folder and is removed on exit; the fixture is only
read. There is no gateway and no KNXPLAIN_* variable: the server cannot reach a KNX bus, nothing is written to a device. The ETS project name
and address of the fixture are replaced by a made-up house.

What the views show: the building (with a room added, one room renamed), the rooms with all devices, three saved functions and two planned
ones (the change bar and "Übertragen → Diff"), a Gewerk of its own (Garten, number 20), a room template, a configuration draft for the
motion detector ("Übertragen → Senden", "Parameter"), two test cases (one passes, one deviates) and synthetic telegrams in the bus monitor.

    .venv/bin/python scripts/verification/serve_showcase.py [--port 8472] [--no-telegrams]
"""
import argparse
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import serve_demo  # noqa: E402  (the port check, the environment and the telegram feeder of the plain demo)

FIXTURE = ROOT / "tests/fixtures/evidence/projects/haus"
SLUG = "demohaus"
ORIGIN = {"Origin": "http://testserver"}
HOUSE_NAME = "Demohaus"
ADDRESS = {"street": "Musterstraße 1", "postal_code": "12345", "city": "Musterstadt", "country": "Deutschland"}  # i18n-ok: data of the German demo house


def write_project_files(folder: Path) -> Path:
    """The fixture as a current project: schema envelope, profiles, readings and the product files of the fixture."""
    from knxplain.projects.format import SCHEMA_VERSION
    folder.mkdir(parents=True)
    document = json.loads((FIXTURE / "project-v5.json").read_text(encoding="utf-8"))
    document.update(schema_version=SCHEMA_VERSION, addressing={"scheme": "trade-area-function", "version": 1, "areas": {}}, function_units={})
    path = folder / "project.json"
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(FIXTURE / "device-profiles", folder / "device-profiles")
    shutil.copytree(FIXTURE / "device-readings", folder / "device-readings")
    (folder / "product-data").mkdir()
    for product in (FIXTURE / "products").glob("*.knxprod"):
        shutil.copy(product, folder / "product-data" / product.name)
    return path


def _find(nodes: list, name: str, kind: str | None = None) -> dict | None:
    for node in nodes:
        if node["name"] == name and kind in (None, node["type"]):
            return node
        found = _find(node["spaces"], name, kind) if node["spaces"] else None
        if found:
            return found
    return None


def _free_object(model, address: str, text: str, *, receives: bool, skip: int = 0) -> str:
    """The id of the `skip`-th object of the device at `address` that has no group address yet, the given direction and `text` in its function."""
    device = next(d["id"] for d in model.device_summaries() if d["address"] == address)
    found = [o for o in sorted(model.objects.values(), key=lambda o: o.number) if o.device == device and not o.group_addresses
             and (o.receives if receives else o.sends) and text in o.function]
    return found[skip].id


def _plan(model, name: str, room: str, trade: int | None, bindings: dict):
    from knxplain.projects.functions import plan_function
    plan = plan_function(model, template_id="switch", name=name, room_id=room, bindings=bindings, **({} if trade is None else {"trade": trade}))
    if not plan.ok:
        raise ValueError(f"{name}: {plan.errors}")
    return plan


def seed_project(store) -> dict:
    """Changes made in the project file: the house, the rooms, a Gewerk, three saved functions and a room template. Returns the ids the
    API seeding needs."""
    from knxplain.projects.details import change_details
    from knxplain.projects.function_groups import create_group
    from knxplain.projects.model import ProjectModel
    from knxplain.projects.room_templates import create_template
    from knxplain.projects.spaces import add_space, rename_space

    raw = store.data
    tree = ProjectModel(raw).tree
    raw, _ = rename_space(raw, tree[0]["id"], HOUSE_NAME)
    ground = _find(ProjectModel(raw).tree, "Ergeschoss", "Floor")["id"]
    raw, _, office = add_space(raw, ground, "Büro", "Room")  # i18n-ok: room name of the German demo house
    raw, _, terrace = add_space(raw, ground, "Terrasse", "Room")
    raw, _, _ = create_group(raw, name="Garten", main_group=20, entries=[{"name": "Gartenlicht schalten", "dpt": "1.001"}, {"name": "Bewässerung", "dpt": "1.001"}])  # i18n-ok: data of the German demo house
    rooms = {name: _find(ProjectModel(raw).tree, name, "Room")["id"] for name in ("Küche", "Wohnzimmer", "Kinderzimmer Links")}  # i18n-ok: room names of the German demo house
    ids = {"office": office, "terrace": terrace, **{"room_" + name: room for name, room in rooms.items()}}
    for name, room, sender, channel in (("Deckenlicht Küche", rooms["Küche"], ("1.1.9", 0), 0), ("Stehlampe Wohnzimmer", rooms["Wohnzimmer"], None, 1)):  # i18n-ok: names of the German demo house
        model = ProjectModel(raw)
        bindings = {"switch": [_free_object(model, "1.1.1", "Switch", receives=True, skip=channel)] + ([_free_object(model, sender[0], "Switching", receives=False)] if sender else [])}
        raw = model.with_changes(list(_plan(model, name, room, None, bindings).changes)).project_data()
    raw, _, _ = create_template(raw, name="Standardraum", functions=[{"template_id": "switch", "name": "Deckenlicht"}, {"template_id": "dimming", "name": "Dimmbares Licht"}], live=set())
    raw, update, _ = change_details(raw, store.meta, HOUSE_NAME, ADDRESS, None)
    store.save("seed_showcase", ["Showcase"], raw, update)
    return ids


def store_readings(store) -> int:
    """The stored readings of the fixture as the readings of the devices (library calls only, no bus). The decoded values and memory are the
    real ones of the fixture; only the time stamps are moved to now, so that the reading counts as recent and the virtual check of
    "Übertragen → Senden" can run. Returns how many devices got a reading."""
    import hashlib
    from datetime import datetime, timezone
    from knxplain.configuration.reader import save_reading
    from knxplain.products.application import Application

    products = {hashlib.sha256(path.read_bytes()).hexdigest(): path for path in store.product_data_folder.glob("*.knxprod")}
    devices = {device["individual_address"]: device for device in store.data["devices"].values()}
    now = datetime.now(timezone.utc)
    applications: dict = {}
    stored = 0
    for reading in sorted((store.folder / "device-readings").glob("*.json")):
        snapshot = json.loads(reading.read_text(encoding="utf-8"))["snapshot"]
        path, device = products.get(snapshot["source_sha256"]), devices.get(snapshot["address"])
        if path is None or device is None:
            continue
        shift = now - datetime.fromisoformat(snapshot["finished"])
        for key in ("started", "finished"):
            snapshot[key] = (datetime.fromisoformat(snapshot[key]) + shift).isoformat()
        app = applications.setdefault((path, snapshot["application"]), None) or Application.load(path, snapshot["application"])
        applications[(path, snapshot["application"])] = app
        save_reading(store.device_profiles_folder, snapshot, app, device=device)
        stored += 1
    return stored


def seed_drafts(client, ids: dict) -> list[tuple[str, str]]:
    """Through the real routes: two planned functions (one in the Gewerk Garten), a planned link, a configuration draft of the motion
    detector and two test cases. Returns the (sender address, group address) pairs for the telegram feeder."""
    objects = client.get("/api/objects").json()
    by_device = {}
    for device in client.get("/api/devices").json():
        by_device[device["address"]] = device["id"]

    def free(address: str, text: str, receives: bool, skip: int = 0) -> str:
        found = [o["id"] for o in objects if o["id"].startswith(by_device[address] + "/") and not o["links"] and o["function"].find(text) >= 0 and (o["receives"] if receives else o["sends"])]
        return found[skip]

    def plan_and_add(name: str, room: str, trade: int | None, bindings: dict) -> None:
        body = {"template_id": "switch", "name": name, "room_id": room, "bindings": bindings, **({} if trade is None else {"trade": trade})}
        preview = client.post("/api/functions/preview", json=body, headers=ORIGIN).json()
        assert preview["ok"], preview
        added = client.post("/api/draft/functions", json={**body, "preview_token": preview["preview_token"]}, headers=ORIGIN)
        assert added.status_code == 201, added.text

    plan_and_add("Deckenlicht Kinderzimmer Links", ids["room_Kinderzimmer Links"], None, {"switch": [free("1.1.1", "Switch", True, 0)]})
    plan_and_add("Terrassenlicht", ids["terrace"], 20, {"switch": [free("1.1.1", "Switch", True, 1)]})
    seed_configuration_draft(client, by_device["1.1.10"])
    seed_cases(client, objects, by_device)
    kitchen = next(f for f in client.get("/api/functions").json() if f["name"] == "Deckenlicht Küche")  # i18n-ok: function name of the German demo house
    return [("1.1.6", "1/1/2"), ("1.1.7", "1/1/0"), ("1.1.7", "1/1/1"), ("1.1.10", "1/1/5"), ("1.1.9", kitchen["roles"]["switch"]["address"])]


def seed_configuration_draft(client, device: str) -> None:
    """One edited parameter of the motion detector in the configuration draft (never sent)."""
    hits = client.get(f"/api/devices/{device}/parameters/search", params={"relevant": "true"}).json()["hits"]
    hit = next(h for h in hits if h.get("edit") and h["edit"]["kind"] in ("options", "enum") and len(h["edit"].get("options", [])) > 1)
    current = client.get(f"/api/devices/{device}/configuration").json()
    other = next(o for o in hit["edit"]["options"] if str(o["value"]) != str(hit["edit"]["raw"]))
    body = {"fingerprint": current["fingerprint"], "parameters": {**{k: str(v) for k, v in current["proposals"].items()}, hit["id"]: str(other["value"])}}
    stored = client.put(f"/api/devices/{device}/configuration", json=body, headers=ORIGIN)
    assert stored.status_code == 200, stored.text


def seed_cases(client, objects: list, by_device: dict) -> None:
    """A test case that passes (the kitchen button) and one that deviates (an expectation nobody fulfils)."""
    sender = next(o["id"] for o in objects if o["id"].startswith(by_device["1.1.6"] + "/") and o["group_addresses"] == ["1/1/2"])
    run = client.post("/api/logic-sim/run", json={"sender_object_id": sender, "value": "Ein"}, headers=ORIGIN).json()  # i18n-ok: value the German logic simulator accepts
    reactions = [{"object_id": r["object_id"], "value": r["value"]} for r in run["reactions"]]
    stranger = next(o["id"] for o in objects if o["receives"] and not o["links"])
    for case_id, name, expect in (("a" * 32, "Küche: Taste 1 schaltet das Licht", reactions), ("b" * 32, "Küche: Taste 1 schaltet die Terrasse", [{"object_id": stranger, "value": "Ein"}])):  # i18n-ok: case names and value of the German demo house
        put = client.put(f"/api/logic-sim/cases/{case_id}", json={"name": name, "stimulus": {"sender_object_id": sender, "value": "Ein"}, "expect": expect}, headers=ORIGIN)  # i18n-ok: value the German logic simulator accepts
        assert put.status_code == 200, put.text


def build_showcase(directory: Path, feed: serve_demo.Feed | None):
    """The launcher with the showcase project open. Seeding runs in-process on a copy of the app; the served app starts from the files."""
    from fastapi.testclient import TestClient
    from knxplain.projects.storage import ProjectStore
    from knxplain.web.app import create_app
    from knxplain.web.launcher import Launcher

    projects = Path(directory) / "projects"
    path = write_project_files(projects / SLUG)
    store = ProjectStore.open(path)
    ids = seed_project(store)
    store_readings(ProjectStore.open(path))
    draft = path.parent / "draft.json"
    with TestClient(create_app(store=ProjectStore.open(path), gateway_ip=None, draft_path=draft, bus=False)) as client:
        pairs = seed_drafts(client, ids)
    if feed is not None:
        feed.scenarios = list(pairs)

    def build(project: Path):
        app = create_app(store=ProjectStore.open(project), gateway_ip=None, draft_path=draft, bus=False)
        if feed is not None:
            feed.apps.append(app)
        return app

    return Launcher(projects, open_at_start=path, build=build)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8472)
    parser.add_argument("--no-telegrams", action="store_true", help="do not feed synthetic group telegrams into the bus monitor")
    args = parser.parse_args(argv)
    if not serve_demo.port_is_free(args.port):
        print(f"Port {args.port} is in use. Nothing was started, existing processes are untouched.", file=sys.stderr)
        return 2
    serve_demo.clear_knxplain_environment()
    feed = None if args.no_telegrams else serve_demo.Feed()
    with tempfile.TemporaryDirectory(prefix="knxplain-showcase-") as folder:
        app = build_showcase(Path(folder), feed)
        print(f"Showcase server: http://{serve_demo.HOST}:{args.port}/  (temporary folder: {folder})", flush=True)
        asyncio.run(serve_demo.serve(app, args.port, feed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
