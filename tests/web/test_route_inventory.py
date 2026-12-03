"""The route table of the app stays the same: paths, methods and their order.
FastAPI takes the first registered route when paths overlap, so the order is part of the behavior."""
import json
from pathlib import Path

from cross_cutting.test_configuration import project_raw

from knxplain.projects.storage import ProjectStore
from knxplain.web.app import create_app

INVENTORY = Path(__file__).resolve().parents[1] / "fixtures/web-route-inventory.json"


def route_inventory(tmp_path: Path) -> list[list]:
    app = create_app(store=ProjectStore.create(tmp_path / "p.json", project_raw(), "Test"))
    return [[type(route).__name__, sorted(getattr(route, "methods", None) or []), route.path] for route in app.routes]


def test_the_routes_keep_path_method_and_order(tmp_path: Path) -> None:
    assert route_inventory(tmp_path) == json.loads(INVENTORY.read_text(encoding="utf-8"))

