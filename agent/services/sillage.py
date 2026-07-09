"""Brick 1 — Sillage: the radar. Reads the detection feed (v2 REST).

API conventions (docs.getsillage.com, v2):
  - Base: https://api.getsillage.com/api/v2
  - Auth: Authorization: Bearer sk_live_...
  - GET /workspace/signals is cursor-paginated: {data: [...], meta: {next_cursor, has_more}}
  - POST /workspace/signal-runs triggers a fresh scan for an agent (202, poll by id)
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Optional

import httpx

from ..config import settings

# Snapshot cache: Sillage's LinkedIn pipe is a pre-release crash test — the demo
# must never depend on a live call. Every successful fetch is snapshotted; on a
# failed or empty fetch we serve the last snapshot instead.
CACHE_V2 = settings.out_dir / "_signals_cache_v2.json"


def load_snapshot(path: Path = CACHE_V2) -> list[dict[str, Any]]:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return []


def save_snapshot(signals: list[dict[str, Any]], path: Path = CACHE_V2) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(signals, indent=2, ensure_ascii=False, default=str))
    except OSError:
        pass  # cache is best-effort, never fatal


class SillageClient:
    def __init__(self, http: httpx.AsyncClient):
        self._http = http
        self._headers = {"Authorization": f"Bearer {settings.sillage_api_key}"}
        self._base = settings.sillage_base_url

    async def list_signals(self, limit: int = 50, max_pages: int = 3) -> list[dict[str, Any]]:
        """Newest-first detection feed: v2 cursor pagination, v1 fallback, snapshot backstop.

        The v2 /workspace/signals route currently 404s on some workspaces, while
        v1 is known-good — so any v2 failure (or empty read) falls back to v1.
        Sillage's LinkedIn pipe is a pre-release crash test, so if both live reads
        fail or come back empty we serve the last snapshot; every good read is saved.
        """
        try:
            signals = await self._list_signals_v2(limit, max_pages)
        except Exception:
            signals = []
        if not signals:
            try:
                signals = await self._list_signals_v1(limit)
            except Exception:
                signals = []
        if signals:
            save_snapshot(signals)
            return signals
        return load_snapshot()

    async def _list_signals_v2(self, limit: int, max_pages: int) -> list[dict[str, Any]]:
        signals: list[dict[str, Any]] = []
        cursor: Optional[str] = None
        for _ in range(max_pages):
            params: dict[str, Any] = {"limit": min(limit, 100)}
            if cursor:
                params["cursor"] = cursor
            r = await self._http.get(f"{self._base}/workspace/signals", params=params, headers=self._headers)
            r.raise_for_status()
            body = r.json()
            signals.extend(body.get("data") or [])
            meta = body.get("meta") or {}
            if not meta.get("has_more") or len(signals) >= limit:
                break
            cursor = meta.get("next_cursor")
        return signals[:limit]

    async def _list_signals_v1(self, limit: int) -> list[dict[str, Any]]:
        host = self._base.split("/api/")[0]
        r = await self._http.get(
            f"{host}/api/v1/workspace/signals",
            params={"page": 1, "page_size": min(limit, 100)},
            headers=self._headers,
        )
        r.raise_for_status()
        return (r.json().get("data") or [])[:limit]

    async def list_agents(self) -> list[dict[str, Any]]:
        r = await self._http.get(f"{self._base}/agents", params={"page_size": 25}, headers=self._headers)
        r.raise_for_status()
        return r.json().get("data", [])

    async def launch_signal_run(self, agent_id: str) -> list[dict[str, Any]]:
        """Trigger a fresh scan. Returns [{signal_request_id, stage}]. Safe to retry."""
        r = await self._http.post(
            f"{self._base}/workspace/signal-runs",
            json={"agent_id": agent_id},
            headers=self._headers,
        )
        r.raise_for_status()
        body = r.json()  # 202 returns a top-level list: [{signal_request_id, stage}]
        data = body.get("data", body) if isinstance(body, dict) else body
        return data if isinstance(data, list) else [data]

    async def wait_signal_run(self, signal_request_id: str, timeout_s: int = 300) -> str:
        """Poll a run to a terminal stage: completed | completed_partial | failed."""
        deadline = asyncio.get_event_loop().time() + timeout_s
        delay = 4.0
        while asyncio.get_event_loop().time() < deadline:
            r = await self._http.get(
                f"{self._base}/workspace/signal-runs/{signal_request_id}", headers=self._headers
            )
            r.raise_for_status()
            stage = (r.json().get("data") or r.json()).get("stage", "unknown")
            if stage in ("completed", "completed_partial", "failed"):
                return stage
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 20)
        return "timeout"
