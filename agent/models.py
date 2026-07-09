"""Domain models — the typed contracts between the 5 bricks.

Every Claude decision is a structured output validated against one of these
schemas, so the orchestrator never parses free text.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

# The two GTM motions the agent runs. Everything downstream (doctrine, decider
# targeting, landing page, voice pitch, email ask) is parametrized by this.
Mode = Literal["partnerships", "outbound"]


# --------------------------------------------------------------- 0. Company
class Company(BaseModel):
    """The user's own company — the brand running the outreach (who WE are).

    Carries two sets of go-to-market inputs so the same company can run both
    motions: partnership fields (offer/target) and outbound-sales fields
    (product/icp).
    """

    name: str = Field(description="Company name")
    description: str = Field(description="What the company does, in one or two sentences")
    website: Optional[str] = Field(None, description="Primary website / domain")
    # --- partnerships motion ---
    offer: Optional[str] = Field(None, description="What we concretely offer a partner (credits, program, integration…)")
    target: Optional[str] = Field(None, description="Ideal partner profile — who we want to reach")
    # --- outbound-sales motion ---
    product: Optional[str] = Field(None, description="What we sell — the product/solution and its core value")
    icp: Optional[str] = Field(None, description="Ideal customer profile — the accounts we want to sell to")
    geography: Optional[str] = Field(None, description="Target geography / zone (e.g. 'France', 'DACH', 'US')")
    differentiators: Optional[str] = Field(None, description="What sets us apart from competitors")
    contact_email: Optional[str] = Field(None, description="The seller's email — used to sign the outreach")


# ---------------------------------------------------------------- 1. Sillage
class ScoredSignal(BaseModel):
    """Claude's verdict after analyzing a detection signal — one warm lead."""

    lead_id: Optional[str] = Field(None, description="Stable id assigned by the orchestrator")
    signal_id: Optional[str] = Field(None, description="Sillage signal id if present in the raw data")
    signal_type: str = Field(description="e.g. people_move, company_news, competitor_activity, keyword")
    company_name: str
    company_domain: Optional[str] = Field(None, description="Primary domain of the target account")
    summary: str = Field(description="One-paragraph plain-language summary of the signal")
    score: int = Field(ge=0, le=100, description="Actionability score. people moves & company news rank highest")
    urgency: str = Field(description="'act_now' | 'this_week' | 'monitor'")
    partnership_angle: str = Field(
        description="The outreach angle: why this signal opens a conversation — a "
        "strategic-partnership angle in partnerships mode, a concrete reason-to-buy in outbound mode"
    )
    # --- market-discovery metadata (outbound) ---
    source: Optional[str] = Field(
        None,
        description="How we found this account: 'prospect_direct' (fits our ICP directly) or "
        "'client_concurrent' (a current client of a competitor we could win)",
    )
    competitor: Optional[str] = Field(
        None, description="If source is client_concurrent, the competitor whose client this is"
    )


class LeadList(BaseModel):
    """Claude's ranked shortlist of warm leads for the company."""

    leads: List[ScoredSignal] = Field(description="Warm leads, highest score first")


# ------------------------------------------------------- 1b. Market discovery
class Competitor(BaseModel):
    """A competitor surfaced during market discovery (outbound motion)."""

    name: str
    website: Optional[str] = None
    positioning: str = Field(description="One line on how they position / what they sell")
    known_clients: List[str] = Field(
        default_factory=list, description="Named clients of this competitor we could try to win"
    )


class MarketMap(BaseModel):
    """Claude's map of the company's market: where it plays and who to go after."""

    summary: str = Field(description="Short read of the market and where the opportunity is")
    competitors: List[Competitor] = Field(
        default_factory=list, description="The main competitors, with their known clients"
    )
    targets: List[ScoredSignal] = Field(
        description="Target accounts — prospect_direct (fit ICP) and client_concurrent (competitor clients)"
    )


# ------------------------------------------------------------- 2. FullEnrich
class DeciderIdentity(BaseModel):
    """A decision-maker Claude identified via web research."""

    first_name: str
    last_name: str
    job_title: str
    linkedin_url: Optional[str] = None
    confidence: str = Field(description="'high' | 'medium' | 'low'")
    evidence: str = Field(description="Short citation of the source that names this person")
    role_in_deal: Optional[str] = Field(
        None, description="'economic_buyer' | 'champion' | 'influencer' — their role in the buying committee"
    )


class BuyingCommittee(BaseModel):
    """The 2-3 stakeholders we engage at the account — multi-threaded outreach."""

    members: List[DeciderIdentity] = Field(
        description="2-3 stakeholders, most important first: the economic buyer, then a champion, "
        "optionally an influencer"
    )


class EnrichedContact(BaseModel):
    """FullEnrich waterfall result."""

    first_name: str
    last_name: str
    job_title: str
    email: Optional[str] = None
    email_status: Optional[str] = None
    phone: Optional[str] = None
    phone_region: Optional[str] = None
    linkedin_url: Optional[str] = None
    role_in_deal: Optional[str] = Field(None, description="'economic_buyer' | 'champion' | 'influencer'")


# ------------------------------------------------------------------ 3. Gamma
class GammaBrief(BaseModel):
    """Everything Gamma needs to generate the co-branded landing page."""

    title: str = Field(description="Page title, e.g. 'Anthropic x Station F'")
    input_text: str = Field(description="Structured content brief for the page (markdown, with --- card breaks)")
    additional_instructions: str = Field(description="Design/tone guidance for Gamma")
    language: str = Field(description="ISO language code for the page — always 'en'")
    tone: str
    audience: str


class LandingPage(BaseModel):
    generation_id: str
    url: Optional[str] = None
    status: str = "pending"
    title: Optional[str] = Field(None, description="The page title (mode-aware, from the Gamma brief)")


# ---------------------------------------------------------------- 4. Gradium
class VoiceScript(BaseModel):
    """The hyper-contextualized sales pitch Gradium will voice — short and punchy."""

    language: str = Field(description="ISO code — always 'en'")
    opening_line: str = Field(description="First sentence — must hit the detected signal immediately")
    script: str = Field(description="Full spoken script, 25-40 seconds, punchy, one clear ask, no markdown")
    voicemail_variant: str = Field(description="~12-second voicemail variant")


# ---------------------------------------------------------------- 5. Email
class EmailDraft(BaseModel):
    """The outreach email carrying the landing page — simulated send."""

    to: Optional[str] = None
    to_name: Optional[str] = Field(None, description="Recipient full name (committee member)")
    to_role: Optional[str] = Field(None, description="Recipient's role in the deal, e.g. 'economic_buyer'")
    subject: str = Field(description="Compelling subject line referencing the signal")
    body: str = Field(description="Short plain-text email body, warm and specific, links to the landing page")
    sent: bool = False


# ------------------------------------------------------- 7. Retention (churn)
class AtRiskAccount(BaseModel):
    """Claude's verdict on one existing customer that may be about to churn."""

    company_name: str = Field(description="The existing customer's company name")
    company_domain: Optional[str] = Field(None, description="Customer's primary domain, if present in the signal")
    risk_level: str = Field(description="'high' | 'medium' | 'low'")
    score: int = Field(ge=0, le=100, description="Churn-risk score, 0-100 (high risk = high number)")
    signal_type: str = Field(description="The Sillage signal_type behind the risk (e.g. newJob, competitor)")
    signal_date: Optional[str] = Field(None, description="When the signal was detected, if known")
    signal_excerpt: Optional[str] = Field(None, description="Short quote/excerpt from the signal, if any")
    contact_name: Optional[str] = Field(None, description="The customer contact involved (champion), if any")
    contact_headline: Optional[str] = Field(None, description="That contact's role/headline, if any")
    why: str = Field(description="One-line reason this account is at risk, tied to the signal")
    save_action: str = Field(description="One concrete save action to retain the account")


class ChurnTriage(BaseModel):
    """Claude's ranked list of at-risk customers. Empty when no genuine churn risk."""

    accounts: List[AtRiskAccount] = Field(
        default_factory=list,
        description="Only GENUINE churn risks, highest risk first. Empty if the feed is prospecting noise.",
    )


# -------------------------------------------------------------- 6. Campaign
class Campaign(BaseModel):
    """Final artifact: one warm lead turned into a multimodal campaign."""

    signal: ScoredSignal
    mode: Mode = Field(default="partnerships", description="Which GTM motion produced this campaign")
    status: str = Field(default="scored", description="scored | building | ready | failed")
    phase: Optional[str] = Field(default=None, description="current build phase for the UI")
    decider: Optional[DeciderIdentity] = None
    deciders: List[DeciderIdentity] = Field(default_factory=list, description="The full buying committee identified")
    contact: Optional[EnrichedContact] = None  # primary contact (kept for back-compat)
    committee: List[EnrichedContact] = Field(default_factory=list, description="All enriched committee members")
    landing_page: Optional[LandingPage] = None
    voice_script: Optional[VoiceScript] = None
    audio_path: Optional[str] = None
    email: Optional[EmailDraft] = None  # email to the primary contact (kept for back-compat)
    emails: List[EmailDraft] = Field(default_factory=list, description="Role-tailored email per committee member")
