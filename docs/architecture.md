# GTM Agent — Architecture

How the autonomous GTM system turns one company profile into four revenue
motions — **outbound, partnerships, inbound, retention** — all writing to one
**outcome ledger** that an eval reads back to re-derive the ICP. Claude is the
brain at every step; external APIs only execute.

```mermaid
flowchart TD
    U["🧑 You — company profile<br/>name · product · ICP · offer"]
    CRM["📥 CRM import (HubSpot CSV)<br/>pseudonymized at import — PII hashed"]

    subgraph P1["PHASE 1 · Find warm leads"]
        direction TB
        SIL["SILLAGE · intent radar<br/>list_signals(50) · snapshot-cached"]
        WEB["CLAUDE · web_search<br/>research leads / market map"]
        SCORE["CLAUDE · score & rank"]
        LEADS(["warm leads<br/>score · urgency · angle"])

        SIL -->|feed| SCORE
        SIL -.->|empty / down · fail-soft| WEB
        WEB --> SCORE
        SCORE --> LEADS
    end

    subgraph P2["PHASE 2 · Build campaign (one lead)"]
        direction TB
        C2A["CLAUDE · identify decision-maker<br/>(web_search)"]
        FE["FULLENRICH · verified email + phone<br/>(credit-guarded)"]
        C3A["CLAUDE · write brief"]
        GA["GAMMA · per-signal landing page → url"]
        C4A["CLAUDE · write voice script"]
        GR["GRADIUM · TTS → pitch.wav (simulated)"]
        C5A["CLAUDE · draft email — never sent"]
        READY(["✅ Campaign READY<br/>page · call · email — drafts"])

        C2A --> FE --> C3A --> GA --> C4A --> GR --> C5A --> READY
    end

    subgraph LOOP["PHASE 3 · The loop (the wedge)"]
        direction TB
        LED[("OUTCOME LEDGER — one table<br/>crm seed · campaigns · outcomes · inbound")]
        LAB["ICP LAB · 70/30 holdout<br/>CLAUDE derives ICP from 70% —<br/>predicts held-out 30% BLIND —<br/>code scores the predictions"]
        SEGS(["candidate segments (n=…)<br/>+ hypothetical ICPs to test<br/>+ anti-patterns"])

        LED --> LAB --> SEGS
        SEGS -->|better targeting| LED
    end

    INB["📨 INBOUND · score & route<br/>vs the DERIVED ICP"]
    RET["🛟 RETENTION · churn radar<br/>champion left · competitor activity"]
    BRIEF["☀ MORNING BRIEFING<br/>CLAUDE writes · GRADIUM voices"]

    U --> SIL
    CRM -->|closed-won / closed-lost seed| LED
    LEADS -->|user picks a lead| C2A
    READY -->|experiment row + logged outcome| LED
    INB -->|scored lead row| LED
    SEGS -.->|segments| INB
    SIL --> RET
    RET --> BRIEF
    SIL --> BRIEF

    classDef claude fill:#18181b,color:#fafafa,stroke:#18181b;
    classDef svc fill:#f4f4f5,color:#18181b,stroke:#d4d4d8;
    class WEB,SCORE,C2A,C3A,C4A,C5A,LAB claude;
    class SIL,FE,GA,GR svc;
```

## Design properties

- **Claude is the brain** — scores signals, finds the decider, writes every asset,
  re-derives the ICP, predicts the holdout blind, routes inbound, triages churn,
  writes the briefing. External services only execute (enrich, generate, synthesize).
- **The ledger is the wedge** — every agent writes to one table; the eval reads it.
  Each outreach is an experiment; the outcome is its label.
- **The holdout can't cheat** — stratified deterministic 70/30 split; blind rows are
  stripped of outcome-leaking fields (deal size, cycle, tenure); *code*, not the model,
  scores predictions against the hidden truth. Results reported as counts, never p-values.
- **Pseudonymized at import** — contact names/emails are SHA-256-hashed before entering
  the ledger (GDPR / nFADP); the lookup table never leaves `out/` (gitignored).
- **Fail-soft** — each brick is wrapped in try/except. A dead service *degrades*
  that one asset; the build never crashes.
- **Snapshot-cached Sillage** — every successful fetch is cached; an empty or failed
  fetch serves the snapshot. The demo never depends on a live call.
- **Credit kill switch** — hard caps per service persisted in `out/_credits.json`;
  a hit cap degrades the brick instead of burning the team budget.
- **Nothing is sent** — emails stay drafts, calls are simulated, voice is never used
  for outreach (the briefing is the voice feature).

## Where it lives

| Concern                    | File                        |
|----------------------------|-----------------------------|
| Orchestration              | `agent/orchestrator.py`     |
| Claude reasoning           | `agent/brain.py`            |
| Outcome ledger             | `agent/ledger.py`           |
| CRM import + pseudonymize  | `agent/crm.py`              |
| ICP lab (70/30 holdout)    | `agent/icp.py`              |
| Morning briefing           | `agent/briefing.py`         |
| Credit kill switch         | `agent/credits.py`          |
| Churn radar                | `agent/services/retention.py` |
| Service clients            | `agent/services/{sillage,fullenrich,gamma,gradium}.py` |
| Sample CRM (synthetic)     | `data/crm_sample.csv`       |
| Web server + API           | `serve.py`                  |
| Dashboard UI               | `web/index.html`            |
