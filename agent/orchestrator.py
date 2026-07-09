"""The orchestrator — turns the user's company into warm leads, then turns one
lead into a full multimodal campaign.

    find_leads:     Company ──► Sillage feed (or web research) ──► Claude ──► [warm leads]
    build_campaign: lead ──► Claude(decider) ──► FullEnrich ──► Gamma ──► Gradium ──► Email

Design choices:
- Fail soft: a missing brick degrades the campaign, it never crashes the build.
- A progress callback lets the web server stream each phase live.
- Everything is grounded in the Company passed in — no hardcoded brand.
"""

from __future__ import annotations

import asyncio
import hashlib
import platform
import re
import subprocess
from typing import Any, Callable, Optional

import httpx
from rich.console import Console

from .brain import Brain, EventSink
from .models import Campaign, Company, EmailDraft, EnrichedContact, MarketMap, Mode, ScoredSignal
from .services.fullenrich import FullEnrichClient
from .services.gamma import GammaClient
from .services.gradium import GradiumClient
from .services.sillage import SillageClient

console = Console()

Progress = Callable[[str, Campaign], None]


class Orchestrator:
    def __init__(self, http: httpx.AsyncClient, out_dir, on_event: Optional[EventSink] = None):
        self.http = http
        self.out_dir = out_dir
        self.on_event = on_event
        self.brain = Brain(on_event=on_event)
        self.sillage = SillageClient(http)
        self.fullenrich = FullEnrichClient(http)
        self.gamma = GammaClient(http)
        self.gradium = GradiumClient(http)

    def _emit(self, kind: str, text: str) -> None:
        if self.on_event:
            try:
                self.on_event(kind, text)
            except Exception:
                pass  # the activity feed must never break the pipeline

    # ------------------------------------------------------------ find leads
    async def find_leads(
        self, company: Company, mode: Mode = "partnerships", n: int = 5
    ) -> list[ScoredSignal]:
        raw_signals = await self._fetch_signals()
        source = "Sillage feed" if raw_signals else "web research"
        console.print(f"[dim]Sourcing {n} {mode} leads via {source}…[/dim]")
        leads = await self.brain.find_leads(company, mode, raw_signals, n=n)
        for lead in leads:
            lead.lead_id = self._lead_id(lead, mode)
        return leads

    async def _fetch_signals(self) -> list[dict[str, Any]]:
        try:
            signals = await self.sillage.list_signals(limit=50)
            if signals:
                return signals
            console.print("[yellow]Sillage feed empty — Claude will research warm leads on the web.[/yellow]")
        except Exception as e:
            console.print(f"[yellow]Sillage unavailable ({e}) — falling back to web research.[/yellow]")
        return []

    # ----------------------------------------------------- market discovery
    async def discover_market(
        self,
        company: Company,
        depth: str = "quick",
        existing: Optional[MarketMap] = None,
    ) -> MarketMap:
        """Outbound layer 1: build (or deepen) the market map — competitors + targets.

        On a deep pass, already-found targets are excluded from the search and the
        result is merged into the existing map, de-duplicated by company slug.
        """
        prior_targets = list(existing.targets) if existing else []
        exclude = [t.company_name for t in prior_targets]
        console.print(f"[dim]Discovering market ({depth}) for {company.name}…[/dim]")
        fresh = await self.brain.discover_market(company, depth=depth, exclude=exclude)

        # merge targets, de-duplicating by slug (existing kept, new ones appended)
        seen = {self._slug(t.company_name) for t in prior_targets}
        merged_targets = list(prior_targets)
        for t in fresh.targets:
            slug = self._slug(t.company_name)
            if slug in seen:
                continue
            seen.add(slug)
            t.lead_id = self._lead_id(t, "outbound")
            merged_targets.append(t)

        # competitors: union by slug, preferring the freshest entry
        comps = {self._slug(c.name): c for c in (existing.competitors if existing else [])}
        for c in fresh.competitors:
            comps[self._slug(c.name)] = c

        return MarketMap(
            summary=fresh.summary or (existing.summary if existing else ""),
            competitors=list(comps.values()),
            targets=merged_targets,
        )

    # -------------------------------------------------------- build campaign
    async def build_campaign(
        self,
        company: Company,
        lead: ScoredSignal,
        mode: Mode = "partnerships",
        progress: Optional[Progress] = None,
    ) -> Campaign:
        campaign = Campaign(signal=lead, mode=mode, status="building")

        def step(phase: str) -> None:
            campaign.phase = phase
            if progress:
                progress(phase, campaign)

        # ---- 2/3. Claude + FullEnrich — buying committee & coordinates --
        step("contact")
        try:
            board = await self.brain.identify_committee(company, mode, lead)
            members = board.members[:3]
            campaign.deciders = members
            campaign.decider = members[0] if members else None
            if members:
                self._emit(
                    "step",
                    f"FullEnrich: one bulk waterfall for {len(members)} committee member(s) — phones + work emails…",
                )
                campaign.committee = await self.fullenrich.enrich_committee(
                    members, lead.company_name, lead.company_domain
                )
                campaign.contact = self._primary(campaign.committee)
                reached = sum(1 for c in campaign.committee if c.email or c.phone)
                self._emit("result", f"Verified coordinates for {reached}/{len(campaign.committee)} member(s)")
        except Exception as e:
            console.print(f"[yellow]Enrichment degraded: {e}[/yellow]")

        # ---- 4/5. Gamma ∥ Gradium — page and voice run concurrently -----
        # The voice pitch doesn't need the page URL (it says the link arrives by
        # email right after the call), so both assets build in parallel while
        # Gamma's generation polls to completion.
        step("assets")

        async def make_page() -> None:
            try:
                brief = await self.brain.write_gamma_brief(company, mode, lead, campaign.contact)
                self._emit("step", f"Gamma: generating “{brief.title}”…")
                campaign.landing_page = await self.gamma.generate_landing_page(brief)
                if campaign.landing_page:
                    campaign.landing_page.title = brief.title
            except Exception as e:
                console.print(f"[yellow]Gamma degraded: {e}[/yellow]")

        async def make_voice() -> None:
            try:
                script = await self.brain.write_voice_script(company, mode, lead, campaign.contact, None)
                campaign.voice_script = script
                self._emit("step", "Gradium: picking a voice and synthesizing the pitch…")
                voice_id = await self.gradium.pick_voice(script.language)
                if voice_id:
                    audio_path = self.out_dir / lead.lead_id / "pitch.wav"
                    await self.gradium.synthesize(script.script, voice_id, audio_path)
                    campaign.audio_path = str(audio_path)
            except Exception as e:
                console.print(f"[yellow]Voice degraded: {e}[/yellow]")

        await asyncio.gather(make_page(), make_voice())

        # ---- 6. Emails — one role-tailored draft per committee member ---
        step("email")
        page_url = campaign.landing_page.url if campaign.landing_page else None
        targets: list[Optional[EnrichedContact]] = list(campaign.committee) or [campaign.contact]
        drafts = await asyncio.gather(
            *(self.brain.write_email(company, mode, lead, ct, page_url) for ct in targets),
            return_exceptions=True,
        )
        campaign.emails = [d for d in drafts if isinstance(d, EmailDraft)]
        for err in drafts:
            if isinstance(err, Exception):
                console.print(f"[yellow]Email draft degraded: {err}[/yellow]")
        if campaign.emails:
            primary_name = (
                f"{campaign.contact.first_name} {campaign.contact.last_name}".strip()
                if campaign.contact
                else None
            )
            campaign.email = next(
                (e for e in campaign.emails if primary_name and e.to_name == primary_name),
                campaign.emails[0],
            )

        campaign.status = "ready"
        campaign.phase = "done"
        if progress:
            progress("done", campaign)
        return campaign

    @staticmethod
    def _primary(committee: list[EnrichedContact]) -> Optional[EnrichedContact]:
        """The member we call first: prefer reachable economic buyers, then anyone reachable."""
        if not committee:
            return None
        reachable = [c for c in committee if c.email or c.phone]
        for pool in (reachable, committee):
            for c in pool:
                if c.role_in_deal == "economic_buyer":
                    return c
            if pool:
                return pool[0]
        return committee[0]

    # ------------------------------------------------------------- helpers
    def play_audio(self, campaign: Campaign) -> None:
        """Local playback — CLI demo only. Production: Gradium ulaw_8000 -> Twilio/LiveKit."""
        if platform.system() == "Darwin" and campaign.audio_path:
            subprocess.run(["afplay", campaign.audio_path], check=False)

    @staticmethod
    def _slug(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-") or "lead"

    @staticmethod
    def _lead_id(lead: ScoredSignal, mode: Mode = "partnerships") -> str:
        base = Orchestrator._slug(lead.company_name)
        seed = f"{lead.company_name}{lead.signal_type}{lead.summary}"
        # Namespace outbound ids so the same account can live in both sections
        # without colliding on disk; partnerships ids stay unchanged (demo cache).
        if mode == "outbound":
            base, seed = f"o-{base}", f"outbound|{seed}"
        tag = hashlib.sha1(seed.encode()).hexdigest()[:6]
        return f"{base}-{tag}"
