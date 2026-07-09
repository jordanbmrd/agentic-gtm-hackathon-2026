"""Credit kill switch — hard caps on every credit-burning external call.

2,500 FullEnrich credits for the whole team, six people, background schedules:
someone WILL leave a 30-minute loop running through lunch. Each service gets a
hard cap (env-tunable); once hit, calls raise CreditCapReached, which the
orchestrator's fail-soft catches — the campaign degrades, the wallet survives.

Usage counts persist in out/_credits.json so restarts don't reset the meter.
"""

from __future__ import annotations

import json
import threading

from .config import settings

USAGE_FILE = settings.out_dir / "_credits.json"
_lock = threading.Lock()


class CreditCapReached(RuntimeError):
    pass


def _load() -> dict[str, int]:
    try:
        return json.loads(USAGE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def spend(service: str, cap: int, n: int = 1) -> int:
    """Count n credits against `service`; raise once the cap would be exceeded."""
    with _lock:
        usage = _load()
        used = usage.get(service, 0)
        if used + n > cap:
            raise CreditCapReached(
                f"{service} credit guard: {used}/{cap} used — cap reached. "
                f"Raise the cap in .env if this is intentional."
            )
        usage[service] = used + n
        USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        USAGE_FILE.write_text(json.dumps(usage, indent=2))
        return usage[service]


def usage() -> dict[str, int]:
    with _lock:
        return _load()
