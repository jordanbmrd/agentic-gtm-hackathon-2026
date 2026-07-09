"""Brick 4 — Gradium: ultra-realistic TTS for the voice pitch.

API (docs.gradium.ai):
  - GET  https://api.gradium.ai/api/voices/?include_catalog=true
    -> [{uid, name, language, ...}]
  - POST https://api.gradium.ai/api/post/speech/tts
    body: {text, voice_id, output_format, only_audio: true} -> raw audio bytes
  Telephony note: output_format supports ulaw_8000 / pcm_8000 — plug straight
  into Twilio <Play>/Media Streams or the LiveKit Gradium plugin for real calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import httpx

from .. import credits
from ..config import settings


class GradiumClient:
    def __init__(self, http: httpx.AsyncClient):
        self._http = http
        # Docs show x-api-key on TTS and Bearer on voices — send both, harmless.
        self._headers = {
            "x-api-key": settings.gradium_api_key,
            "Authorization": f"Bearer {settings.gradium_api_key}",
        }
        self._base = settings.gradium_base_url

    async def list_voices(self) -> list[dict[str, Any]]:
        r = await self._http.get(
            f"{self._base}/voices/", params={"include_catalog": "true", "limit": 100}, headers=self._headers
        )
        r.raise_for_status()
        body = r.json()
        return body if isinstance(body, list) else body.get("data", [])

    async def pick_voice(self, language: str) -> Optional[str]:
        """Env override first, else first catalog voice matching the script language."""
        if settings.gradium_voice_id:
            return settings.gradium_voice_id
        voices = await self.list_voices()
        lang = language.lower()[:2]
        for v in voices:
            if (v.get("language") or "").lower().startswith(lang):
                return v.get("uid")
        return voices[0].get("uid") if voices else None

    async def synthesize(self, text: str, voice_id: str, out_path: Path, output_format: str = "wav") -> Path:
        credits.spend("gradium", settings.gradium_cap)  # kill switch — see agent/credits.py
        r = await self._http.post(
            f"{self._base}/post/speech/tts",
            json={
                "text": text,
                "voice_id": voice_id,
                "output_format": output_format,
                "only_audio": True,
            },
            headers=self._headers,
            timeout=120,
        )
        r.raise_for_status()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(r.content)
        return out_path
