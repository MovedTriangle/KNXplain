"""Server address: environment variable before knxplain.toml before the default 127.0.0.1:5697."""
import pytest

from knxplain.settings import DEFAULT_HOST, DEFAULT_PORT, SettingsError, allowed_hosts, server_settings


def test_without_file_and_environment_the_default_is_5697(tmp_path):
    assert (DEFAULT_HOST, DEFAULT_PORT) == ("127.0.0.1", 5697)
    assert server_settings(tmp_path / "knxplain.toml", {}) == {"host": "127.0.0.1", "port": 5697}


def test_the_file_overrides_the_default_and_the_environment_overrides_the_file(tmp_path):
    path = tmp_path / "knxplain.toml"
    path.write_text('[server]\nport = 8480\nhost = "0.0.0.0"\n', encoding="utf-8")
    assert server_settings(path, {}) == {"host": "0.0.0.0", "port": 8480}
    assert server_settings(path, {"KNXPLAIN_PORT": "9000"}) == {"host": "0.0.0.0", "port": 9000}
    assert server_settings(path, {"KNXPLAIN_HOST": "localhost"})["host"] == "localhost"


def test_a_file_with_only_the_port_keeps_the_default_host(tmp_path):
    path = tmp_path / "knxplain.toml"
    path.write_text("[server]\nport = 8480\n", encoding="utf-8")
    assert server_settings(path, {}) == {"host": "127.0.0.1", "port": 8480}


@pytest.mark.parametrize(("content", "message"), [
    ("[server]\nport = 0\n", "port must be a whole number from 1 to 65535"),
    ("[server]\nport = \"abc\"\n", "port must be a whole number from 1 to 65535"),
    ("[server]\nhost = 5\n", "host must be a text"),
    ("[server\nport = 1\n", "is not a valid TOML file"),
])
def test_a_broken_file_is_a_clear_error_with_the_file_name(tmp_path, content, message):
    path = tmp_path / "knxplain.toml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(SettingsError, match=message) as refused:
        server_settings(path, {})
    assert "knxplain.toml" in str(refused.value)


def test_a_broken_environment_port_is_a_clear_error(tmp_path):
    with pytest.raises(SettingsError, match="KNXPLAIN_PORT must be a whole number from 1 to 65535"):
        server_settings(tmp_path / "knxplain.toml", {"KNXPLAIN_PORT": "eighty"})


def test_the_example_file_matches_the_defaults():
    from pathlib import Path
    example = Path(__file__).resolve().parents[2] / "knxplain.example.toml"
    assert server_settings(example, {}) == {"host": DEFAULT_HOST, "port": DEFAULT_PORT}


def test_allowed_hosts_are_the_loopback_names_and_the_own_host():
    assert allowed_hosts("127.0.0.1", {}) == ["127.0.0.1", "localhost", "[::1]"]
    assert allowed_hosts("knx.local", {}) == ["127.0.0.1", "localhost", "[::1]", "knx.local"]
    assert allowed_hosts("fe80::2", {})[-1] == "[fe80::2]"


@pytest.mark.parametrize(("wildcard", "own"), [("0.0.0.0", "0.0.0.0"), ("::", "[::]")])
def test_a_wildcard_host_adds_only_itself_and_the_names_from_the_environment(wildcard, own):
    assert allowed_hosts(wildcard, {}) == ["127.0.0.1", "localhost", "[::1]", own]
    environ = {"KNXPLAIN_ALLOWED_HOSTS": " knx.local, 192.168.1.20 ,"}
    assert allowed_hosts(wildcard, environ) == ["127.0.0.1", "localhost", "[::1]", own, "knx.local", "192.168.1.20"]


@pytest.mark.parametrize(("host", "status"), [("127.0.0.1:5697", 200), ("[::1]:5697", 200),
                                              ("evil.example:5697", 400)])
def test_the_server_app_refuses_a_foreign_host_name(tmp_path, host, status):
    from fastapi.testclient import TestClient

    from knxplain.__main__ import server_app
    from knxplain.web.launcher import Launcher

    client = TestClient(server_app(Launcher(tmp_path), "127.0.0.1", {}))
    assert client.get("/api/projects", headers={"host": host}).status_code == status
