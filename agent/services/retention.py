"""Retention brick — churn-risk radar over the Sillage feed.

Reads the Sillage detection feed and classifies each signal by churn risk on the
customer base. When there are no live churn-relevant signals, returns a small set
of clearly-labeled SAMPLE at-risk accounts so the console isn't empty for a demo.

Returned shape (consumed by the web console /api/retention):
    {
      "ready": bool,
      "is_sample": bool,
      "note": str,
      "accounts": [ AtRiskAccount, ... ]   # highest risk first
    }
"""
from __future__ import annotations

from typing import Any

import httpx

from ..brain import Brain
from ..config import settings
from ..models import Company

# Concept -> (risk_level, human label). Matched case-insensitively against the
# Sillage signal_type (which comes back camelCase, e.g. "newJob").
_HIGH = "high"
_MED = "medium"
_LOW = "low"

_RISK_BY_CONCEPT = [
    ("competitor", _HIGH),          # customer engaging a competitor
    ("newjob", _HIGH),              # champion left / moved companies
    ("recentlypromoted", _MED),     # champion changed roles internally
    ("jobposting", _MED),           # reorg / backfilling the buyer seat
    ("job_posting", _MED),
]
_SCORE = {_HIGH: 86, _MED: 61, _LOW: 24}


def _classify(signal_type: str) -> str | None:
    t = (signal_type or "").lower().replace("_", "")
    for concept, level in _RISK_BY_CONCEPT:
        if concept.replace("_", "") in t:
            return level
    return None  # not a churn signal (e.g. keywordDetection prospecting noise)


def _live_accounts(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = []
    for i, s in enumerate(signals):
        level = _classify(s.get("signal_type", ""))
        if not level:
            continue
        author = s.get("author") or (s.get("data") or {}).get("author") or {}
        company = s.get("company") or {}
        company_name = company.get("name") or author.get("headline") or f"Company #{s.get('company_id', '?')}"
        accounts.append(
            {
                "id": f"live-{s.get('id', i)}",
                "sample": False,
                "company_name": company_name,
                "company_domain": company.get("domain") or "",
                "risk_level": level,
                "score": _SCORE[level],
                "signal_type": s.get("signal_type"),
                "signal_date": s.get("signal_date") or s.get("detected_at"),
                "signal_excerpt": s.get("excerpt") or "",
                "contact_name": author.get("full_name") or "",
                "contact_headline": author.get("headline") or "",
                "why": f"{s.get('signal_type')} detected on this account — review for churn risk.",
                "save_action": "Reach out proactively; re-establish the relationship before renewal.",
                "source_url": s.get("source_url") or "",
            }
        )
    order = {_HIGH: 0, _MED: 1, _LOW: 2}
    accounts.sort(key=lambda a: order.get(a["risk_level"], 9))
    return accounts


# --- Illustrative SAMPLE accounts (synthetic — the won customers of the sample CRM) ---
_L = "SAMPLE — illustrative churn signal, not a real Sillage detection"
SAMPLE_ACCOUNTS: list[dict[str, Any]] = [
    {
        "id": "sample-flandriapay", "sample": True, "label": _L,
        "company_name": "Flandria Pay", "company_domain": "flandriapay.be",
        "risk_level": _HIGH, "score": _SCORE[_HIGH],
        "signal_type": "newJob", "signal_date": "2026-06-28",
        "signal_excerpt": "After 4 great years I'm moving on — thrilled to lead RevOps at a fintech scale-up.",
        "contact_name": "Marie Claes", "contact_headline": "ex-VP Revenue at Flandria Pay (was our buyer)",
        "why": "Your primary champion has left Flandria Pay — the renewal relationship no longer holds.",
        "save_action": "Treat the account as champion-less: urgently map the new RevOps owner, secure a warm re-intro, and re-establish value before renewal.",
        "source_url": "",
    },
    {
        "id": "sample-scheldt", "sample": True, "label": _L,
        "company_name": "Scheldt Software", "company_domain": "scheldtsoftware.be",
        "risk_level": _HIGH, "score": 82,
        "signal_type": "leadCommentedCompetitorContent", "signal_date": "2026-07-02",
        "signal_excerpt": "Commented on a competitor's launch: 'This is exactly the workflow we've been missing — booking a demo.'",
        "contact_name": "Els Vermeulen", "contact_headline": "Head of Revenue at Scheldt Software",
        "why": "An active decision-maker is publicly evaluating a competitor before renewal.",
        "save_action": "Reach Els promptly and differentiate before the competitor frames the narrative; line up an ROI review ahead of renewal.",
        "source_url": "",
    },
    {
        "id": "sample-staffsonar", "sample": True, "label": _L,
        "company_name": "StaffSonar", "company_domain": "staffsonar.ch",
        "risk_level": _MED, "score": _SCORE[_MED],
        "signal_type": "recentlyPromoted", "signal_date": "2026-06-19",
        "signal_excerpt": "Honored to step into the VP Sales role and rethink our GTM stack top to bottom.",
        "contact_name": "Reto Baumann", "contact_headline": "Promoted to VP Sales at StaffSonar (was our buyer)",
        "why": "Your champion's mandate changed and he's re-evaluating the stack — the relationship must be re-earned.",
        "save_action": "Congratulatory outreach tying your value to his new VP mandate; get ahead of the stack review with an executive business review.",
        "source_url": "",
    },
    {
        "id": "sample-zugflow", "sample": True, "label": _L,
        "company_name": "Zugflow", "company_domain": "zugflow.ch",
        "risk_level": _MED, "score": 55,
        "signal_type": "jobPosting", "signal_date": "2026-06-30",
        "signal_excerpt": "Now hiring: Head of Revenue Operations — own tooling consolidation and vendor rationalization.",
        "contact_name": "Zugflow", "contact_headline": "Talent team",
        "why": "A 'vendor rationalization' RevOps role at a customer signals a tooling review your renewal could lose.",
        "save_action": "Surface usage/ROI evidence now and consolidate your footprint; engage the current sponsor to be positioned as 'keep', not 'cut'.",
        "source_url": "",
    },
    {
        "id": "sample-ticino", "sample": True, "label": _L,
        "company_name": "Ticino Labs", "company_domain": "ticinolabs.ch",
        "risk_level": _LOW, "score": _SCORE[_LOW],
        "signal_type": "linkedinReaction", "signal_date": "2026-07-05",
        "signal_excerpt": "Reacted positively to your customer-story post about onboarding automation.",
        "contact_name": "Elena Ricci", "contact_headline": "Founder & CEO at Ticino Labs",
        "why": "Positive engagement with your content — a healthy account, potential expansion, not churn.",
        "save_action": "Not a churn risk. Nurture for expansion/advocacy — consider a reference or case-study ask.",
        "source_url": "",
    },
]


CACHE_V1 = settings.out_dir / "_signals_cache_v1.json"


async def _fetch_signals(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Read the live Sillage detection feed (v1 endpoint), snapshot-cached.

    Same doctrine as the v2 client: never let the demo depend on a live call —
    a successful fetch refreshes the snapshot, a failed/empty one serves it.
    """
    from .sillage import load_snapshot, save_snapshot

    host = settings.sillage_base_url.split("/api/")[0]  # https://api.getsillage.com
    try:
        r = await http.get(
            f"{host}/api/v1/workspace/signals",
            params={"page": 1, "page_size": 50},
            headers={"Authorization": f"Bearer {settings.sillage_api_key}"},
        )
        r.raise_for_status()
        signals = r.json().get("data", [])
    except Exception:
        return load_snapshot(CACHE_V1)
    if signals:
        save_snapshot(signals, CACHE_V1)
        return signals
    return load_snapshot(CACHE_V1)


async def assess(http: httpx.AsyncClient, company: Company | None = None) -> dict[str, Any]:
    """Assess churn risk from the live Sillage feed.

    Reasoning path: Claude (via Brain) triages the live feed into at-risk accounts.
    Falls back to deterministic classification if Claude is unavailable, and to a
    clearly-labeled sample triage when there are no genuine live churn risks.
    """
    try:
        signals = await _fetch_signals(http)
    except Exception:  # never break the console
        signals = []

    accounts: list[dict[str, Any]] = []
    reasoned_by = None
    if signals and company is not None:
        try:
            triage = await Brain().assess_churn(company, signals)
            accounts = [
                {**a.model_dump(), "id": f"live-{i}", "sample": False}
                for i, a in enumerate(triage.accounts)
            ]
            reasoned_by = "claude"
        except Exception:
            accounts = _live_accounts(signals)  # deterministic fallback
            reasoned_by = "rules" if accounts else None
    elif signals:
        accounts = _live_accounts(signals)
        reasoned_by = "rules" if accounts else None

    if accounts:
        order = {_HIGH: 0, _MED: 1, _LOW: 2}
        accounts.sort(key=lambda a: order.get(a.get("risk_level"), 9))
        how = "Claude" if reasoned_by == "claude" else "rules"
        return {
            "ready": True,
            "is_sample": False,
            "reasoned_by": reasoned_by,
            "note": f"{len(accounts)} at-risk customer(s) — triaged from the live Sillage feed by {how}.",
            "accounts": accounts,
        }

    seen = len(signals)
    return {
        "ready": True,
        "is_sample": True,
        "reasoned_by": "sample",
        "note": (
            f"Claude reviewed {seen} live signal(s) and found no genuine churn risk — "
            "showing an illustrative sample triage." if seen else
            "No live churn signals detected yet — showing an illustrative sample triage."
        ),
        "accounts": SAMPLE_ACCOUNTS,
    }
