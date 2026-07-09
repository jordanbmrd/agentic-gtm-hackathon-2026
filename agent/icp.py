"""The ICP lab — 70/30 holdout eval over the outcome ledger. This is the demo.

Real reply data takes days; the hackathon has hours. So the loop is proven
against history instead of live outcomes:

  1. Split the ledger's closed-won / closed-lost rows 70/30 (stratified,
     deterministic seed — same split every run).
  2. Claude re-derives the ICP from the 70%: candidate segments, each with its
     supporting n, at least one novel 'hypothetical' segment, anti-patterns.
  3. Claude then sees the held-out 30% BLIND — outcomes stripped, along with
     every field that leaks them (deal size, cycle length, tenure) — and
     predicts which accounts would convert.
  4. Code, not the model, scores the predictions against the hidden truth.

Report counts, not statistics: "it flagged 5 of the 6 hidden wins" is honest
on small N; a p-value on n=12 is not, and a technical judge will know.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from typing import Any, Optional

from . import ledger
from .brain import Brain
from .config import settings
from .models import Company

REPORT_FILE = settings.out_dir / "_icp_report.json"

# Fields that exist only once a deal has closed — visible in training rows,
# stripped from blind rows so the holdout can't cheat.
_OUTCOME_LEAKS = {"sales_cycle_days", "tenure_months", "close_date"}

MIN_OUTCOME_ROWS = 10


def _sanitize(row: dict[str, Any], blind: bool) -> dict[str, Any]:
    attributes = dict(row.get("attributes") or {})
    if blind:
        for leak in _OUTCOME_LEAKS:
            attributes.pop(leak, None)
    out = {
        "company": row.get("company"),
        "attributes": attributes,
        "contact_title": row.get("contact_title"),
        "first_touch": row.get("signal_type"),
    }
    if not blind:
        out["outcome"] = row.get("outcome")
        out["amount_eur"] = row.get("amount_eur")
    return out


def _stratified_split(
    rows: list[dict[str, Any]], split: float, seed: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """70/30 with wins and losses split separately, so the holdout always hides both."""
    rnd = random.Random(seed)
    train: list[dict[str, Any]] = []
    holdout: list[dict[str, Any]] = []
    for outcome in ("closed_won", "closed_lost"):
        bucket = [r for r in rows if r.get("outcome") == outcome]
        rnd.shuffle(bucket)
        cut = round(len(bucket) * split)
        train += bucket[:cut]
        holdout += bucket[cut:]
    rnd.shuffle(train)
    rnd.shuffle(holdout)
    return train, holdout


async def run_holdout(company: Company, split: float = 0.7, seed: int = 42) -> dict[str, Any]:
    rows = ledger.outcome_rows()
    if len(rows) < MIN_OUTCOME_ROWS:
        raise ValueError(
            f"The ledger has {len(rows)} outcome rows; the holdout needs at least "
            f"{MIN_OUTCOME_ROWS}. Import the CRM first — it is the ledger's seed."
        )

    train, holdout = _stratified_split(rows, split, seed)
    brain = Brain()

    report = await brain.derive_icp(company, [_sanitize(r, blind=False) for r in train])
    preds = await brain.predict_holdout(company, report, [_sanitize(r, blind=True) for r in holdout])

    # Score in code — the model never sees the hidden outcomes.
    by_name = {p.company_name.strip().lower(): p for p in preds.predictions}
    results = []
    wins_hidden = wins_flagged = losses_hidden = losses_excluded = 0
    for r in holdout:
        p = by_name.get((r.get("company") or "").strip().lower())
        actual_won = r.get("outcome") == "closed_won"
        predicted = bool(p and p.would_convert)
        if actual_won:
            wins_hidden += 1
            wins_flagged += int(predicted)
        else:
            losses_hidden += 1
            losses_excluded += int(not predicted)
        results.append(
            {
                "company": r.get("company"),
                "actual": r.get("outcome"),
                "predicted_convert": predicted,
                "matched_segment": p.matched_segment if p else None,
                "why": p.why if p else "no prediction returned",
                "hit": predicted == actual_won,
            }
        )

    payload = {
        "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "train_n": len(train),
        "holdout_n": len(holdout),
        "train_wins": sum(1 for r in train if r.get("outcome") == "closed_won"),
        "train_losses": sum(1 for r in train if r.get("outcome") == "closed_lost"),
        "report": report.model_dump(),
        "holdout": results,
        "counts": {
            "wins_hidden": wins_hidden,
            "wins_flagged": wins_flagged,
            "losses_hidden": losses_hidden,
            "losses_excluded": losses_excluded,
        },
        "summary_line": (
            f"Trained on {len(train)} outcomes it re-derived the ICP, then — blind — "
            f"flagged {wins_flagged} of the {wins_hidden} hidden wins and excluded "
            f"{losses_excluded} of the {losses_hidden} hidden losses. Counts, not p-values."
        ),
    }
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    return payload


def load_report() -> Optional[dict[str, Any]]:
    try:
        return json.loads(REPORT_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def icp_summary() -> Optional[str]:
    """Compact text of the derived ICP for other agents (inbound scoring) to consume."""
    data = load_report()
    if not data:
        return None
    rep = data.get("report", {})
    segments = "\n".join(
        f"- [{s.get('kind')}] {s.get('name')} (n={s.get('supporting_n')}): {s.get('criteria')}"
        for s in rep.get("segments", [])
    )
    anti = "\n".join(f"- {a}" for a in rep.get("anti_patterns", []))
    return (
        f"{rep.get('derived_icp', '')}\n\nSegments:\n{segments}\n\nAnti-patterns (disqualify):\n{anti}"
    )
