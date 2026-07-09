"""Brick 3 — Gamma: generates the co-branded landing page.

API (developers.gamma.app):
  - POST https://public-api.gamma.app/v1.0/generations   (X-API-KEY header)
    body: {inputText, textMode, format, numCards, additionalInstructions, textOptions, ...}
    -> {generationId}
  - GET  https://public-api.gamma.app/v1.0/generations/{generationId}
    -> {status, gammaUrl}
"""

from __future__ import annotations

import asyncio

import httpx

from .. import credits
from ..config import settings
from ..models import GammaBrief, LandingPage


class GammaClient:
    def __init__(self, http: httpx.AsyncClient):
        self._http = http
        self._headers = {"X-API-KEY": settings.gamma_api_key, "Content-Type": "application/json"}
        self._base = settings.gamma_base_url

    async def generate_landing_page(self, brief: GammaBrief, timeout_s: int = 300) -> LandingPage:
        credits.spend("gamma", settings.gamma_cap)  # kill switch — see agent/credits.py
        payload = {
            "inputText": brief.input_text,
            "textMode": "generate",
            "format": "webpage",
            "numCards": 6,
            "cardSplit": "auto",
            # public view link — required for the in-app iframe preview (and for the
            # prospect to open the page at all)
            "sharingOptions": {"externalAccess": "view"},
            "additionalInstructions": brief.additional_instructions[:5000],
            "textOptions": {
                "amount": "medium",
                "tone": brief.tone,
                "audience": brief.audience,
                "language": brief.language,
            },
        }
        r = await self._http.post(f"{self._base}/generations", json=payload, headers=self._headers)
        r.raise_for_status()
        generation_id = r.json().get("generationId") or r.json().get("id")
        page = LandingPage(generation_id=generation_id)

        deadline = asyncio.get_event_loop().time() + timeout_s
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(5)
            s = await self._http.get(f"{self._base}/generations/{generation_id}", headers=self._headers)
            s.raise_for_status()
            body = s.json()
            page.status = body.get("status", "pending")
            if page.status == "completed":
                page.url = body.get("gammaUrl") or body.get("url")
                return page
            if page.status == "failed":
                return page
        page.status = "timeout"
        return page
