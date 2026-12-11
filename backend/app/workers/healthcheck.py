"""Container health check for workers: exit 0 if the heartbeat is fresh.

`python -m app.workers.healthcheck [max_age_seconds]`
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from app.settings import get_settings


def is_healthy(path: str, max_age_s: float) -> bool:
    try:
        return time.time() - float(Path(path).read_text()) < max_age_s
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    max_age = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    sys.exit(0 if is_healthy(get_settings().WORKER_HEARTBEAT_FILE, max_age) else 1)
