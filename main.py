#!/usr/bin/env python3
"""GTM Agent — Agentic GTM Hackathon, Track 1 (Acquisition).

Turns one intent signal into a multimodal acquisition campaign:
Sillage -> Claude -> FullEnrich -> Gamma -> Gradium (voice).

Usage:
  python main.py               # live: reads the Sillage feed
  python main.py --demo        # demo signal (Station F), no Sillage dependency
  python main.py --no-audio    # skip local audio playback
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import httpx
from rich.console import Console

from agent.config import settings
from agent.models import Company
from agent.orchestrator import Orchestrator

console = Console()


def check_env() -> None:
    missing = [
        name
        for name, value in {
            "SILLAGE_API_KEY": settings.sillage_api_key,
            "FULLENRICH_API_KEY": settings.fullenrich_api_key,
            "GAMMA_API_KEY": settings.gamma_api_key,
            "GRADIUM_API_KEY": settings.gradium_api_key,
        }.items()
        if not value
    ]
    if missing:
        console.print(f"[yellow]Missing in .env: {', '.join(missing)} (bricks will degrade)[/yellow]")
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        console.print(
            "[red]No Anthropic credential found. Set ANTHROPIC_API_KEY in .env "
            "(or run `ant auth login`). The brain cannot start without it.[/red]"
        )
        sys.exit(1)


def _company() -> Company:
    """The company we run outreach for — defaults to the .env brand."""
    return Company(
        name=settings.brand_name,
        description=settings.brand_pitch,
        website=os.environ.get("BRAND_WEBSITE"),
    )


async def amain(play_audio: bool, mode: str) -> None:
    company = _company()
    async with httpx.AsyncClient(timeout=90) as http:
        orchestrator = Orchestrator(http, settings.out_dir)

        leads = await orchestrator.find_leads(company, mode=mode, n=5)
        if not leads:
            console.print("[red]No warm leads found.[/red]")
            return
        console.print(f"[bold]{len(leads)} {mode} lead(s):[/bold]")
        for i, lead in enumerate(leads):
            console.print(f"  {i}. {lead.company_name} — {lead.signal_type} (score {lead.score})")

        top = leads[0]
        console.print(f"\n[bold cyan]Building {mode} campaign for {top.company_name}…[/bold cyan]")
        campaign = await orchestrator.build_campaign(company, top, mode=mode)

    console.print()
    console.print("[bold green]✔ Campaign summary[/bold green]")
    console.print(f"  Account   : {campaign.signal.company_name}")
    console.print(f"  Signal    : {campaign.signal.signal_type} (score {campaign.signal.score})")
    if campaign.contact:
        console.print(
            f"  Contact   : {campaign.contact.first_name} {campaign.contact.last_name} "
            f"— {campaign.contact.phone or 'no phone'} / {campaign.contact.email or 'no email'}"
        )
    if campaign.landing_page:
        console.print(f"  Landing   : {campaign.landing_page.url or campaign.landing_page.status}")
    if campaign.audio_path:
        console.print(f"  Voice     : {campaign.audio_path}")
        if play_audio:
            orchestrator.play_audio(campaign)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Autonomous GTM acquisition agent")
    parser.add_argument("--no-audio", action="store_true", help="skip local audio playback")
    parser.add_argument(
        "--mode",
        choices=["partnerships", "outbound"],
        default="partnerships",
        help="GTM motion to run (default: partnerships)",
    )
    args = parser.parse_args()

    check_env()
    asyncio.run(amain(play_audio=not args.no_audio, mode=args.mode))
