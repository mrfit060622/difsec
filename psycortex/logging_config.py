"""Single place that configures Python's logging module for the whole app. Without this, the
`logging.getLogger(__name__)` calls throughout application/ (pipeline stage transitions, caught
stage failures, AIProvider errors) produce no visible output — INFO records are dropped by
default, and even WARNING/ERROR only reach stderr through Python's unconfigured "last resort"
handler, with no timestamp or module name. Call `configure_logging()` once, at process start
(FastAPI app factory, or the top of any standalone script).
"""

from __future__ import annotations

import logging
import os


def configure_logging() -> None:
    level_name = os.environ.get("PSYCORTEX_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # SQLAlchemy's own engine logger is very chatty at INFO (logs every SQL statement) — keep it
    # at WARNING unless someone explicitly asks for query-level detail via PSYCORTEX_LOG_LEVEL.
    if level_name != "DEBUG":
        logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
