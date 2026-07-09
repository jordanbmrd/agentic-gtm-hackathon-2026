"""Brick 5 — Claude: the cognitive brain orchestrating every decision.

The agent runs TWO go-to-market motions, selected by `mode`:
  • "partnerships" — strategic-partnership prospecting (ecosystems, incubators…).
  • "outbound"     — direct outbound sales (accounts that could buy the product).

Every cognitive step is parametrized by the mode: the doctrine, the decision-maker
we target, the landing page framing, the voice pitch and the email ask all change,
while the pipeline shape stays identical.

Cognitive steps, each returning a validated Pydantic structure:
  1. find_leads        — scores a Sillage feed OR web-researches warm leads
  2. identify_decider  — web-searches the right decision-maker at the account
  3. write_gamma_brief — drafts the landing page brief (co-branded vs value page)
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
    ChurnTriage,
    Company,
    DeciderIdentity,
    EmailDraft,
    EnrichedContact,
    GammaBrief,
    LeadList,
    MarketMap,
    Mode,
    ScoredSignal,
    VoiceScript,
)

T = TypeVar("T", bound=BaseModel)

DOCTRINE_PARTNERSHIPS = """Doctrine — STRATEGIC PARTNERSHIPS:
- We NEVER prospect cold. Every action starts from a detected intent signal.
- Signal priority (highest first):
  1. Champion & people moves — a contact taking a decision-making role, a past
     champion joining a new company, leadership changes (warm re-engagement,
     often with an "act before day X" window).
  2. Company news — a strategic launch/announcement at a target account.
  3. Competitor activity — the account engaging with a competitor (counter-pitch).
  4. Social & intent signals — keyword mentions, publicly expressed pain points.
- The goal of outreach is a strategic PARTNERSHIP conversation, not a sale:
  co-marketing, ecosystem programs, integrations, joint go-to-market.
- Target accounts are ecosystems, incubators, accelerators, platforms and communities
  whose members/customers we want to reach — not end buyers of a product.
- Be concrete and specific: always tie the message to the exact signal detected.
- Write everything in ENGLISH, regardless of the account's country."""

DOCTRINE_OUTBOUND = """Doctrine — OUTBOUND SALES:
- We NEVER prospect cold. Every action starts from a detected BUYING signal — a
  concrete trigger that means the account likely needs what we sell RIGHT NOW.
- Signal priority (highest first):
  1. Budget & buying triggers — fresh funding to deploy, a new budget owner hired,
     a mandate/OKR that maps directly onto our product.
  2. Hiring & tech signals — the account hiring for the exact problem we solve, or
     adopting/replacing tooling adjacent to our category.
  3. Company news — a launch, expansion or initiative that creates demand for us.
  4. Pain & intent signals — publicly expressed pain points, keyword mentions,
     engagement with competitors we can displace.
- The goal of outreach is a QUALIFIED SALES conversation: a short discovery/demo
  call. We sell a product to an economic buyer / champion, not a partnership.
- Target accounts are companies that fit our Ideal Customer Profile and would
  deploy/buy the product themselves.
- Lead with the prospect's outcome and ROI, grounded in the exact signal detected.
- Write everything in ENGLISH, regardless of the account's country."""


def _doctrine(mode: Mode) -> str:
    return DOCTRINE_OUTBOUND if mode == "outbound" else DOCTRINE_PARTNERSHIPS


def _switch_note(signal: ScoredSignal) -> str:
    """Extra prompt context when the target is a competitor's client to win over."""
    if signal.source == "client_concurrent" and signal.competitor:
        return (
            f"\nThey are currently a client of {signal.competitor} — position us as the "
            "better switch without trashing the incumbent; lead with what they gain."
        )
    return ""


def _system(company: Company, mode: Mode) -> str:
    site = f" ({company.website})" if company.website else ""
    if mode == "outbound":
        motion = "outbound sales prospecting"
        what = f"\nWhat we sell: {company.product}" if company.product else ""
        who = f"\nIdeal customer profile: {company.icp}" if company.icp else ""
        if company.geography:
            who += f"\nTarget geography: {company.geography}"
        if company.differentiators:
            who += f"\nWhat sets us apart: {company.differentiators}"
    else:
        motion = "strategic-partnership prospecting"
        what = f"\nWhat we offer partners: {company.offer}" if company.offer else ""
        who = f"\nIdeal partner profile: {company.target}" if company.target else ""
    return (
        "You are the cognitive engine of an autonomous GTM agent competing in the "
        f"Agentic GTM Hackathon (Track 1 — Acquisition). You run {motion} "
        f"for {company.name}{site}.\n\n"
        f"About the company you represent:\n{company.description}{what}{who}\n\n"
        f"{_doctrine(mode)}"
    )


class Brain:
    def __init__(self) -> None:
        # A generous timeout (30 min) lets non-streaming structured-output calls
        # use a large max_tokens budget: the SDK otherwise refuses non-streaming
        # requests it estimates could exceed 10 minutes (max_tokens > ~21k).
        self._client = anthropic.AsyncAnthropic(timeout=1800.0)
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

    async def _web_research(
        self, system: str, content: str, max_uses: int, max_tokens: int = 16000
    ) -> str:
        """Run a web-search research turn and return the model's text notes.

        Streaming is used because the SDK requires it for requests that may run
        longer than 10 minutes (adaptive thinking + several web searches). We also
        follow `pause_turn` continuations until the model finishes its turn.
        """
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": max_uses}]
        parts: list[str] = []
        for _ in range(6):  # bound the pause_turn continuation loop
            async with self._client.messages.stream(
                model=self._model,
                max_tokens=max_tokens,
                thinking={"type": "adaptive"},
                system=system,
                tools=tools,
                messages=messages,
            ) as stream:
                final = await stream.get_final_message()
            parts += [b.text for b in final.content if b.type == "text"]
            if final.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": final.content})
                continue
            break
        return "\n".join(parts)

    # ----------------------------------------------------- retention (churn)
    async def assess_churn(
        self, company: Company, raw_signals: list[dict[str, Any]]
    ) -> ChurnTriage:
        """Triage the Sillage feed for CHURN risk on existing customers.

        Returns only genuine at-risk accounts (empty when the feed is prospecting
        noise), each with a risk level, the signal behind it, and a save action.
        """
        system = (
            "You are the cognitive engine of an autonomous CUSTOMER RETENTION agent "
            f"for {company.name}. This is a THIRD GTM motion — churn defense — distinct "
            "from outbound sales and partnerships. Your job: find which EXISTING "
            "CUSTOMERS are at risk of leaving, based on the Sillage detection feed, and "
            "recommend a concrete save action for each.\n\n"
            f"About the company:\n{company.description}\n\n"
            "Churn-risk doctrine — classify each signal's `signal_type` BY MEANING "
            "(values are camelCase, e.g. `newJob`, `keywordDetection`):\n"
            "- HIGH: a customer contact changed jobs / left (new_job), or a competitor "
            "engagement (a customer liking/commenting competitor content) — losing a "
            "champion or evaluating alternatives.\n"
            "- MEDIUM: internal promotion/role change (recently_promoted); hiring/reorg "
            "at the customer (job_posting*) — budget or champion may reset.\n"
            "- LOW / NOISE: keyword-detection prospecting matches (keywordDetection) and "
            "positive engagement. These are NOT churn signals unless the excerpt itself "
            "shows dissatisfaction or intent to switch — do NOT report them as risk.\n\n"
            "Rules: use ONLY the data in the feed — never invent accounts, contacts, or "
            "dates. Read each signal's data/author/excerpt to judge relevance. Score 0-100 "
            "(high risk = high number). Return an EMPTY list if nothing is a genuine churn "
            "risk. Rank highest risk first. Write in English."
        )
        prompt = (
            "Here is the raw Sillage detection feed (JSON). Triage it for churn risk on "
            "existing customers and return the at-risk accounts as structured data.\n\n"
            f"```json\n{json.dumps(raw_signals, ensure_ascii=False, default=str)[:150000]}\n```"
        )
        return await self._parse(system, prompt, ChurnTriage, max_tokens=16000)

    # -------------------------------------------------------- 1. warm leads
    async def find_leads(
        self, company: Company, mode: Mode, raw_signals: list[dict[str, Any]], n: int = 5
    ) -> list[ScoredSignal]:
        """Score the Sillage feed if we have one; otherwise research warm leads on the web."""
        if raw_signals:
            return await self._score_feed(company, mode, raw_signals, n)
        return await self._research_leads(company, mode, n)

    async def _score_feed(
        self, company: Company, mode: Mode, raw_signals: list[dict[str, Any]], n: int
    ) -> list[ScoredSignal]:
        play = "strategic-partnership" if mode == "partnerships" else "qualified-sales"
        prompt = (
            "Here is the raw Sillage detection feed (JSON). Analyze every signal, apply the "
            f"signal-priority doctrine, and return the top {n} most actionable warm leads for a "
            f"{play} play, highest score first. Extract each account's name and "
            "domain from the payload when present. In `partnership_angle`, state the precise "
            f"{'reason this opens a partnership' if mode == 'partnerships' else 'reason this account would buy from us now'}.\n\n"
            f"```json\n{json.dumps(raw_signals, ensure_ascii=False, default=str)[:150000]}\n```"
        )
        return (await self._parse(_system(company, mode), prompt, LeadList, max_tokens=20000)).leads[:n]

    async def _research_leads(self, company: Company, mode: Mode, n: int) -> list[ScoredSignal]:
        """No live feed: use web search to surface real accounts with a recent trigger event."""
        if mode == "outbound":
            ask = (
                f"Find {n} strong OUTBOUND SALES leads for {company.name} right now — real "
                "companies that fit our Ideal Customer Profile AND show a concrete BUYING signal "
                "(recent funding to deploy, hiring for the exact problem we solve, adopting/"
                "replacing adjacent tooling, a launch or mandate that creates demand for our "
                "product). Use web search to ground each lead in a real, recent event. For each, "
                "note the company name, its domain, the signal type, what happened, and why they "
                "would buy from us now."
            )
            extract_note = "why the account would buy from us now"
        else:
            ask = (
                f"Find {n} strong WARM LEADS for {company.name} right now — real organizations "
                "that fit our ideal partner profile AND have a recent, concrete intent signal "
                "(a leadership change, a strategic launch/announcement, a new program, funding, "
                "or public activity that opens a partnership conversation). Use web search to "
                "ground each lead in a real, recent event. For each, note the company name, its "
                "domain, the signal type, what happened, and why it opens a partnership with us."
            )
            extract_note = "why it opens a partnership with us"
        notes = await self._web_research(_system(company, mode), ask, max_uses=5, max_tokens=20000)
        prompt = (
            f"From these research notes, extract the top {n} warm leads as structured data, highest "
            f"actionability score first. Each lead must have a concrete signal grounded in the notes, "
            f"and `partnership_angle` must state {extract_note}.\n\n{notes}"
        )
        return (await self._parse(_system(company, mode), prompt, LeadList, max_tokens=20000)).leads[:n]

    # --------------------------------------------------- 1b. market discovery
    async def discover_market(
        self, company: Company, depth: str = "quick", exclude: Optional[list[str]] = None
    ) -> MarketMap:
        """Outbound layer 1: web-research the market → competitors + tagged targets.

        depth="quick": up to 4 searches, ~8-12 targets.
        depth="deep":  up to 10 searches, 15-25 targets, excluding already-found names.
        """
        deep = depth == "deep"
        max_uses = 10 if deep else 4
        n_targets = "15 to 25" if deep else "8 to 12"
        exclude = exclude or []
        exclusion = (
            "\n\nAlready-found accounts — DO NOT return any of these again, find NEW ones:\n- "
            + "\n- ".join(exclude[:200])
            if exclude
            else ""
        )
        content = (
            f"Map the market for {company.name} so we can go sell. Use web search "
            f"(at most {max_uses} searches) to ground everything in real, current facts.\n\n"
            "Deliver two things:\n"
            "1. COMPETITORS — the main companies selling something similar to our product. "
            "For each: name, website, one-line positioning, and any NAMED clients you can "
            "find (companies publicly known to use them).\n"
            f"2. TARGETS — {n_targets} real accounts we should prospect, of two kinds:\n"
            "   • prospect_direct: NEW companies that fit our Ideal Customer Profile.\n"
            "   • client_concurrent: current clients of the competitors above that we could "
            "win by switching them to us (note which competitor).\n"
            "CRITICAL: only NET-NEW prospects. Exclude any company that is already OUR customer "
            "(our own existing/known/reference clients, case studies, or announced users). "
            "If web search shows an account already uses our product, do NOT list it — every "
            "target must be an account we do not sell to yet.\n"
            "For every target give the company name, website/domain, and a concrete reason "
            "to go after them now, grounded in something real you found."
            f"{exclusion}"
        )
        notes = await self._web_research(
            _system(company, "outbound"), content, max_uses=max_uses, max_tokens=24000
        )
        prompt = (
            "From these research notes, produce the structured market map. For each target set "
            "`source` to 'prospect_direct' or 'client_concurrent' (and `competitor` to the competitor "
            "name when it's a competitor's client), `summary` to the reason to target them, and "
            "`partnership_angle` to the concrete reason they would buy from us now. Score each target "
            "by how actionable it is (client_concurrent with a clear switching reason ranks high). "
            "Drop any account that the notes indicate is already our own customer — keep only "
            "net-new prospects.\n\n"
            f"{notes}"
        )
        return await self._parse(_system(company, "outbound"), prompt, MarketMap, max_tokens=24000)

    # ---------------------------------------------------------- 2. FullEnrich
    async def identify_decider(
        self, company: Company, mode: Mode, signal: ScoredSignal
    ) -> DeciderIdentity:
        """Web research + structured extraction of the best decision-maker to call."""
        if mode == "outbound":
            role_hint = (
                "the economic buyer or internal champion for what we sell — the leader who owns "
                "the budget and the problem (e.g. VP/Head of the relevant function, CTO, Head of "
                "AI/Data/Engineering, Head of Growth), matching our product and ICP"
            )
            goal = "open a qualified sales conversation"
        else:
            role_hint = (
                "the partnerships decision-maker (Head of Partnerships, Director of Programs, "
                "VP Ecosystem, Managing Director…)"
            )
            goal = "open a strategic-partnership conversation"
        content = (
            f"Target account: {signal.company_name} ({signal.company_domain or 'domain unknown'}).\n"
            f"Signal: {signal.summary}\n\n"
            f"Find the ONE person we should call to {goal}: {role_hint}. "
            "Use web search. Return their full name, exact current job title, "
            "LinkedIn URL if findable, and cite your source."
        )
        notes = await self._web_research(_system(company, mode), content, max_uses=4, max_tokens=16000)
        prompt = (
            "From these research notes, extract the single best decision-maker "
            f"to contact at {signal.company_name}:\n\n{notes}"
        )
        return await self._parse(_system(company, mode), prompt, DeciderIdentity)

    # --------------------------------------------------------------- 3. Gamma
    async def write_gamma_brief(
        self, company: Company, mode: Mode, signal: ScoredSignal, contact: Optional[EnrichedContact]
    ) -> GammaBrief:
        who = f"{contact.first_name} {contact.last_name}, {contact.job_title}" if contact else "the leadership team"
        switch = _switch_note(signal)
        if mode == "outbound":
            prompt = (
                f"Write the content brief for a tailored VALUE landing page for the account "
                f"'{signal.company_name}', to be generated by Gamma (format: webpage, ~6 cards). "
                f"This is a sales page from {company.name} showing this specific prospect why our "
                f"product is the answer to their moment. Give it a title like "
                f"'{company.name} for {signal.company_name}'. Write the page in ENGLISH.\n\n"
                f"Buying signal: {signal.summary}\n"
                f"Why they'd buy: {signal.partnership_angle}{switch}\n"
                f"Primary reader: {who}\n\n"
                "Requirements for input_text (markdown, use '---' between cards):\n"
                "1. Hero: outcome-led headline naming the prospect and their moment\n"
                "2. Why now — the buying signal as the opening\n"
                "3. The problem we solve for THEM, framed in their words\n"
                "4. Our solution + the concrete ROI/outcome they get\n"
                "5. Proof / credibility (customers, numbers, relevant use case)\n"
                "6. Call to action: book a 20-min demo / discovery call"
            )
        else:
            prompt = (
                f"Write the content brief for a co-branded landing page "
                f"'{company.name} x {signal.company_name}', to be generated by Gamma "
                f"(format: webpage, ~6 cards). Give it that co-branded title. "
                f"Write the page in ENGLISH.\n\n"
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
        return await self._parse(_system(company, mode), prompt, GammaBrief)

    # ------------------------------------------------------------- 4. Gradium
    async def write_voice_script(
        self,
        company: Company,
        mode: Mode,
        signal: ScoredSignal,
        contact: Optional[EnrichedContact],
        landing_page_url: Optional[str],
    ) -> VoiceScript:
        name = contact.first_name if contact else "there"
        role = contact.job_title if contact else "decision maker"
        if mode == "outbound":
            frame = (
                f"Write the spoken phone pitch the voice agent delivers to {name} ({role}) at "
                f"{signal.company_name}, on behalf of {company.name}. This is an OUTBOUND SALES call.\n\n"
                f"Buying signal: {signal.summary}\n"
                f"Why they'd buy: {signal.partnership_angle}{_switch_note(signal)}\n"
            )
            ask = "Exactly one ask at the end: a quick 20-minute demo / discovery call."
        else:
            frame = (
                f"Write the spoken phone pitch the voice agent delivers to {name} ({role}) at "
                f"{signal.company_name}, on behalf of {company.name}.\n\n"
                f"Trigger signal: {signal.summary}\n"
                f"Partnership angle: {signal.partnership_angle}\n"
            )
            ask = "Exactly one ask at the end: a quick partnership call."
        prompt = (
            f"{frame}"
            f"Landing page to mention: {landing_page_url or '(link sent by email right after the call)'}\n\n"
            "Rules — this must be SHORT, IMPACTFUL and CONCISE:\n"
            "- English, natural spoken rhythm.\n"
            "- 25 to 40 seconds spoken (roughly 70-110 words). No filler, no throat-clearing.\n"
            "- First sentence lands the signal AND who's calling — earn attention in one line.\n"
            "- One idea per sentence. Short sentences. Confident, warm, human — zero corporate jargon.\n"
            "- Plain prose only: no markdown, no bullet points, no stage directions.\n"
            "- Numbers, URLs and acronyms written the way they should be PRONOUNCED.\n"
            f"- {ask}\n"
            "- voicemail_variant: ~12 seconds, one hook + callback ask."
        )
        return await self._parse(_system(company, mode), prompt, VoiceScript)

    # --------------------------------------------------------------- 5. Email
    async def write_email(
        self,
        company: Company,
        mode: Mode,
        signal: ScoredSignal,
        contact: Optional[EnrichedContact],
        landing_page_url: Optional[str],
    ) -> EmailDraft:
        name = contact.first_name if contact else "there"
        role = contact.job_title if contact else "decision maker"
        sign = f" Sign off from {company.contact_email}." if company.contact_email else ""
        if mode == "outbound":
            frame = (
                f"Write the outbound sales email from {company.name} to {name} ({role}) at "
                f"{signal.company_name}.\n\n"
                f"Buying signal: {signal.summary}\n"
                f"Why they'd buy: {signal.partnership_angle}{_switch_note(signal)}\n"
            )
            rules = (
                "- Open on the signal (why now for them), state the outcome/ROI in one line, "
                f"point to the value page, and end with a soft ask for a 20-minute demo.{sign}"
            )
        else:
            frame = (
                f"Write the outreach email from {company.name} to {name} ({role}) at "
                f"{signal.company_name}.\n\n"
                f"Trigger signal: {signal.summary}\n"
                f"Partnership angle: {signal.partnership_angle}\n"
            )
            rules = (
                "- Open on the signal (why now), state the partnership value in one line, "
                "point to the landing page, and end with a soft ask for a 30-minute call."
            )
        prompt = (
            f"{frame}"
            f"Landing page to link: {landing_page_url or '(landing page link)'}\n\n"
            "Rules:\n"
            "- English. Short: 90-130 words. Skimmable, warm, specific.\n"
            "- Subject line references the signal, no clickbait.\n"
            f"{rules}\n"
            "- Body is plain text (no markdown). Sign off as the team at the company."
        )
        return await self._parse(_system(company, mode), prompt, EmailDraft)
