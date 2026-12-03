import logging
import os

from telemetry import TraceFormatter


def setup_logging() -> logging.Logger:
    log_level = (
        logging.DEBUG if os.environ.get("DEBUG", "").lower() in ("1", "true") else logging.INFO
    )
    handler = logging.StreamHandler()
    handler.setFormatter(
        TraceFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"),
    )
    logging.basicConfig(level=log_level, handlers=[handler])
    return logging.getLogger(__name__)


METRICS_PORT = int(os.environ.get("METRICS_PORT", "9099"))
SCRAPE_INTERVAL = int(os.environ.get("SCRAPE_INTERVAL", "35"))
if "STALE_AFTER_FAILURES" in os.environ:
    raise ValueError(
        "STALE_AFTER_FAILURES is no longer supported; remove it and configure "
        "METRICS_MAX_AGE_SECONDS instead"
    )
METRICS_MAX_AGE_SECONDS = float(
    os.environ.get("METRICS_MAX_AGE_SECONDS", str(max(150, 3 * SCRAPE_INTERVAL + 45)))
)
if not 0 < METRICS_MAX_AGE_SECONDS < float("inf"):
    raise ValueError("METRICS_MAX_AGE_SECONDS must be finite and positive")


def get_dtu_host() -> str | None:
    return os.environ.get("DTU_HOST")
