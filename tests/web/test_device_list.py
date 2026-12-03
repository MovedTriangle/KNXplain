"""The device list (plan navigation and device list, Task 2): every device carries the age of its stored reading."""
from datetime import datetime, timedelta, timezone

from knxplain.configuration.service import ConfigurationDraft
from web.test_product_files_routes import fresh  # noqa: F401  (fixture: a project with devices, no readings)


def test_a_device_without_a_reading_is_missing(fresh):  # noqa: F811
    client, _ = fresh
    rows = client.get("/api/devices").json()
    assert rows and {row["reading"] for row in rows} == {"missing"}


def test_the_reading_age_follows_the_stored_reading(fresh, monkeypatch):  # noqa: F811
    client, _ = fresh
    ids = [row["id"] for row in client.get("/api/devices").json()][:3]
    now = datetime.now(timezone.utc)
    stored = {ids[0]: now - timedelta(hours=1), ids[1]: now - timedelta(days=3), ids[2]: "kaputt"}

    def reading(self, device_id):
        finished = stored.get(device_id)
        if finished is None:
            return None
        return {"snapshot": {"finished": finished if isinstance(finished, str) else finished.isoformat()}}

    monkeypatch.setattr(ConfigurationDraft, "reading", reading)
    states = {row["id"]: row["reading"] for row in client.get("/api/devices").json()}
    assert [states[device] for device in ids] == ["fresh", "stale", "invalid"]
