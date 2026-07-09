"""CRM import — the ledger's seed. HubSpot-style CSV export in, outcome rows out.

The CRM is not just a target list: closed-won / closed-lost history bootstraps
targeting on day one — no cold start. The loop then earns messaging and timing
over the first cohorts.

GDPR / nFADP: contact PII is pseudonymized AT IMPORT. Names and emails are
hashed (sha256 prefix) before anything reaches the ledger or the eval; the
lookup table stays in out/ (gitignored, one machine). Only the drafting agent
would resolve real identities at the final step — and it never sends.

Expected columns (extra columns become company attributes automatically):
    company, domain, country, industry, business_model, employees,
    funding_stage, crm_source, first_touch, contact_name, contact_email,
    contact_title, deal_stage, deal_amount_eur, sales_cycle_days,
    close_date, tenure_months
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any

from . import ledger
from .config import settings

PII_MAP_FILE = settings.out_dir / "_pii_map.json"

# CSV deal_stage -> ledger outcome
_STAGE_TO_OUTCOME = {
    "closed_won": "closed_won",
    "closedwon": "closed_won",
    "won": "closed_won",
    "closed_lost": "closed_lost",
    "closedlost": "closed_lost",
    "lost": "closed_lost",
}

# Columns that are NOT company attributes (identity, deal mechanics, PII)
_NON_ATTRIBUTE = {
    "company", "domain", "contact_name", "contact_email", "contact_title",
    "deal_stage", "deal_amount_eur", "close_date",
}


def _hash_contact(name: str, email: str) -> str | None:
    ident = f"{(name or '').strip().lower()}|{(email or '').strip().lower()}"
    if ident == "|":
        return None
    return hashlib.sha256(ident.encode()).hexdigest()[:12]


def import_csv(source: str | Path) -> dict[str, Any]:
    """Import a CRM export (path or raw CSV text) into the ledger, pseudonymized.

    Returns {imported, wins, losses, open, pii_hashed}.
    """
    if isinstance(source, Path) or "\n" not in str(source):
        text = Path(source).read_text(encoding="utf-8")
    else:
        text = str(source)

    reader = csv.DictReader(io.StringIO(text))
    rows_out: list[dict[str, Any]] = []
    pii_map: dict[str, dict[str, str]] = {}
    wins = losses = opened = 0

    for raw in reader:
        raw = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        company = raw.get("company")
        if not company:
            continue

        contact_hash = _hash_contact(raw.get("contact_name", ""), raw.get("contact_email", ""))
        if contact_hash:
            pii_map[contact_hash] = {
                "name": raw.get("contact_name", ""),
                "email": raw.get("contact_email", ""),
            }

        stage = raw.get("deal_stage", "").lower().replace(" ", "_")
        outcome = _STAGE_TO_OUTCOME.get(stage)
        if outcome == "closed_won":
            wins += 1
        elif outcome == "closed_lost":
            losses += 1
        else:
            opened += 1

        attributes = {k: v for k, v in raw.items() if k not in _NON_ATTRIBUTE and v}
        amount = raw.get("deal_amount_eur", "")
        rows_out.append(
            {
                "kind": "crm_import",
                "motion": "crm",
                "company": company,
                "domain": raw.get("domain") or None,
                "attributes": attributes,
                "contact_hash": contact_hash,
                "contact_title": raw.get("contact_title") or None,
                "signal_type": raw.get("first_touch") or None,
                "outcome": outcome,
                "amount_eur": float(amount) if amount.replace(".", "", 1).isdigit() else None,
                "detail": f"CRM import — deal_stage={raw.get('deal_stage') or 'open'}"
                + (f", closed {raw.get('close_date')}" if raw.get("close_date") else ""),
            }
        )

    imported = ledger.record_many(rows_out)

    # PII lookup stays local (out/ is gitignored) — never shipped, never in the eval.
    PII_MAP_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    try:
        existing = json.loads(PII_MAP_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        pass
    existing.update(pii_map)
    PII_MAP_FILE.write_text(json.dumps(existing, indent=2, ensure_ascii=False))

    return {
        "imported": imported,
        "wins": wins,
        "losses": losses,
        "open": opened,
        "pii_hashed": len(pii_map),
    }
