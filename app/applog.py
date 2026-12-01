"""Program log in the data folder (data/app/log/spoolcenter.log), for the diagnostic package.

The container log (docker logs) stays as it is; this file is a copy of the web interface's messages
that survives restarts. At most about 3 MB: spoolcenter.log plus two older files.
"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 1_000_000
BACKUPS = 2
_MARK = "_spoolcenter_file"


def setup(data_dir: str) -> str | None:
    """Adds the file to the root logger and uvicorn's logger. Returns its path (None: not possible)."""
    folder = os.path.join(data_dir, "log")
    path = os.path.join(folder, "spoolcenter.log")
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    except OSError as exc:
        logging.getLogger("spoolcenter").warning("No log file in %s: %s", folder, exc)
        return None
    handler.setFormatter(logging.Formatter(FORMAT))
    handler.setLevel(logging.INFO)
    setattr(handler, _MARK, True)
    for name in ("", "uvicorn"):   # uvicorn's messages do not reach the root logger
        logger = logging.getLogger(name)
        for old in [h for h in logger.handlers if getattr(h, _MARK, False)]:
            logger.removeHandler(old)
            old.close()
        logger.addHandler(handler)
    return path
