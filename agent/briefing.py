"""Morning signal briefing — Gradium as a real feature, not a bolt-on.

The target user is a founder doing their own sales with no time to read
dashboards. Every morning: "three accounts moved overnight, here's who and
why" — spoken. Claude writes the script from the live signal feed, the churn
radar and the pipeline; Gradium voices it. Voice is never used for outreach —
nothing is sent.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from . import ledger
from .brain import Brain
from .config import settings
from .models import Company
from .services.gradium import GradiumClient
from .services.sillage import SillageClient

BRIEFING_JSON = settings.out_dir / "_briefing.json"
BRIEFING_WAV = settings.out_dir / "_briefing.wav"


async def generate(
    http: httpx.AsyncClient,
    company: Company,
    at_risk: list[dict[str, Any]],
    leads_by_mode: dict[str, int],
) -> dict[str, Any]:
    signals = await SillageClient(http).list_signals(limit=30)
    pipeline = {"open_leads": leads_by_mode, "ledger": ledger.summary()}

    script = await Brain().write_briefing(company, signals, at_risk[:6], pipeline)

    audio = None
    try:
        gradium = GradiumClient(http)
        voice_id = await gradium.pick_voice("en")
        if voice_id:
            await gradium.synthesize(script.script, voice_id, BRIEFING_WAV)
            audio = f"/out/{BRIEFING_WAV.name}"
    except Exception:
        pass  # fail soft: the written briefing still shows without audio

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "headline": script.headline,
        "highlights": script.highlights,
        "script": script.script,
        "audio": audio,
    }
    BRIEFING_JSON.parent.mkdir(parents=True, exist_ok=True)
    BRIEFING_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    return payload


def load() -> Optional[dict[str, Any]]:
    try:
        return json.loads(BRIEFING_JSON.read_text())
    except (OSError, json.JSONDecodeError):
        return None
