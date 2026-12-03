"""Run with: python -m knxplain. Configuration via environment variables, project settings in the project file.

KNXPLAIN_PROJECTS: folder with one subfolder per project (default `projects`).
KNXPLAIN_PROJECT: a project file to open right at start, otherwise the landing page asks.
KNXPLAIN_FRAME_LOG: optional file for all xknx logging with timestamps (KNXnet/IP frames); hardware runs use it.
Host and port: KNXPLAIN_HOST and KNXPLAIN_PORT before knxplain.toml (or the file in KNXPLAIN_CONFIG) before
127.0.0.1:5697.
"""
import logging
import os
import sys
from pathlib import Path

import uvicorn

from knxplain.i18n import set_language
from knxplain.settings import SettingsError, server_settings, ui_settings
from knxplain.transport.frame_log import enable_frame_log
from knxplain.web.launcher import Launcher


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if frame_log := os.environ.get("KNXPLAIN_FRAME_LOG"):
        for console in logging.getLogger().handlers:
            console.setLevel(logging.INFO)
        enable_frame_log(frame_log)
    explicit = os.environ.get("KNXPLAIN_PROJECT")
    launcher = Launcher(Path(os.environ.get("KNXPLAIN_PROJECTS", "projects")), Path(explicit) if explicit else None)
    try:
        server = server_settings()
        set_language(ui_settings()["language"])
    except SettingsError as error:
        sys.exit(str(error))
    uvicorn.run(launcher, host=server["host"], port=server["port"])


if __name__ == "__main__":
    main()
