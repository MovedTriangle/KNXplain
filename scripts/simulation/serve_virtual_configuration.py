"""Serve an isolated virtual workspace on loopback. No gateway options."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.i18n import set_language  # noqa: E402
from knxplain.settings import SettingsError, ui_settings  # noqa: E402
from knxplain.web.virtual import create_virtual_app  # noqa: E402


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8472)
    args = parser.parse_args()
    try:
        set_language(ui_settings()['language'])  # the page speaks the language of knxplain.toml, as the main server
    except SettingsError as error:
        sys.exit(str(error))
    uvicorn.run(create_virtual_app(args.workspace), host='127.0.0.1', port=args.port)


if __name__ == '__main__': main()
