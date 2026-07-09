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

import hashlib
import platform
import re
import subprocess
from typing import Any, Callable, Optional

import httpx
from rich.console import Console

from .brain import Brain
from .models import Campaign, Company, ScoredSignal
from .services.fullenrich import FullEnrichClient
from .services.gamma import GammaClient
from .services.gradium import GradiumClient
from .services.sillage import SillageClient

console = Console()

Progress = Callable[[str, Campaign], None]


class Orchestrator:
    def __init__(self, http: httpx.AsyncClient, out_dir):
        self.http = http
        self.out_dir = out_dir
        self.brain = Brain()
        self.sillage = SillageClient(http)
        self.fullenrich = FullEnrichClient(http)
        self.gamma = GammaClient(http)
        self.gradium = GradiumClient(http)

    # ------------------------------------------------------------ find leads
    async def find_leads(self, company: Company, n: int = 5) -> list[ScoredSignal]:
        raw_signals = await self._fetch_signals()
        source = "Sillage feed" if raw_signals else "web research"
        console.print(f"[dim]Sourcing {n} warm leads via {source}…[/dim]")
        leads = await self.brain.find_leads(company, raw_signals, n=n)
        for lead in leads:
            lead.lead_id = self._lead_id(lead)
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

    # -------------------------------------------------------- build campaign
    async def build_campaign(
        self, company: Company, lead: ScoredSignal, progress: Optional[Progress] = None
    ) -> Campaign:
        campaign = Campaign(signal=lead, status="building")

        def step(phase: str) -> None:
            campaign.phase = phase
            if progress:
                progress(phase, campaign)

        # ---- 2/3. FullEnrich — decision-maker & coordinates -------------
        step("contact")
        try:
            decider = await self.brain.identify_decider(company, lead)
            campaign.decider = decider
            campaign.contact = await self.fullenrich.enrich_decider(
                decider, lead.company_name, lead.company_domain
            )
        except Exception as e:
            console.print(f"[yellow]Enrichment degraded: {e}[/yellow]")

        # ---- 4. Gamma — co-branded landing page -------------------------
        step("page")
        try:
            brief = await self.brain.write_gamma_brief(company, lead, campaign.contact)
            campaign.landing_page = await self.gamma.generate_landing_page(brief)
        except Exception as e:
            console.print(f"[yellow]Gamma degraded: {e}[/yellow]")

        # ---- 5. Gradium — the voice pitch -------------------------------
        step("voice")
        page_url = campaign.landing_page.url if campaign.landing_page else None
        try:
            script = await self.brain.write_voice_script(company, lead, campaign.contact, page_url)
            campaign.voice_script = script
            voice_id = await self.gradium.pick_voice(script.language)
            if voice_id:
                audio_path = self.out_dir / lead.lead_id / "pitch.wav"
                await self.gradium.synthesize(script.script, voice_id, audio_path)
                campaign.audio_path = str(audio_path)
        except Exception as e:
            console.print(f"[yellow]Voice degraded: {e}[/yellow]")

        # ---- 6. Email draft (simulated send) ----------------------------
        step("email")
        try:
            campaign.email = await self.brain.write_email(company, lead, campaign.contact, page_url)
            if campaign.contact and campaign.contact.email:
                campaign.email.to = campaign.contact.email
        except Exception as e:
            console.print(f"[yellow]Email draft degraded: {e}[/yellow]")

        campaign.status = "ready"
        campaign.phase = "done"
        if progress:
            progress("done", campaign)
        return campaign

    # ------------------------------------------------------------- helpers
    def play_audio(self, campaign: Campaign) -> None:
        """Local playback — CLI demo only. Production: Gradium ulaw_8000 -> Twilio/LiveKit."""
        if platform.system() == "Darwin" and campaign.audio_path:
            subprocess.run(["afplay", campaign.audio_path], check=False)

    @staticmethod
    def _lead_id(lead: ScoredSignal) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", lead.company_name.lower()).strip("-") or "lead"
        tag = hashlib.sha1(f"{lead.company_name}{lead.signal_type}{lead.summary}".encode()).hexdigest()[:6]
        return f"{base}-{tag}"
