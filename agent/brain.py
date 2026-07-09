"""Brick 5 — Claude: the cognitive brain orchestrating every decision.

Cognitive steps, each returning a validated Pydantic structure:
  1. find_leads        — scores a Sillage feed OR web-researches warm leads
  2. identify_decider  — web-searches the right decision-maker at the account
  3. write_gamma_brief — drafts the co-branded landing page brief
  4. write_voice_script— writes a short, punchy spoken pitch
  5. write_email       — drafts the outreach email carrying the landing page

Everything is written in English and is grounded in the user's own company,
which is passed in at runtime (no hardcoded brand).
"""

from __future__ import annotations

import json
from typing import Any, Optional, Type, TypeVar

import anthropic
from pydantic import BaseModel

from .config import settings
from .models import (
    Company,
    DeciderIdentity,
    EmailDraft,
    EnrichedContact,
    GammaBrief,
    LeadList,
    ScoredSignal,
    VoiceScript,
)

T = TypeVar("T", bound=BaseModel)

DOCTRINE = """Doctrine:
- We NEVER prospect cold. Every action starts from a detected intent signal.
- Signal priority (highest first):
  1. Champion & people moves — a contact taking a decision-making role, a past
     champion joining a new company, leadership changes (warm re-engagement,
     often with an "act before day X" window).
  2. Company news — a strategic launch/announcement at a target account.
  3. Competitor activity — the account engaging with a competitor (counter-pitch).
  4. Social & intent signals — keyword mentions, publicly expressed pain points.
- The goal of outreach is a strategic PARTNERSHIP conversation, not a sale.
- Be concrete and specific: always tie the message to the exact signal detected.
- Write everything in ENGLISH, regardless of the account's country."""


def _system(company: Company) -> str:
    offer = f"\nWhat we offer partners: {company.offer}" if company.offer else ""
    target = f"\nIdeal partner profile: {company.target}" if company.target else ""
    site = f" ({company.website})" if company.website else ""
    return (
        "You are the cognitive engine of an autonomous GTM agent competing in the "
        "Agentic GTM Hackathon (Track 1 — Acquisition). You run strategic-partnership "
        f"prospecting for {company.name}{site}.\n\n"
        f"About the company you represent:\n{company.description}{offer}{target}\n\n"
        f"{DOCTRINE}"
    )


class Brain:
    def __init__(self) -> None:
        self._client = anthropic.AsyncAnthropic()
        self._model = settings.claude_model

    # ---------------------------------------------------------------- helpers
    async def _parse(self, system: str, prompt: str, schema: Type[T], max_tokens: int = 16000) -> T:
        response = await self._client.messages.parse(
            model=self._model,
            max_tokens=max_tokens,
            thinking={"type": "adaptive"},
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_format=schema,
        )
        return response.parsed_output

    # -------------------------------------------------------- 1. warm leads
    async def find_leads(
        self, company: Company, raw_signals: list[dict[str, Any]], n: int = 5
    ) -> list[ScoredSignal]:
        """Score the Sillage feed if we have one; otherwise research warm leads on the web."""
        if raw_signals:
            return await self._score_feed(company, raw_signals, n)
        return await self._research_leads(company, n)

    async def _score_feed(
        self, company: Company, raw_signals: list[dict[str, Any]], n: int
    ) -> list[ScoredSignal]:
        prompt = (
            "Here is the raw Sillage detection feed (JSON). Analyze every signal, apply the "
            f"signal-priority doctrine, and return the top {n} most actionable warm leads for a "
            "strategic-partnership play, highest score first. Extract each account's name and "
            "domain from the payload when present.\n\n"
            f"```json\n{json.dumps(raw_signals, ensure_ascii=False, default=str)[:150000]}\n```"
        )
        return (await self._parse(_system(company), prompt, LeadList, max_tokens=20000)).leads[:n]

    async def _research_leads(self, company: Company, n: int) -> list[ScoredSignal]:
        """No live feed: use web search to surface real accounts with a recent trigger event."""
        research = await self._client.messages.create(
            model=self._model,
            max_tokens=20000,
            thinking={"type": "adaptive"},
            system=_system(company),
            tools=[{"type": "web_search_20260209", "name": "web_search"}],
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Find {n} strong WARM LEADS for {company.name} right now — real organizations "
                        "that fit our ideal partner profile AND have a recent, concrete intent signal "
                        "(a leadership change, a strategic launch/announcement, a new program, funding, "
                        "or public activity that opens a partnership conversation). Use web search to "
                        "ground each lead in a real, recent event. For each, note the company name, its "
                        "domain, the signal type, what happened, and why it opens a partnership with us."
                    ),
                }
            ],
        )
        notes = "\n".join(b.text for b in research.content if b.type == "text")
        prompt = (
            f"From these research notes, extract the top {n} warm leads as structured data, highest "
            "actionability score first. Each lead must have a concrete signal grounded in the notes.\n\n"
            f"{notes}"
        )
        return (await self._parse(_system(company), prompt, LeadList, max_tokens=20000)).leads[:n]

    # ---------------------------------------------------------- 2. FullEnrich
    async def identify_decider(self, company: Company, signal: ScoredSignal) -> DeciderIdentity:
        """Web research + structured extraction of the best decision-maker to call."""
        research = await self._client.messages.create(
            model=self._model,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            system=_system(company),
            tools=[{"type": "web_search_20260209", "name": "web_search"}],
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Target account: {signal.company_name} ({signal.company_domain or 'domain unknown'}).\n"
                        f"Signal: {signal.summary}\n\n"
                        "Find the ONE person we should call to open a strategic-partnership "
                        "conversation (Head of Partnerships, Director of Programs, VP Ecosystem, "
                        "Managing Director…). Use web search. Return their full name, exact current "
                        "job title, LinkedIn URL if findable, and cite your source."
                    ),
                }
            ],
        )
        notes = "\n".join(b.text for b in research.content if b.type == "text")
        prompt = (
            "From these research notes, extract the single best decision-maker "
            f"to contact at {signal.company_name}:\n\n{notes}"
        )
        return await self._parse(_system(company), prompt, DeciderIdentity)

    # --------------------------------------------------------------- 3. Gamma
    async def write_gamma_brief(
        self, company: Company, signal: ScoredSignal, contact: Optional[EnrichedContact]
    ) -> GammaBrief:
        who = f"{contact.first_name} {contact.last_name}, {contact.job_title}" if contact else "the leadership team"
        prompt = (
            f"Write the content brief for a co-branded landing page "
            f"'{company.name} x {signal.company_name}', to be generated by Gamma "
            f"(format: webpage, ~6 cards). Write the page in ENGLISH.\n\n"
            f"Trigger signal: {signal.summary}\n"
            f"Partnership angle: {signal.partnership_angle}\n"
            f"Primary reader: {who}\n\n"
            "Requirements for input_text (markdown, use '---' between cards):\n"
            "1. Hero: co-branded headline referencing the signal explicitly\n"
            "2. Why now — the signal as the opening\n"
            "3. Tailored value proposition (what the partnership concretely delivers)\n"
            "4. Proof / credibility of the brand\n"
            "5. A concrete 3-step partnership roadmap\n"
            "6. Call to action: book a 30-min partnership call"
        )
        return await self._parse(_system(company), prompt, GammaBrief)

    # ------------------------------------------------------------- 4. Gradium
    async def write_voice_script(
        self,
        company: Company,
        signal: ScoredSignal,
        contact: Optional[EnrichedContact],
        landing_page_url: Optional[str],
    ) -> VoiceScript:
        name = contact.first_name if contact else "there"
        prompt = (
            f"Write the spoken phone pitch the voice agent delivers to {name} "
            f"({contact.job_title if contact else 'decision maker'}) at {signal.company_name}, "
            f"on behalf of {company.name}.\n\n"
            f"Trigger signal: {signal.summary}\n"
            f"Partnership angle: {signal.partnership_angle}\n"
            f"Landing page to mention: {landing_page_url or '(link sent by email right after the call)'}\n\n"
            "Rules — this must be SHORT, IMPACTFUL and CONCISE:\n"
            "- English, natural spoken rhythm.\n"
            "- 25 to 40 seconds spoken (roughly 70-110 words). No filler, no throat-clearing.\n"
            "- First sentence lands the signal AND who's calling — earn attention in one line.\n"
            "- One idea per sentence. Short sentences. Confident, warm, human — zero corporate jargon.\n"
            "- Plain prose only: no markdown, no bullet points, no stage directions.\n"
            "- Numbers, URLs and acronyms written the way they should be PRONOUNCED.\n"
            "- Exactly one ask at the end: a quick partnership call.\n"
            "- voicemail_variant: ~12 seconds, one hook + callback ask."
        )
        return await self._parse(_system(company), prompt, VoiceScript)

    # --------------------------------------------------------------- 5. Email
    async def write_email(
        self,
        company: Company,
        signal: ScoredSignal,
        contact: Optional[EnrichedContact],
        landing_page_url: Optional[str],
    ) -> EmailDraft:
        name = contact.first_name if contact else "there"
        prompt = (
            f"Write the outreach email from {company.name} to {name} "
            f"({contact.job_title if contact else 'decision maker'}) at {signal.company_name}.\n\n"
            f"Trigger signal: {signal.summary}\n"
            f"Partnership angle: {signal.partnership_angle}\n"
            f"Landing page to link: {landing_page_url or '(landing page link)'}\n\n"
            "Rules:\n"
            "- English. Short: 90-130 words. Skimmable, warm, specific.\n"
            "- Subject line references the signal, no clickbait.\n"
            "- Open on the signal (why now), state the partnership value in one line, "
            "point to the landing page, and end with a soft ask for a 30-minute call.\n"
            "- Body is plain text (no markdown). Sign off as the team at the company."
        )
        return await self._parse(_system(company), prompt, EmailDraft)
