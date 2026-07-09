"""Brick 2 — FullEnrich: waterfall enrichment (email + phone first).

API (docs.fullenrich.com v2):
  - POST https://app.fullenrich.com/api/v2/contact/enrich/bulk  -> {enrichment_id}
  - GET  https://app.fullenrich.com/api/v2/contact/enrich/bulk/{id}
    -> {status: CREATED|IN_PROGRESS|FINISHED|..., data: [{contact_info: {...}}]}
  - Auth: Authorization: Bearer <key>
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

import httpx

from .. import credits
from ..config import settings
from ..models import DeciderIdentity, EnrichedContact


class FullEnrichClient:
    def __init__(self, http: httpx.AsyncClient):
        self._http = http
        self._headers = {"Authorization": f"Bearer {settings.fullenrich_api_key}"}
        self._base = settings.fullenrich_base_url

    async def enrich_decider(
        self,
        decider: DeciderIdentity,
        company_name: str,
        company_domain: Optional[str],
        timeout_s: int = 180,
    ) -> EnrichedContact:
        """Enrich one decision-maker. Phone number is the top priority, then work email."""
        return (await self.enrich_committee([decider], company_name, company_domain, timeout_s))[0]

    async def enrich_committee(
        self,
        deciders: list[DeciderIdentity],
        company_name: str,
        company_domain: Optional[str],
        timeout_s: int = 180,
    ) -> list[EnrichedContact]:
        """Waterfall-enrich the whole buying committee in ONE bulk call.

        Rows come back in submission order; each is mapped onto its decider so the
        committee keeps its roles (economic buyer, champion…) after enrichment.
        """
        credits.spend("fullenrich", settings.fullenrich_cap)  # kill switch — see agent/credits.py
        payload: dict[str, Any] = {
            "name": f"gtm-agent {company_name}",
            "data": [
                {
                    "first_name": d.first_name,
                    "last_name": d.last_name,
                    "company_name": company_name,
                    **({"domain": company_domain} if company_domain else {}),
                    **({"linkedin_url": d.linkedin_url} if d.linkedin_url else {}),
                    "enrich_fields": ["contact.phones", "contact.work_emails"],
                }
                for d in deciders
            ],
        }
        r = await self._http.post(f"{self._base}/contact/enrich/bulk", json=payload, headers=self._headers)
        r.raise_for_status()
        enrichment_id = r.json()["enrichment_id"]

        result = await self._poll(enrichment_id, timeout_s)
        rows = result.get("data") or []
        return [
            self._to_contact(d, {"status": result.get("status"), "data": [rows[i]] if i < len(rows) else []})
            for i, d in enumerate(deciders)
        ]

    async def _poll(self, enrichment_id: str, timeout_s: int) -> dict[str, Any]:
        deadline = asyncio.get_event_loop().time() + timeout_s
        delay = 5.0
        while asyncio.get_event_loop().time() < deadline:
            r = await self._http.get(f"{self._base}/contact/enrich/bulk/{enrichment_id}", headers=self._headers)
            r.raise_for_status()
            body = r.json()
            if body.get("status") in ("FINISHED", "CANCELED", "CREDITS_INSUFFICIENT", "RATE_LIMIT"):
                return body
            await asyncio.sleep(delay)
            delay = min(delay * 1.4, 15)
        return {"status": "TIMEOUT", "data": []}

    @staticmethod
    def _to_contact(decider: DeciderIdentity, body: dict[str, Any]) -> EnrichedContact:
        contact = EnrichedContact(
            first_name=decider.first_name,
            last_name=decider.last_name,
            job_title=decider.job_title,
            linkedin_url=decider.linkedin_url,
            role_in_deal=decider.role_in_deal,
        )
        rows = body.get("data") or []
        if not rows:
            return contact
        info = rows[0].get("contact_info") or {}

        phone = info.get("most_probable_phone") or {}
        if phone.get("number"):
            contact.phone = phone["number"]
            contact.phone_region = phone.get("region")
        elif info.get("phones"):
            contact.phone = info["phones"][0].get("number")
            contact.phone_region = info["phones"][0].get("region")

        email = info.get("most_probable_work_email") or {}
        if email.get("email"):
            contact.email = email["email"]
            contact.email_status = email.get("status")
        elif info.get("work_emails"):
            contact.email = info["work_emails"][0].get("email")
            contact.email_status = info["work_emails"][0].get("status")
        return contact
