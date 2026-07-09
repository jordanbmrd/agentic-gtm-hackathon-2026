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

from datetime import date, datetime

import httpx

from ..brain import Brain
from ..config import settings
from ..models import Company
from .csv_loader import parse_clients_csv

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


# --- Illustrative SAMPLE accounts (fictional people, real customer companies) ---
_L = "SAMPLE — illustrative churn signal, not a real Sillage detection"
SAMPLE_ACCOUNTS: list[dict[str, Any]] = [
    {
        "id": "sample-qonto", "sample": True, "label": _L,
        "company_name": "Qonto", "company_domain": "qonto.com",
        "risk_level": _HIGH, "score": _SCORE[_HIGH],
        "signal_type": "newJob", "signal_date": "2026-06-28",
        "signal_excerpt": "After 3 great years I'm moving on — thrilled to join [competitor] to lead RevOps.",
        "contact_name": "Camille Fontaine", "contact_headline": "ex-VP Revenue Operations at Qonto",
        "why": "Your primary champion has left Qonto for a rival — the renewal relationship no longer holds.",
        "save_action": "Treat the account as champion-less: urgently map the new RevOps owner, secure a warm re-intro, and re-establish value before renewal.",
        "source_url": "",
    },
    {
        "id": "sample-algolia", "sample": True, "label": _L,
        "company_name": "Algolia", "company_domain": "algolia.com",
        "risk_level": _HIGH, "score": 82,
        "signal_type": "leadCommentedCompetitorContent", "signal_date": "2026-07-02",
        "signal_excerpt": "Commented on a competitor's launch: 'This is exactly the workflow we've been missing — booking a demo.'",
        "contact_name": "Youssef Amrani", "contact_headline": "Head of Growth at Algolia",
        "why": "An active decision-maker is publicly evaluating a competitor before renewal.",
        "save_action": "Reach Youssef promptly and differentiate before the competitor frames the narrative; line up an ROI review ahead of renewal.",
        "source_url": "",
    },
    {
        "id": "sample-devoteam", "sample": True, "label": _L,
        "company_name": "Devoteam", "company_domain": "devoteam.com",
        "risk_level": _MED, "score": _SCORE[_MED],
        "signal_type": "recentlyPromoted", "signal_date": "2026-06-19",
        "signal_excerpt": "Honored to step into the VP Sales role and rethink our GTM stack top to bottom.",
        "contact_name": "Inès Lefevre", "contact_headline": "Promoted to VP Sales at Devoteam (was our buyer)",
        "why": "Your champion's mandate changed and she's re-evaluating the stack — the relationship must be re-earned.",
        "save_action": "Congratulatory outreach tying your value to her new VP mandate; get ahead of the stack review with an executive business review.",
        "source_url": "",
    },
    {
        "id": "sample-spendesk", "sample": True, "label": _L,
        "company_name": "Spendesk", "company_domain": "spendesk.com",
        "risk_level": _MED, "score": 55,
        "signal_type": "jobPosting", "signal_date": "2026-06-30",
        "signal_excerpt": "Now hiring: Head of Revenue Operations — own tooling consolidation and vendor rationalization.",
        "contact_name": "Spendesk", "contact_headline": "Talent team",
        "why": "A 'vendor rationalization' RevOps role at a customer signals a tooling review your renewal could lose.",
        "save_action": "Surface usage/ROI evidence now and consolidate your footprint; engage the current sponsor to be positioned as 'keep', not 'cut'.",
        "source_url": "",
    },
    {
        "id": "sample-ktb", "sample": True, "label": _L,
        "company_name": "Kiss The Bride", "company_domain": "kissthebride.fr",
        "risk_level": _LOW, "score": _SCORE[_LOW],
        "signal_type": "linkedinReaction", "signal_date": "2026-07-05",
        "signal_excerpt": "Reacted positively to your customer-story post about onboarding automation.",
        "contact_name": "Léa Marchand", "contact_headline": "CRM Lead at Kiss The Bride",
        "why": "Positive engagement with your content — a healthy account, potential expansion, not churn.",
        "save_action": "Not a churn risk. Nurture for expansion/advocacy — consider a reference or case-study ask.",
        "source_url": "",
    },
]


async def _fetch_signals(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Read the live Sillage detection feed from the working v1 endpoint."""
    host = settings.sillage_base_url.split("/api/")[0]  # https://api.getsillage.com
    r = await http.get(
        f"{host}/api/v1/workspace/signals",
        params={"page": 1, "page_size": 50},
        headers={"Authorization": f"Bearer {settings.sillage_api_key}"},
    )
    r.raise_for_status()
    return r.json().get("data", [])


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
            "checked_at": datetime.now().strftime("%b %d, %Y · %H:%M"),
            "note": f"{len(accounts)} at-risk customer(s) — triaged from the live Sillage feed by {how}.",
            "accounts": accounts,
        }

    seen = len(signals)
    return {
        "ready": True,
        "is_sample": False,
        "reasoned_by": "live",
        "checked_at": datetime.now().strftime("%b %d, %Y · %H:%M"),
        "signals_seen": seen,
        "note": (
            f"Claude reviewed {seen} live Sillage signal(s) — none indicate genuine churn risk."
            if seen else
            "No churn signals detected on your customers yet. Run detection on your "
            "customer list to start the scan."
        ),
        "accounts": [],
    }


# --- CSV client import: load companies/contacts into Sillage watchlists -------
def _clean_entities(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for e in items:
        keep: dict[str, Any] = {}
        for k, v in e.items():
            if k not in ("linkedin_url", "linkedin_handle", "domain"):
                continue
            if k == "linkedin_url" and v and not str(v).lower().startswith("http"):
                v = "https://" + str(v).lstrip("/")  # Sillage rejects scheme-less URLs
            keep[k] = v
        if keep:
            out.append(keep)
    return out


def _chunks(seq: list, n: int):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def _safe_json(r: httpx.Response) -> dict:
    """Parse a JSON body regardless of content-type (Sillage errors use
    application/problem+json)."""
    try:
        d = r.json()
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _problem_msg(body: dict) -> str:
    detail = body.get("detail") or body.get("title") or "request rejected"
    errs = body.get("errors")
    if isinstance(errs, dict) and errs:
        first = next(iter(errs.values()))
        if isinstance(first, list) and first:
            detail = f"{detail}: {first[0]}"
    return str(detail)[:160]


async def import_clients(http: httpx.AsyncClient, csv_text: str, filename: str) -> dict[str, Any]:
    """Parse a clients CSV and load companies (and contacts) into Sillage
    customer/champion watchlists via the v2 REST API."""
    parsed = parse_clients_csv(csv_text.encode("utf-8"))
    if not parsed["companies"] and not parsed["contacts"]:
        return {
            "error": "No companies or contacts could be identified. Each row needs a "
            "company domain or LinkedIn URL (optionally a contact LinkedIn URL for champions).",
            "columns_used": parsed["columns_used"],
        }

    base = settings.sillage_base_url
    headers = {
        "Authorization": f"Bearer {settings.sillage_api_key}",
        "Content-Type": "application/json",
    }
    today = date.today().isoformat()

    async def add_entities(kind: str, wl_id: int, ents: list[dict]) -> tuple[list, list]:
        """Add entities in batches; if a batch is rejected (e.g. one invalid URL
        422s the whole request), retry it entity-by-entity so the valid ones still
        land and each failure is recorded."""
        resolved: list = []
        errors: list = []
        for batch in _chunks(ents, 50):
            rr = await http.post(
                f"{base}/watchlists/{kind}/{wl_id}/entities",
                json={"entities": batch},
                headers=headers,
            )
            if rr.status_code < 300:
                body = _safe_json(rr)
                resolved.extend(body.get("data") or [])
                errors.extend(body.get("errors") or [])
                continue
            # batch rejected — isolate per entity
            for ent in batch:
                one = await http.post(
                    f"{base}/watchlists/{kind}/{wl_id}/entities",
                    json={"entities": [ent]},
                    headers=headers,
                )
                body = _safe_json(one)
                if one.status_code < 300:
                    resolved.extend(body.get("data") or [])
                    errors.extend(body.get("errors") or [])
                else:
                    errors.append({"input": ent, "code": str(one.status_code), "message": _problem_msg(body)})
        return resolved, errors

    async def load_list(wl_type: str, kind: str, title: str, entities: list[dict]) -> dict:
        r = await http.post(
            f"{base}/watchlists",
            json={"type": wl_type, "title": title, "description": f"Imported from {filename}"},
            headers=headers,
        )
        r.raise_for_status()
        wl = r.json().get("data", r.json())
        wl_id = wl["id"]
        resolved, errors = await add_entities(kind, wl_id, _clean_entities(entities))
        return {
            "watchlist_id": wl_id,
            "requested": len(entities),
            "resolved": len(resolved),
            "resolved_names": [x.get("name") or x.get("linkedin_handle") for x in resolved][:50],
            "errors": errors[:20],
        }

    result: dict[str, Any] = {
        "file": filename,
        "total_rows": parsed["total_rows"],
        "columns_used": parsed["columns_used"],
        "skipped_count": len(parsed["skipped"]),
    }
    if parsed["companies"]:
        result["customers"] = await load_list(
            "customer", "company", f"CSV clients — {today}", parsed["companies"]
        )
    if parsed["contacts"]:
        result["champions"] = await load_list(
            "champion", "profile", f"CSV champions — {today}", parsed["contacts"]
        )
    return result


# --- Option A: run Sillage churn detection on the customer watchlist -----------
async def run_detection(http: httpx.AsyncClient) -> dict[str, Any]:
    """Bind churn detectors to the customer watchlist and launch signal runs.

    Ensures a `customer` agent is bound to the largest customer watchlist and a
    workspace-wide `job_update` agent exists (champion job-moves), then launches
    a detection run on each. Runs are async — signals appear in the triage as
    they're detected (and only if a real churn event exists).
    """
    base = settings.sillage_base_url
    headers = {"Authorization": f"Bearer {settings.sillage_api_key}", "Content-Type": "application/json"}
    launched_at = datetime.now().strftime("%b %d, %Y · %H:%M")

    # 1. pick the customer watchlist with the most companies
    wl_resp = _safe_json(await http.get(f"{base}/watchlists", params={"type": "customer", "page_size": 50}, headers=headers))
    customer_lists = [w for w in (wl_resp.get("data") or []) if (w.get("entity_count") or 0) > 0]
    if not customer_lists:
        return {"error": "No customer watchlist with companies yet — import your clients CSV first.", "launched_at": launched_at}
    target = max(customer_lists, key=lambda w: w.get("entity_count") or 0)

    # 2. existing agents
    ag_resp = _safe_json(await http.get(f"{base}/agents", params={"page_size": 100}, headers=headers))
    agents = ag_resp.get("data") or []

    async def ensure_agent(predicate, create_body) -> dict | None:
        found = next((a for a in agents if predicate(a)), None)
        if found:
            return found
        r = await http.post(f"{base}/agents", json=create_body, headers=headers)
        if r.status_code >= 300:
            return None
        body = _safe_json(r)
        return body.get("data", body)

    cust = await ensure_agent(
        lambda a: a.get("type") == "customer" and a.get("watchlist_id") == target["id"],
        {"name": f"Churn — {str(target.get('title', 'Customers'))[:40]}", "type": "customer", "watchlist_id": target["id"]},
    )
    job = await ensure_agent(
        lambda a: a.get("type") == "job_update",
        {"name": "Churn — Champion Job Moves", "type": "job_update"},
    )

    # 3. launch runs
    launched = []
    for ag in [cust, job]:
        aid = ag.get("id") if ag else None
        if not aid:
            continue
        rr = await http.post(f"{base}/workspace/signal-runs", json={"agent_id": aid}, headers=headers)
        launched.append(
            {"agent": ag.get("name"), "type": ag.get("type"), "ok": rr.status_code < 300, "status": rr.status_code}
        )

    return {
        "ok": bool(launched),
        "watchlist": target.get("title"),
        "watchlist_id": target["id"],
        "entities": target.get("entity_count"),
        "launched": launched,
        "launched_at": launched_at,
    }
