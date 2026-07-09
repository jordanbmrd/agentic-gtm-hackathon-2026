#!/usr/bin/env python3
"""Console — the web app driving the GTM agent.

Flow:
  1. You enter your company.
  2. The agent finds warm leads (Sillage feed, or Claude web research).
  3. You build a full campaign per lead on demand (contact + page + voice + email).
  4. You email the landing page (simulated) and trigger the call (browser playback).

Zero third-party server deps: stdlib http.server + the agent package.

    python serve.py            # http://localhost:8000
    python serve.py --port 9000
"""

from __future__ import annotations

import argparse
import asyncio
import json
import mimetypes
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from agent import briefing as briefing_mod
from agent import credits, crm, icp, ledger
from agent.brain import Brain
from agent.config import settings
from agent.models import INBOUND_CHANNELS, Campaign, Company, MarketMap, ScoredSignal
from agent.orchestrator import Orchestrator
from agent.services.retention import assess as assess_retention
from agent.services.sillage import SillageClient
from agent.services.retention import import_clients, run_detection

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
WEB = ROOT / "web"
OUT.mkdir(exist_ok=True)

# The two GTM motions the console runs, each with its own lead list + find job.
MODES = ("partnerships", "outbound")

COMPANY_FILE = OUT / "_company.json"
INBOUND_FILE = OUT / "_inbound.json"
INBOUND_DIGEST_FILE = OUT / "_inbound_digest.json"
# Real CRM export (gitignored) wins over the synthetic sample when present.
REAL_CRM = ROOT / "data" / "crm.csv"
SAMPLE_CRM = ROOT / "data" / "crm_sample.csv"

OUTCOMES = ("reply", "meeting", "closed_won", "closed_lost")


def leads_file(mode: str) -> Path:
    return OUT / f"_leads_{mode}.json"


def market_file(mode: str) -> Path:
    return OUT / f"_market_{mode}.json"


# ---- in-memory job state (guarded by _lock) ----
_lock = threading.Lock()
_finding = {m: {"running": False, "error": None} for m in MODES}  # per mode
_builds: dict[str, dict] = {}  # lead_id -> {running, phase, error}
_scan = {"running": False, "error": None}  # live Sillage signal run
_eval = {"running": False, "error": None}
_briefing = {"running": False, "error": None}
_inbound = {"running": False, "error": None}

# Live agent-reasoning feed, per job: 'find:<mode>' | 'build:<lead_id>' | 'scan'.
# Each entry: {"kind": "step|thinking|search|result", "text": str}. Bounded.
_activity: dict[str, list[dict]] = {}


def add_activity(key: str, kind: str, text: str) -> None:
    with _lock:
        log = _activity.setdefault(key, [])
        log.append({"kind": kind, "text": text})
        del log[:-150]


def event_sink(key: str):
    """An Orchestrator/Brain on_event callback bound to one job's feed."""
    _activity[key] = []
    return lambda kind, text: add_activity(key, kind, text)


# ---- one persistent asyncio loop for all coroutine work ----
# A fresh asyncio.run() per call tears the loop down each time, so httpx/anthropic
# connection cleanup can fire after the loop is closed ("Event loop is closed").
# A single long-lived loop in a daemon thread avoids that entirely.
_async_loop = asyncio.new_event_loop()
threading.Thread(target=_async_loop.run_forever, daemon=True).start()


def run_async(coro):
    """Run a coroutine on the shared background loop and return its result."""
    return asyncio.run_coroutine_threadsafe(coro, _async_loop).result()


# ------------------------------------------------------------------ storage
def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def load_company() -> dict | None:
    return _read_json(COMPANY_FILE, None)


def load_leads(mode: str) -> list[dict]:
    return _read_json(leads_file(mode), [])


def load_market(mode: str) -> dict | None:
    return _read_json(market_file(mode), None)


def find_lead(lead_id: str) -> tuple[str, dict] | tuple[None, None]:
    """Locate a lead across both modes; returns (mode, lead_dict)."""
    for mode in MODES:
        for lead in load_leads(mode):
            if lead.get("lead_id") == lead_id:
                return mode, lead
    return None, None


def campaign_file(lead_id: str) -> Path:
    return OUT / lead_id / "campaign.json"


def load_campaign(lead_id: str) -> dict | None:
    return _read_json(campaign_file(lead_id), None)


def save_campaign(lead_id: str, data: dict) -> None:
    p = campaign_file(lead_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str))


# --------------------------------------------------------------- background
def run_find(mode: str) -> None:
    company = Company(**load_company())

    async def go() -> list[dict]:
        async with httpx.AsyncClient(timeout=90) as http:
            orch = Orchestrator(http, OUT, on_event=event_sink(f"find:{mode}"))
            leads = await orch.find_leads(company, mode=mode, n=5)
            return [l.model_dump() for l in leads]

    try:
        leads = run_async(go())
        leads_file(mode).write_text(json.dumps(leads, indent=2, ensure_ascii=False, default=str))
        with _lock:
            _finding[mode] = {"running": False, "error": None}
    except Exception as e:  # surface to the UI, never crash the server
        with _lock:
            _finding[mode] = {"running": False, "error": str(e)}


def run_discover(mode: str, depth: str) -> None:
    """Outbound market discovery: competitors + tagged targets (quick or deep merge)."""
    company = Company(**load_company())
    # quick = fresh map; deep ("go deeper") = extend the existing map (merge + dedup)
    existing_raw = load_market(mode) if depth == "deep" else None
    existing = MarketMap(**existing_raw) if existing_raw else None

    async def go() -> MarketMap:
        async with httpx.AsyncClient(timeout=None) as http:
            orch = Orchestrator(http, OUT, on_event=event_sink(f"find:{mode}"))
            return await orch.discover_market(company, depth=depth, existing=existing)

    try:
        market = run_async(go())
        dump = market.model_dump()
        market_file(mode).write_text(json.dumps(dump, indent=2, ensure_ascii=False, default=str))
        # targets are the mode's leads → the existing build/state flow works unchanged
        leads_file(mode).write_text(
            json.dumps(dump["targets"], indent=2, ensure_ascii=False, default=str)
        )
        with _lock:
            _finding[mode] = {"running": False, "error": None}
    except Exception as e:  # surface to the UI, never crash the server
        with _lock:
            _finding[mode] = {"running": False, "error": str(e)}


def run_build(lead_id: str, mode: str) -> None:
    company = Company(**load_company())
    lead_dict = next((l for l in load_leads(mode) if l.get("lead_id") == lead_id), None)
    if not lead_dict:
        with _lock:
            _builds[lead_id] = {"running": False, "phase": None, "error": "lead not found"}
        return
    lead = ScoredSignal(**lead_dict)

    def progress(phase: str, campaign: Campaign) -> None:
        with _lock:
            _builds[lead_id] = {"running": True, "phase": phase, "error": None}
        save_campaign(lead_id, campaign.model_dump())

    async def go() -> Campaign:
        async with httpx.AsyncClient(timeout=90) as http:
            orch = Orchestrator(http, OUT, on_event=event_sink(f"build:{lead_id}"))
            return await orch.build_campaign(company, lead, mode=mode, progress=progress)

    try:
        campaign = run_async(go())
        save_campaign(lead_id, campaign.model_dump())
        with _lock:
            _builds[lead_id] = {"running": False, "phase": "done", "error": None}
        # every campaign is an experiment — it starts life as a ledger row
        ledger.record(
            kind="campaign",
            motion=mode,
            company=lead.company_name,
            domain=lead.company_domain,
            contact_title=campaign.contact.job_title if campaign.contact else None,
            signal_type=lead.signal_type,
            detail="campaign built (draft only — nothing sent)",
        )
    except Exception as e:
        with _lock:
            _builds[lead_id] = {"running": False, "phase": None, "error": str(e)}


def run_scan() -> None:
    """Live Sillage scan: launch a fresh signal run on every agent, wait for the
    detections to land, then re-score the partnerships leads from the new feed."""

    async def go() -> None:
        async with httpx.AsyncClient(timeout=60) as http:
            sillage = SillageClient(http)
            agents = await sillage.list_agents()
            if not agents:
                raise RuntimeError("no Sillage agents configured in the workspace")
            add_activity("scan", "step", f"Launching fresh signal runs on {len(agents)} Sillage agent(s)…")
            run_ids: list[str] = []
            for a in agents:
                agent_id = a.get("id") or a.get("agent_id") or a.get("uid")
                name = a.get("name") or a.get("type") or agent_id
                try:
                    for r in await sillage.launch_signal_run(agent_id):
                        rid = r.get("signal_request_id")
                        if rid:
                            run_ids.append(rid)
                    add_activity("scan", "search", f"Agent “{name}” scanning…")
                except Exception as e:
                    add_activity("scan", "result", f"Agent “{name}” skipped ({e})")
            if not run_ids:
                raise RuntimeError("no signal runs could be launched")
            stages = await asyncio.gather(
                *(sillage.wait_signal_run(rid, timeout_s=240) for rid in run_ids)
            )
            done = sum(1 for s in stages if s.startswith("completed"))
            add_activity("scan", "result", f"{done}/{len(run_ids)} signal run(s) completed — feed refreshed")

    try:
        asyncio.run(go())
        with _lock:
            _scan.update(running=False, error=None)
        # fresh detections are in — re-score the partnerships leads right away
        with _lock:
            already = _finding["partnerships"]["running"]
            if not already:
                _finding["partnerships"] = {"running": True, "error": None}
        if not already:
            run_find("partnerships")
    except Exception as e:
        with _lock:
            _scan.update(running=False, error=str(e))


def run_eval() -> None:
    """70/30 holdout: re-derive the ICP from the ledger, test it blind."""
    company = Company(**load_company())

    try:
        run_async(icp.run_holdout(company))
        with _lock:
            _eval.update(running=False, error=None)
    except Exception as e:
        with _lock:
            _eval.update(running=False, error=str(e))


def run_briefing() -> None:
    """Spoken morning briefing: signals + churn radar + pipeline → Gradium."""
    comp = load_company()
    company = (
        Company(**comp)
        if comp
        else Company(name=settings.brand_name, description=settings.brand_pitch)
    )
    at_risk = get_retention().get("accounts", [])
    leads_by_mode = {m: len(load_leads(m)) for m in MODES}

    async def go() -> dict:
        async with httpx.AsyncClient(timeout=120) as http:
            return await briefing_mod.generate(http, company, at_risk, leads_by_mode)

    try:
        run_async(go())
        with _lock:
            _briefing.update(running=False, error=None)
    except Exception as e:
        with _lock:
            _briefing.update(running=False, error=str(e))


def run_inbound(payload: dict) -> None:
    """Score-and-route one inbound lead against the (derived) ICP; log it to the ledger."""
    company = Company(**load_company())

    async def go():
        return await Brain().score_inbound(company, payload, icp.icp_summary())

    try:
        verdict = run_async(go())
        items = _read_json(INBOUND_FILE, [])
        item = {
            **verdict.model_dump(),
            "id": f"in-{len(items):04d}",
            "domain": payload.get("domain"),
            "context": payload.get("context"),
            "channel": payload.get("channel"),
            "interactions": payload.get("interactions"),
            "contact_name": payload.get("contact_name"),
            "contact_title": payload.get("contact_title"),
            "against_derived_icp": icp.icp_summary() is not None,
        }
        items.insert(0, item)
        INBOUND_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False, default=str))
        ledger.record(
            kind="inbound",
            motion="inbound",
            company=verdict.company_name,
            domain=payload.get("domain"),
            contact_title=payload.get("contact_title"),
            signal_type=f"inbound_{payload.get('channel') or 'lead'}",
            detail=f"scored {verdict.score}, "
            + ("prequalified" if verdict.prequalified else "not prequalified")
            + f", routed '{verdict.route}'"
            + (f" (segment: {verdict.matched_segment})" if verdict.matched_segment else ""),
        )
        with _lock:
            _inbound.update(running=False, error=None)
    except Exception as e:
        with _lock:
            _inbound.update(running=False, error=str(e))


ROUTE_EMOJI = {"hot": "🔥", "qualified": "✅", "nurture": "🌱", "ignore": "🚫"}


def _post_slack(digest: dict) -> bool:
    """Push the digest to a real Slack incoming webhook when one is configured."""
    if not settings.slack_webhook_url:
        return False
    lines = [f"*{digest['headline']}*"]
    for l in digest["leads"]:
        lines.append(
            f"{l['rank']}. {ROUTE_EMOJI.get(l['route'], '•')} *{l['company']}* — "
            f"{l['score']}/100 · {l['route'].upper()} — {l['comment']}"
        )
    try:
        httpx.post(settings.slack_webhook_url, json={"text": "\n".join(lines)}, timeout=10)
        return True
    except Exception:
        return False


def run_inbound_batch() -> None:
    """Simulate the inbound feed: fabricate a fortnight of incoming leads from the accounts
    the console already knows, push each through the same score-and-route engine, then
    notify the sales channel with the ranked digest."""
    company = Company(**load_company())
    summary = icp.icp_summary()

    # the simulated feed draws from companies the console already mapped
    known, seen = [], set()
    for mode in MODES:
        for l in load_leads(mode):
            key = l.get("company_domain") or l.get("company_name")
            if key and key not in seen:
                seen.add(key)
                known.append(
                    {
                        "company_name": l.get("company_name"),
                        "domain": l.get("company_domain"),
                        "summary": l.get("summary"),
                    }
                )

    async def go():
        brain = Brain()
        batch = await brain.simulate_inbound(company, known)
        sem = asyncio.Semaphore(3)

        async def one(sub):
            if sub.channel not in INBOUND_CHANNELS:
                sub.channel = "other"
            async with sem:
                return sub, await brain.score_inbound(company, sub.model_dump(), summary)

        return await asyncio.gather(*(one(s) for s in batch.leads))

    try:
        results = run_async(go())
        items = _read_json(INBOUND_FILE, [])
        for sub, verdict in sorted(results, key=lambda rv: rv[1].score):  # best ends up on top
            items.insert(
                0,
                {
                    **verdict.model_dump(),
                    "id": f"in-{len(items):04d}",
                    "domain": sub.domain,
                    "context": sub.context,
                    "channel": sub.channel,
                    "interactions": sub.interactions,
                    "interaction_history": sub.interaction_history,
                    "contact_name": sub.contact_name,
                    "contact_title": sub.contact_title,
                    "simulated": True,
                    "against_derived_icp": summary is not None,
                },
            )
            ledger.record(
                kind="inbound",
                motion="inbound",
                company=verdict.company_name,
                domain=sub.domain,
                contact_title=sub.contact_title,
                signal_type=f"inbound_{sub.channel}",
                detail=f"scored {verdict.score}, "
                + ("prequalified" if verdict.prequalified else "not prequalified")
                + f", routed '{verdict.route}' (simulated feed)",
            )
        INBOUND_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False, default=str))

        # ranked digest → the sales channel
        ranked = sorted(results, key=lambda rv: rv[1].score, reverse=True)
        preq = sum(1 for _, v in ranked if v.prequalified)
        digest = {
            "channel": "#sales",
            "posted_at": datetime.now().isoformat(timespec="seconds"),
            "headline": f"Inbound feed qualified — {len(ranked)} leads in, {preq} pre-qualified",
            "leads": [
                {
                    "rank": i + 1,
                    "company": v.company_name,
                    "score": v.score,
                    "route": v.route,
                    "prequalified": v.prequalified,
                    "comment": v.comment,
                    "next_action": v.next_action,
                    "via": sub.channel,
                }
                for i, (sub, v) in enumerate(ranked)
            ],
        }
        digest["delivered"] = "webhook" if _post_slack(digest) else "simulated"
        INBOUND_DIGEST_FILE.write_text(json.dumps(digest, indent=2, ensure_ascii=False))
        with _lock:
            _inbound.update(running=False, error=None)
    except Exception as e:
        with _lock:
            _inbound.update(running=False, error=str(e))


def _mode_state(mode: str) -> dict:
    leads_out = []
    for lead in load_leads(mode):
        lid = lead.get("lead_id")
        job = _builds.get(lid, {})
        audio = f"/out/{lid}/pitch.wav" if (OUT / str(lid) / "pitch.wav").is_file() else None
        leads_out.append(
            {
                **lead,
                "campaign": load_campaign(lid),
                "building": job.get("running", False),
                "phase": job.get("phase"),
                "build_error": job.get("error"),
                "audio": audio,
                "activity": _activity.get(f"build:{lid}", []) if job.get("running") else [],
            }
        )
    market = load_market(mode)
    return {
        "finding": _finding[mode]["running"],
        "find_error": _finding[mode]["error"],
        "activity": _activity.get(f"find:{mode}", []) if _finding[mode]["running"] else [],
        "leads": leads_out,
        "market": {"summary": market.get("summary"), "competitors": market.get("competitors", [])}
        if market
        else None,
    }


def build_state() -> dict:
    return {
        "company": load_company(),
        "modes": {mode: _mode_state(mode) for mode in MODES},
        "scan": {**_scan, "activity": _activity.get("scan", []) if _scan["running"] else []},
    }


# --- company images (SerpAPI Google Images) — cached per query, key stays server-side ---
_images_cache: dict[str, dict] = {}


def get_company_images(query: str) -> dict:
    cached = _images_cache.get(query)
    if cached is not None:
        return cached
    if not settings.serpapi_api_key:
        return {"images": [], "error": "SERPAPI_API_KEY not set"}
    try:
        r = httpx.get(
            "https://serpapi.com/search.json",
            params={
                "engine": "google_images",
                "q": query,
                "api_key": settings.serpapi_api_key,
                "safe": "active",
            },
            timeout=20,
        )
        r.raise_for_status()
        results = r.json().get("images_results", [])[:8]
        data = {
            "images": [
                {
                    "thumbnail": i.get("thumbnail"),
                    "original": i.get("original"),
                    "title": i.get("title"),
                    "source": i.get("source"),
                }
                for i in results
                if i.get("thumbnail")
            ]
        }
    except Exception as e:  # never crash the UI over an image strip
        return {"images": [], "error": str(e)}
    _images_cache[query] = data
    return data


# --- retention (churn radar) — third motion, computed on demand from Sillage ---
_retention_cache: dict = {"data": None, "at": 0.0}


def get_retention() -> dict:
    import time

    now = time.time()
    if _retention_cache["data"] is not None and now - _retention_cache["at"] < 20:
        return _retention_cache["data"]

    comp = load_company()
    company = (
        Company(**comp)
        if comp
        else Company(name=settings.brand_name, description=settings.brand_pitch)
    )

    async def go() -> dict:
        async with httpx.AsyncClient(timeout=120) as http:
            return await assess_retention(http, company)

    try:
        data = run_async(go())
    except Exception as e:
        data = {"ready": False, "is_sample": False, "note": f"error: {e}", "accounts": []}
    _retention_cache.update(data=data, at=now)
    return data


# ------------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, code: int, payload) -> None:
        body = json.dumps(payload, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return {}

    # ---- GET ----
    def do_GET(self) -> None:
        path = unquote(self.path.split("?", 1)[0])

        if path in ("/", "/index.html"):
            return self._file(WEB / "index.html", "text/html; charset=utf-8")
        if path in ("/landing", "/landing.html"):
            return self._file(WEB / "landing.html", "text/html; charset=utf-8")
        if path == "/api/state":
            return self._json(200, build_state())
        if path == "/api/health":
            return self._json(200, {"ok": True, "build": "retention+csv+detect+sharedloop"})
        if path == "/api/retention":
            return self._json(200, get_retention())
        if path == "/api/images":
            q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0].strip()
            if not q:
                return self._json(400, {"error": "q required"})
            return self._json(200, get_company_images(q))
        if path == "/api/ledger":
            rows = ledger.read()
            return self._json(
                200,
                {
                    "summary": ledger.summary(),
                    "events": list(reversed(rows))[:150],
                    "credits": credits.usage(),
                    "sample_available": SAMPLE_CRM.is_file(),
                },
            )
        if path == "/api/eval":
            with _lock:
                state = dict(_eval)
            return self._json(200, {**state, "report": icp.load_report()})
        if path == "/api/briefing":
            with _lock:
                state = dict(_briefing)
            return self._json(200, {**state, "briefing": briefing_mod.load()})
        if path == "/api/inbound":
            with _lock:
                state = dict(_inbound)
            return self._json(
                200,
                {
                    **state,
                    "leads": _read_json(INBOUND_FILE, []),
                    "digest": _read_json(INBOUND_DIGEST_FILE, None),
                },
            )
        if path.startswith("/out/"):
            target = (ROOT / path.lstrip("/")).resolve()
            if OUT in target.parents and target.is_file():
                return self._file(target, mimetypes.guess_type(str(target))[0] or "application/octet-stream")
        if path.startswith("/web/"):
            target = (ROOT / path.lstrip("/")).resolve()
            if WEB in target.parents and target.is_file():
                return self._file(target, mimetypes.guess_type(str(target))[0] or "application/octet-stream")

        self._json(404, {"error": "not found"})

    # ---- POST ----
    def do_POST(self) -> None:
        path = unquote(self.path.split("?", 1)[0])
        body = self._body()

        if path == "/api/company":
            try:
                company = Company(**{k: v for k, v in body.items() if v not in (None, "")})
            except Exception as e:
                return self._json(400, {"error": f"invalid company: {e}"})
            COMPANY_FILE.write_text(json.dumps(company.model_dump(), indent=2, ensure_ascii=False))
            return self._json(200, company.model_dump())

        if path == "/api/find":
            if not load_company():
                return self._json(400, {"error": "set your company first"})
            mode = body.get("mode", "partnerships")
            if mode not in MODES:
                return self._json(400, {"error": f"unknown mode: {mode}"})
            with _lock:
                if _finding[mode]["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _finding[mode] = {"running": True, "error": None}
            threading.Thread(target=run_find, args=(mode,), daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/discover":
            if not load_company():
                return self._json(400, {"error": "set your company first"})
            mode = body.get("mode", "outbound")
            depth = body.get("depth", "quick")
            if mode not in MODES:
                return self._json(400, {"error": f"unknown mode: {mode}"})
            if depth not in ("quick", "deep"):
                return self._json(400, {"error": f"unknown depth: {depth}"})
            with _lock:
                if _finding[mode]["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _finding[mode] = {"running": True, "error": None}
            threading.Thread(target=run_discover, args=(mode, depth), daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/build":
            lead_id = body.get("lead_id")
            if not lead_id:
                return self._json(400, {"error": "lead_id required"})
            mode = body.get("mode")
            if mode not in MODES:
                mode, _ = find_lead(lead_id)  # fall back to locating the lead
            if mode not in MODES:
                return self._json(400, {"error": "lead not found"})
            with _lock:
                if _builds.get(lead_id, {}).get("running"):
                    return self._json(200, {"ok": True, "already": True})
                _builds[lead_id] = {"running": True, "phase": "contact", "error": None}
            threading.Thread(target=run_build, args=(lead_id, mode), daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/scan":
            with _lock:
                if _scan["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _scan.update(running=True, error=None)
            _activity["scan"] = []
            threading.Thread(target=run_scan, daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/email":
            lead_id = body.get("lead_id")
            camp = load_campaign(lead_id) if lead_id else None
            if not camp or not camp.get("email"):
                return self._json(400, {"error": "no email draft for this lead"})
            camp["email"]["sent"] = True
            for draft in camp.get("emails") or []:
                draft["sent"] = True
            save_campaign(lead_id, camp)
            sig = camp.get("signal", {})
            ledger.record(
                kind="outreach",
                motion=camp.get("mode", "outbound"),
                company=sig.get("company_name", ""),
                domain=sig.get("company_domain"),
                signal_type=sig.get("signal_type"),
                detail="email send simulated from the console",
            )
            return self._json(200, camp["email"])

        if path == "/api/outcome":
            # Close the loop: a real-world outcome becomes a labeled datapoint.
            lead_id, outcome = body.get("lead_id"), body.get("outcome")
            if outcome not in OUTCOMES:
                return self._json(400, {"error": f"outcome must be one of {OUTCOMES}"})
            camp = load_campaign(lead_id) if lead_id else None
            if not camp:
                return self._json(400, {"error": "no campaign for this lead"})
            camp["outcome"] = outcome
            save_campaign(lead_id, camp)
            sig = camp.get("signal", {})
            contact = camp.get("contact") or {}
            ledger.record(
                kind="outcome",
                motion=camp.get("mode", "outbound"),
                company=sig.get("company_name", ""),
                domain=sig.get("company_domain"),
                contact_title=contact.get("job_title"),
                signal_type=sig.get("signal_type"),
                outcome=outcome,
                detail="outcome logged from the console",
            )
            return self._json(200, {"ok": True, "outcome": outcome})

        if path == "/api/ledger/seed":
            if ledger.summary()["seeded"] and not body.get("force"):
                return self._json(200, {"already": True, **ledger.summary()})
            raw_csv = body.get("csv")
            file_src = REAL_CRM if REAL_CRM.is_file() else SAMPLE_CRM
            source = raw_csv if raw_csv else file_src
            if not raw_csv and not file_src.is_file():
                return self._json(400, {"error": "no CSV provided and no sample dataset found"})
            try:
                result = crm.import_csv(source)
            except Exception as e:
                return self._json(400, {"error": f"import failed: {e}"})
            return self._json(200, {**result, "sample": not raw_csv and file_src == SAMPLE_CRM})

        if path == "/api/eval/run":
            if not load_company():
                return self._json(400, {"error": "set your company first"})
            n = len(ledger.outcome_rows())
            if n < icp.MIN_OUTCOME_ROWS:
                return self._json(
                    400,
                    {"error": f"only {n} outcome rows in the ledger — connect the CRM first (it is the seed)"},
                )
            with _lock:
                if _eval["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _eval.update(running=True, error=None)
            threading.Thread(target=run_eval, daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/briefing":
            with _lock:
                if _briefing["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _briefing.update(running=True, error=None)
            threading.Thread(target=run_briefing, daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/inbound/simulate":
            if not load_company():
                return self._json(400, {"error": "set your company first"})
            with _lock:
                if _inbound["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _inbound.update(running=True, error=None)
            threading.Thread(target=run_inbound_batch, daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/inbound":
            if not load_company():
                return self._json(400, {"error": "set your company first"})
            if not body.get("company_name"):
                return self._json(400, {"error": "company_name required"})
            if body.get("channel") and body["channel"] not in INBOUND_CHANNELS:
                return self._json(400, {"error": f"unknown channel: {body['channel']}"})
            with _lock:
                if _inbound["running"]:
                    return self._json(200, {"ok": True, "already": True})
                _inbound.update(running=True, error=None)
            threading.Thread(target=run_inbound, args=(body,), daemon=True).start()
            return self._json(200, {"ok": True})

        if path == "/api/retention/upload":
            content = body.get("content")
            filename = body.get("filename", "clients.csv")
            if not content:
                return self._json(400, {"error": "empty CSV"})

            async def go() -> dict:
                async with httpx.AsyncClient(timeout=120) as http:
                    return await import_clients(http, content, filename)

            try:
                data = run_async(go())
            except Exception as e:
                return self._json(500, {"error": f"{type(e).__name__}: {e}"})
            _retention_cache["data"] = None  # new watchlist — invalidate triage cache
            return self._json(422 if data.get("error") else 200, data)

        if path == "/api/retention/detect":
            async def go() -> dict:
                async with httpx.AsyncClient(timeout=120) as http:
                    return await run_detection(http)

            try:
                data = run_async(go())
            except Exception as e:
                return self._json(500, {"error": f"{type(e).__name__}: {e}"})
            _retention_cache["data"] = None  # runs launched — refresh triage next load
            return self._json(200, data)

        self._json(404, {"error": "not found"})

    def _file(self, target: Path, ctype: str) -> None:
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the GTM agent console")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    company = load_company()
    who = f"company set: {company['name']}" if company else "no company yet — set one in the UI"
    print(
        f"  Growth Protocol  →  http://{args.host}:{args.port}\n"
        f"  build: retention+csv+detect+sharedloop  ({who})\n"
        f"  verify: http://{args.host}:{args.port}/api/health\n  Ctrl+C to stop"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped")


if __name__ == "__main__":
    main()
