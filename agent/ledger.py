"""The outcome ledger — one table. Every agent writes to it. The eval reads it.

Each outreach is an *experiment*: real-world outcomes (replies, meetings,
closes, churn) land here as rows, next to the CRM history that seeds the loop
on day one. Contact PII never enters the ledger — contacts are hashed on
import (see crm.py); only role-level titles and company attributes are kept,
which is exactly what the eval learns from.

Row shape (dict, persisted as JSON):
    id            evt-000042
    ts            ISO timestamp
    kind          crm_import | campaign | outreach | outcome | inbound
    motion        outbound | partnerships | retention | inbound | crm
    company       account name (companies are not PII; contacts are)
    domain        account domain
    attributes    {industry, employees, country, funding_stage, …}
    contact_hash  pseudonymized contact (sha256 prefix) — never a name/email
    contact_title role-level title, kept for "which titles convert"
    signal_type   the trigger behind the row (hiring_intent, job_change, …)
    outcome       reply | meeting | closed_won | closed_lost | churned | None
    amount_eur    deal size when known
    detail        free text
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from .config import settings

LEDGER_FILE = settings.out_dir / "_ledger.json"
_lock = threading.Lock()

OUTCOME_STATES = ("reply", "meeting", "closed_won", "closed_lost", "churned")


def _load() -> list[dict[str, Any]]:
    try:
        return json.loads(LEDGER_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return []


def _save(rows: list[dict[str, Any]]) -> None:
    LEDGER_FILE.parent.mkdir(parents=True, exist_ok=True)
    LEDGER_FILE.write_text(json.dumps(rows, indent=2, ensure_ascii=False, default=str))


def read() -> list[dict[str, Any]]:
    with _lock:
        return _load()


def record(
    kind: str,
    motion: str,
    company: str,
    domain: Optional[str] = None,
    attributes: Optional[dict[str, Any]] = None,
    contact_hash: Optional[str] = None,
    contact_title: Optional[str] = None,
    signal_type: Optional[str] = None,
    outcome: Optional[str] = None,
    amount_eur: Optional[float] = None,
    detail: Optional[str] = None,
) -> dict[str, Any]:
    """Append one experiment row. Returns the stored row."""
    with _lock:
        rows = _load()
        row = {
            "id": f"evt-{len(rows):06d}",
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind,
            "motion": motion,
            "company": company,
            "domain": domain,
            "attributes": attributes or {},
            "contact_hash": contact_hash,
            "contact_title": contact_title,
            "signal_type": signal_type,
            "outcome": outcome,
            "amount_eur": amount_eur,
            "detail": detail,
        }
        rows.append(row)
        _save(rows)
        return row


def record_many(rows_in: list[dict[str, Any]]) -> int:
    """Bulk append (CRM import). Each dict uses the same fields as record()."""
    with _lock:
        rows = _load()
        for r in rows_in:
            rows.append(
                {
                    "id": f"evt-{len(rows):06d}",
                    "ts": r.get("ts") or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "kind": r.get("kind", "crm_import"),
                    "motion": r.get("motion", "crm"),
                    "company": r.get("company", ""),
                    "domain": r.get("domain"),
                    "attributes": r.get("attributes") or {},
                    "contact_hash": r.get("contact_hash"),
                    "contact_title": r.get("contact_title"),
                    "signal_type": r.get("signal_type"),
                    "outcome": r.get("outcome"),
                    "amount_eur": r.get("amount_eur"),
                    "detail": r.get("detail"),
                }
            )
        _save(rows)
        return len(rows_in)


def outcome_rows() -> list[dict[str, Any]]:
    """Rows carrying a real win/loss — what the holdout eval trains and tests on."""
    return [r for r in read() if r.get("outcome") in ("closed_won", "closed_lost")]


def summary() -> dict[str, Any]:
    rows = read()
    by_outcome: dict[str, int] = {}
    by_motion: dict[str, int] = {}
    for r in rows:
        if r.get("outcome"):
            by_outcome[r["outcome"]] = by_outcome.get(r["outcome"], 0) + 1
        by_motion[r.get("motion", "?")] = by_motion.get(r.get("motion", "?"), 0) + 1
    return {
        "total": len(rows),
        "companies": len({r.get("company") for r in rows if r.get("company")}),
        "wins": by_outcome.get("closed_won", 0),
        "losses": by_outcome.get("closed_lost", 0),
        "replies": by_outcome.get("reply", 0),
        "meetings": by_outcome.get("meeting", 0),
        "by_motion": by_motion,
        "seeded": any(r.get("kind") == "crm_import" for r in rows),
    }
