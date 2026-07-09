"""Central configuration — everything comes from .env, nothing is hardcoded."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    # --- API keys ---
    sillage_api_key: str = field(default_factory=lambda: os.environ.get("SILLAGE_API_KEY", ""))
    fullenrich_api_key: str = field(default_factory=lambda: os.environ.get("FULLENRICH_API_KEY", ""))
    gamma_api_key: str = field(default_factory=lambda: os.environ.get("GAMMA_API_KEY", ""))
    gradium_api_key: str = field(default_factory=lambda: os.environ.get("GRADIUM_API_KEY", ""))
    serpapi_api_key: str = field(default_factory=lambda: os.environ.get("SERPAPI_API_KEY", ""))
    # anthropic SDK resolves ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN itself

    # --- API endpoints ---
    sillage_base_url: str = "https://api.getsillage.com/api/v2"
    fullenrich_base_url: str = "https://app.fullenrich.com/api/v2"
    gamma_base_url: str = "https://public-api.gamma.app/v1.0"
    gradium_base_url: str = "https://api.gradium.ai/api"

    # --- The brand running the outreach (who WE are) ---
    brand_name: str = field(default_factory=lambda: os.environ.get("BRAND_NAME", "Anthropic"))
    brand_pitch: str = field(
        default_factory=lambda: os.environ.get(
            "BRAND_PITCH",
            "Anthropic builds Claude, the frontier AI model family powering the next "
            "generation of agentic products. We partner with top incubators, accelerators "
            "and ecosystems to give their startups API credits, technical enablement and "
            "co-branded programs.",
        )
    )

    # --- Voice ---
    gradium_voice_id: str = field(default_factory=lambda: os.environ.get("GRADIUM_VOICE_ID", ""))

    # --- Credit kill switch (hard caps per service, see agent/credits.py) ---
    fullenrich_cap: int = field(default_factory=lambda: int(os.environ.get("FULLENRICH_CAP", "60")))
    gamma_cap: int = field(default_factory=lambda: int(os.environ.get("GAMMA_CAP", "40")))
    gradium_cap: int = field(default_factory=lambda: int(os.environ.get("GRADIUM_CAP", "80")))

    # --- Model ---
    claude_model: str = field(default_factory=lambda: os.environ.get("CLAUDE_MODEL", "claude-opus-4-8"))

    # --- Slack (optional) — the inbound digest posts to this incoming webhook when set ---
    slack_webhook_url: str = field(default_factory=lambda: os.environ.get("SLACK_WEBHOOK_URL", ""))

    # --- Output ---
    out_dir: Path = PROJECT_ROOT / "out"


settings = Settings()
