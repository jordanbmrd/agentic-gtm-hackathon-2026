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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import httpx

from agent.config import settings
from agent.models import Campaign, Company, MarketMap, ScoredSignal
from agent.orchestrator import Orchestrator
from agent.services.retention import assess as assess_retention

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
WEB = ROOT / "web"
OUT.mkdir(exist_ok=True)

# The two GTM motions the console runs, each with its own lead list + find job.
MODES = ("partnerships", "outbound")

COMPANY_FILE = OUT / "_company.json"


def leads_file(mode: str) -> Path:
    return OUT / f"_leads_{mode}.json"


def market_file(mode: str) -> Path:
    return OUT / f"_market_{mode}.json"


# ---- in-memory job state (guarded by _lock) ----
_lock = threading.Lock()
_finding = {m: {"running": False, "error": None} for m in MODES}  # per mode
_builds: dict[str, dict] = {}  # lead_id -> {running, phase, error}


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
            orch = Orchestrator(http, OUT)
            leads = await orch.find_leads(company, mode=mode, n=5)
            return [l.model_dump() for l in leads]

    try:
        leads = asyncio.run(go())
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
            orch = Orchestrator(http, OUT)
            return await orch.discover_market(company, depth=depth, existing=existing)

    try:
        market = asyncio.run(go())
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
            orch = Orchestrator(http, OUT)
            return await orch.build_campaign(company, lead, mode=mode, progress=progress)

    try:
        campaign = asyncio.run(go())
        save_campaign(lead_id, campaign.model_dump())
        with _lock:
            _builds[lead_id] = {"running": False, "phase": "done", "error": None}
    except Exception as e:
        with _lock:
            _builds[lead_id] = {"running": False, "phase": None, "error": str(e)}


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
            }
        )
    market = load_market(mode)
    return {
        "finding": _finding[mode]["running"],
        "find_error": _finding[mode]["error"],
        "leads": leads_out,
        "market": {"summary": market.get("summary"), "competitors": market.get("competitors", [])}
        if market
        else None,
    }


def build_state() -> dict:
    return {
        "company": load_company(),
        "modes": {mode: _mode_state(mode) for mode in MODES},
    }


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
        data = asyncio.run(go())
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
        if path == "/api/retention":
            return self._json(200, get_retention())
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

        if path == "/api/email":
            lead_id = body.get("lead_id")
            camp = load_campaign(lead_id) if lead_id else None
            if not camp or not camp.get("email"):
                return self._json(400, {"error": "no email draft for this lead"})
            camp["email"]["sent"] = True
            save_campaign(lead_id, camp)
            return self._json(200, camp["email"])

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
    print(f"  GTM Console  →  http://{args.host}:{args.port}\n  {who}\n  Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped")


if __name__ == "__main__":
    main()
