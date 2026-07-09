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
    outcome: Optional[str] = Field(
        None, description="Real-world outcome logged by the user: reply | meeting | closed_won | closed_lost"
    )


# --------------------------------------------------- 8. ICP lab (outcome eval)
class CandidateSegment(BaseModel):
    """One candidate ICP segment proposed by the eval — a hypothesis, never a conclusion."""

    name: str = Field(description="Short memorable segment name")
    kind: str = Field(description="'derived' (pattern in the wins) or 'hypothetical' (novel, proposed to test)")
    criteria: str = Field(description="Matchable description: industry, size, geo, buyer title, trigger…")
    hypothesis: str = Field(description="Why this segment should convert, grounded in the training outcomes")
    supporting_n: int = Field(ge=0, description="How many training wins support it — small N stated openly")


class ICPReport(BaseModel):
    """The eval's re-derivation of the ICP from outcome rows. Proposes, never concludes."""

    derived_icp: str = Field(
        description="Candidate ICP in one paragraph, framed as 'worth testing, based on n=X wins' — never 'your ICP is'"
    )
    segments: List[CandidateSegment] = Field(description="3-5 segments, at least one 'hypothetical'")
    anti_patterns: List[str] = Field(description="Attributes that show up in losses — accounts to deprioritize")
    caveat: str = Field(description="One honest line on sample size and what the loop still has to learn")


class HoldoutPrediction(BaseModel):
    """Blind verdict on one held-out account: would the derived ICP have targeted it?"""

    company_name: str
    would_convert: bool = Field(description="True if the account matches the derived ICP / a segment")
    matched_segment: Optional[str] = Field(None, description="Name of the matching segment, if any")
    why: str = Field(description="One line: which attributes drove the verdict")


class HoldoutPredictions(BaseModel):
    predictions: List[HoldoutPrediction]


# --------------------------------------------------------------- 9. Inbound
# The channels our inbound strategy runs — each carries a different intent weight.
INBOUND_CHANNELS = (
    "seo",              # organic search — problem-aware, medium intent
    "geo",              # AI-answer engines (ChatGPT, Perplexity…) — high-consideration research
    "newsletter",       # segmented by signal cohort — warm, already opted in
    "signal_landing",   # landing page generated per signal — highest intent, self-selected fit
    "lead_magnet",      # gated asset download — topic interest, early stage
    "content",          # posts/content aimed at target-account themes — earliest touch
    "other",
)


class InboundSubmission(BaseModel):
    """One incoming lead as the marketing stack hands it over — simulated for the demo."""

    company_name: str
    domain: Optional[str] = None
    channel: str = Field(description="Which inbound channel it arrived through (see INBOUND_CHANNELS)")
    contact_name: Optional[str] = None
    contact_title: Optional[str] = None
    interactions: int = Field(ge=1, description="Total touches with the contact or company")
    interaction_history: List[str] = Field(
        description="The touches, most recent first, each with rough timing — "
        "e.g. 'filled the contact form (today)', 'downloaded the outbound playbook ×2 (last week)'"
    )
    context: str = Field(description="The inbound message / form submission, in the lead's own words")


class InboundBatch(BaseModel):
    """A fortnight of inbound leads, fabricated from the accounts the console already knows."""

    leads: List[InboundSubmission]


class InboundVerdict(BaseModel):
    """Score, pre-qualify and route one inbound lead, judged against the (derived) ICP."""

    company_name: str
    score: int = Field(ge=0, le=100, description="ICP-fit score")
    route: str = Field(description="'hot' (book now) | 'qualified' (SDR follow-up) | 'nurture' | 'ignore'")
    matched_segment: Optional[str] = Field(None, description="Derived-ICP segment this lead matches, if any")
    reasons: str = Field(description="Why this score — tie to ICP attributes and the lead's own words")
    prequalified: bool = Field(description="Step 2 verdict: worth a human touch (route hot/qualified) or not")
    comment: str = Field(description="Pre-qualification comment for the CRM — one or two sentences a rep reads first")
    next_action: str = Field(description="One concrete next step for the revenue owner")


# ------------------------------------------------------- 10. Morning briefing
class BriefingScript(BaseModel):
    """The spoken morning briefing Gradium voices for the founder — signals overnight."""

    headline: str = Field(description="One-line summary, e.g. 'Three accounts moved overnight'")
    script: str = Field(description="Spoken script, 45-70 seconds, plain prose, no markdown")
    highlights: List[str] = Field(description="3-5 short bullets shown next to the player")
