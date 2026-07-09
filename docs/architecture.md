# GTM Agent — Architecture

How the autonomous acquisition agent turns one company profile into a full,
multimodal outreach campaign. Two phases: **find warm leads**, then **build one
campaign on demand**. Claude is the brain at every step; external APIs only execute.

```mermaid
flowchart TD
    U["🧑 You — company profile<br/>name · offer · ideal partner"]

    subgraph P1["PHASE 1 · Find warm leads"]
        direction TB
        SIL["SILLAGE · intent radar<br/>list_signals(50)"]
        WEB["CLAUDE · web_search<br/>research leads"]
        SCORE["CLAUDE · score & rank<br/>keep partnership-relevant"]
        LEADS(["5 warm leads<br/>score · urgency · angle"])

        SIL -->|feed| SCORE
        SIL -.->|empty / down · fail-soft| WEB
        WEB --> SCORE
        SCORE --> LEADS
    end

    subgraph P2["PHASE 2 · Build campaign (one lead)"]
        direction TB
        C2A["CLAUDE · identify decision-maker<br/>(web_search)"]
        FE["FULLENRICH · verified email + phone"]
        C3A["CLAUDE · write brief"]
        GA["GAMMA · co-branded landing page → url"]
        C4A["CLAUDE · write voice script (lang-aware)"]
        GR["GRADIUM · TTS → pitch.wav"]
        C5A["CLAUDE · draft outreach email"]
        READY(["✅ Campaign READY<br/>page · call · email"])

        C2A --> FE --> C3A --> GA --> C4A --> GR --> C5A --> READY
    end

    U --> SIL
    LEADS -->|user picks a lead| C2A
    READY --> DASH["📊 Dashboard<br/>live pipeline · assets"]

    classDef claude fill:#18181b,color:#fafafa,stroke:#18181b;
    classDef svc fill:#f4f4f5,color:#18181b,stroke:#d4d4d8;
    class WEB,SCORE,C2A,C3A,C4A,C5A claude;
    class SIL,FE,GA,GR svc;
```

## Design properties

- **Claude is the brain** — scores signals, finds the decider, writes every asset
  (brief, script, email). External services only execute (enrich, generate, synthesize).
- **Fail-soft** — each brick in Phase 2 is wrapped in try/except. A dead service
  *degrades* that one asset; the build never crashes.
- **Sillage → web-research fallback** — an empty or unavailable feed still yields leads.
- **Streaming** — `build_campaign` emits a `progress(phase, …)` callback per step,
  which drives the live pipeline animation in the dashboard.

## Where it lives

| Concern              | File                        |
|----------------------|-----------------------------|
| Orchestration        | `agent/orchestrator.py`     |
| Claude reasoning      | `agent/brain.py`            |
| Service clients      | `agent/services/{sillage,fullenrich,gamma,gradium}.py` |
| Web server + API     | `serve.py`                  |
| Dashboard UI         | `web/index.html`            |
