"""Where the server listens: KNXPLAIN_HOST and KNXPLAIN_PORT before knxplain.toml before the default 127.0.0.1:5697.
The file is read at the start only; a change needs a restart. `python -m knxplain.settings`
prints "host port" for knxplain.sh, or the error and exit code 2.
"""
from __future__ import annotations

import os
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path

from knxplain.i18n import DEFAULT_LANGUAGE, LANGUAGES

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5697
CONFIG_FILE = "knxplain.toml"


class SettingsError(ValueError):
    """The configuration cannot be used. The message names the file or the variable."""


def _port(value: object, subject: str) -> int:
    """`subject` is what the message names: "knxplain.toml: port" or "KNXPLAIN_PORT"."""
    if (
        isinstance(value, bool)
        or not (isinstance(value, int) or isinstance(value, str) and value.strip().isdigit())
        or not 1 <= int(value) <= 65535
    ):
        raise SettingsError(f"{subject} must be a whole number from 1 to 65535.")
    return int(value)


def _section(path: Path, name: str) -> dict:
    """One table of the file, {} without the file or the table."""
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")).get(name, {})
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise SettingsError(f"{path.name} is not a valid TOML file: {error}") from error


def _from_file(path: Path) -> dict:
    server = _section(path, "server")
    found = {}
    if "host" in server:
        if not isinstance(server["host"], str) or not server["host"].strip():
            raise SettingsError(f"{path.name}: host must be a text.")
        found["host"] = server["host"].strip()
    if "port" in server:
        found["port"] = _port(server["port"], f"{path.name}: port")
    return found


def config_path(environ: Mapping[str, str] | None = None) -> Path:
    """KNXPLAIN_CONFIG if set, else knxplain.toml in the working folder (knxplain.sh starts in the repository)."""
    environ = os.environ if environ is None else environ
    return Path(environ.get("KNXPLAIN_CONFIG") or CONFIG_FILE)


def server_settings(path: Path | None = None, environ: Mapping[str, str] | None = None) -> dict:
    """{"host": str, "port": int} for the server, by the order environment, file, default."""
    environ = os.environ if environ is None else environ
    found = {"host": DEFAULT_HOST, "port": DEFAULT_PORT, **_from_file(path or config_path(environ))}
    if environ.get("KNXPLAIN_HOST"):
        found["host"] = environ["KNXPLAIN_HOST"].strip()
    if environ.get("KNXPLAIN_PORT"):
        found["port"] = _port(environ["KNXPLAIN_PORT"], "KNXPLAIN_PORT")
    return found


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def allowed_hosts(host: str, environ: Mapping[str, str] | None = None) -> list[str]:
    """Host names the web app answers to. Any other name in a browser request means DNS rebinding.

    The own host stays allowed, also a wildcard such as 0.0.0.0, because knxplain.sh and the CLI call it.
    Names for access from the network come from KNXPLAIN_ALLOWED_HOSTS (comma-separated).
    """
    environ = os.environ if environ is None else environ
    extra = [name.strip() for name in environ.get("KNXPLAIN_ALLOWED_HOSTS", "").split(",") if name.strip()]
    own = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return list(dict.fromkeys([*LOOPBACK_HOSTS, own, *extra]))


def ui_settings(path: Path | None = None, environ: Mapping[str, str] | None = None) -> dict:
    """{"language": "en" | "de"} from the table [ui] of the file, English without one. Read at the start only."""
    environ = os.environ if environ is None else environ
    file = path or config_path(environ)
    wanted = _section(file, "ui").get("language", DEFAULT_LANGUAGE)
    if wanted not in LANGUAGES:
        raise SettingsError(f"{file.name}: language must be one of these values: {', '.join(LANGUAGES)}.")
    return {"language": wanted}


def server_url(path: Path | None = None, environ: Mapping[str, str] | None = None) -> str:
    settings = server_settings(path, environ)
    return f"http://{settings['host']}:{settings['port']}"


def main() -> int:
    try:
        settings = server_settings()
    except SettingsError as error:
        print(error, file=sys.stderr)
        return 2
    print(settings["host"], settings["port"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
