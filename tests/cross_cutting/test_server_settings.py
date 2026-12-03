"""Server address: environment variable before knxplain.toml before the default 127.0.0.1:5697."""
import pytest

from knxplain.settings import DEFAULT_HOST, DEFAULT_PORT, SettingsError, server_settings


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
