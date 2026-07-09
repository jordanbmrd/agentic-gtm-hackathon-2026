# GTM Agent — Agentic GTM Hackathon · Track 1 (Acquisition)

Agent GTM autonome qui pilote **quatre motions** depuis un seul profil d'entreprise — **outbound, partnerships, inbound, retention** — reliées par un **outcome ledger** : une seule table où chaque agent écrit ce qui s'est réellement passé (reply, meeting, closed-won, closed-lost), et que l'eval relit pour ré-apprendre le ciblage.

**Le wedge, c'est le ledger, pas les agents.** Tout le monde automatise l'outreach personnalisé. Ici, chaque outreach est une *expérience* : les outcomes réels réécrivent **qui** contacter, **quel** message marche, **quand** l'envoyer — et proposent **de nouveaux ICP hypothétiques à tester**. Le système ne consomme pas une liste de cibles : il en génère, et il en tue.

## La démo est un holdout test — rien n'est envoyé

1. Le CRM (export HubSpot / CSV, **pseudonymisé à l'import** — RGPD/nFADP : noms et emails hashés SHA-256, la table de correspondance reste en local dans `out/`) seede le ledger : l'historique closed-won / closed-lost donne de vraies lignes d'outcome avant même le premier agent. **Pas de cold start.**
2. Split **70/30** stratifié des outcomes (seed déterministe). Claude **re-dérive l'ICP depuis les 70%** : segments candidats avec leur *n*, dont au moins un segment *hypothétique* que l'ICP déclaré n'aurait pas prédit, plus les anti-patterns (où arrêter de brûler des crédits).
3. Claude prédit les 30% restants **en aveugle** — outcomes masqués, ainsi que tout champ qui les fuit (montant, cycle de vente, tenure). **Le code, pas le modèle, score les prédictions.**
4. Résultats en **comptes, jamais en p-values** : n est petit, c'est la réalité du client cible (une PME avec un CRM mince), et le système le dit lui-même — « candidate segment, n=6, worth testing », jamais « your ICP is X ».

> Run réel sur le dataset d'exemple : entraîné sur 27 outcomes, il a flaggé **4 des 6 wins cachés** et exclu **6 des 6 losses cachés** — et proposé de lui-même le micro-cluster HR-tech comme segment hypothétique.

## Les cinq onglets + le briefing

- **Outbound clients** — market discovery (concurrents + cibles ICP + clients de concurrents à faire switcher), puis campagne complète : acheteur économique (Claude web search), coordonnées vérifiées (FullEnrich), page de valeur (Gamma), pitch vocal (Gradium), email. **Draft only — rien n'est jamais envoyé.**
- **Partnerships** — écosystèmes, incubateurs, accélérateurs. Même pipeline, doctrine et landing co-brandée « A × B ».
- **Inbound** — score & route chaque lead entrant (**hot / qualified / nurture / ignore**) contre l'**ICP dérivé du ledger** quand il existe, sinon l'ICP déclaré. Chaque lead scoré devient une ligne du ledger.
- **Retention** — radar churn sur le book existant : départ du champion, engagement concurrent, réorg. Triage Claude du feed Sillage, fallback règles, échantillon clairement labellisé SAMPLE sinon.
- **Ledger · ICP** — la table d'outcomes (chaque agent y écrit), l'état du garde-fou crédits, et l'**ICP lab** : le holdout ci-dessus, en un clic, avec le bouton « Reveal the held-out 30% ».
- **☀ Morning briefing** (topbar) — le brief vocal du matin pour un founder qui n'a pas le temps de lire un dashboard : « quatre comptes ont bougé cette nuit, voilà qui et pourquoi ». Écrit par Claude depuis le feed Sillage + le radar churn + le pipeline, vocalisé par Gradium. **La voix n'est jamais utilisée pour l'outreach.**

Chaque signal d'intention devient une **campagne d'acquisition multimodale (Voix + Web)**, et chaque campagne redevient une donnée :

```
   Customer CRM (HubSpot export / CSV, pseudonymisé)
        │ seed (closed-won / closed-lost)
        ▼
   ┌─────────┐    raw feed    ┌──────────────┐   name+title   ┌────────────┐
   │ SILLAGE │ ─────────────► │    CLAUDE    │ ─────────────► │ FULLENRICH │
   │  radar  │  (snapshot-    │ score+select │  (web search)  │ email+phone│
   └─────────┘   cached)      └──────┬───────┘                └─────┬──────┘
                                     │ brief                        │
                              ┌──────▼───────┐                      │
                              │    GAMMA     │ ◄────────────────────┘
                              │ landing page │
                              └──────┬───────┘
                                     │ page URL
                              ┌──────▼───────┐        ┌───────────────┐
                              │    CLAUDE    │ ─────► │    GRADIUM    │ ──► 📞 (simulé)
                              │ voice script │        │ TTS + brief   │
                              └──────┬───────┘        └───────────────┘
                                     │ draft (jamais envoyé)
                                     ▼
                     ═══════ OUTCOME LEDGER (une table) ═══════
                     replies · meetings · closes · churn · inbound
                                     │
                                     ▼
                 ICP LAB : eval 70/30 → meilleur ciblage · segments
                 hypothétiques à tester → retour dans le graphe
```

## Les 5 briques

| # | Brique | Rôle | Intégration |
|---|--------|------|-------------|
| 1 | **Sillage** | Radar — détection des signaux d'intention (on ne prospecte jamais à froid). Feed **snapshot-caché** : la démo ne dépend jamais d'un appel live | REST v2 `api.getsillage.com/api/v2/workspace/signals` (Bearer `sk_live_`) |
| 2 | **FullEnrich** | Coordonnées du décideur — **téléphone d'abord**, puis email (waterfall 20+ providers). C'est ce qui rend un draft *actionnable* | REST v2 `app.fullenrich.com/api/v2/contact/enrich/bulk` (async + polling) |
| 3 | **Gamma** | Landing page par signal, générée dynamiquement (co-brandée ou page de valeur) | `public-api.gamma.app/v1.0/generations`, `format: webpage` (async + polling) |
| 4 | **Gradium** | Voix — pitch simulé par campagne + **morning signal briefing** (la vraie feature) | `api.gradium.ai/api/post/speech/tts` (`only_audio`, voix auto par langue) |
| 5 | **Claude** | Cerveau cognitif à chaque étape : scoring, décideur, briefs, **re-dérivation d'ICP**, holdout aveugle, routing inbound, triage churn, briefing (Opus 4.8, adaptive thinking, structured outputs) | SDK `anthropic`, + **web search server-side** |

### Pourquoi Claude fait la recherche du décideur ?
FullEnrich a besoin d'un **nom + société** pour son waterfall. Le cerveau utilise donc
l'outil server-side `web_search` pour trouver *qui* est le bon décideur chez la
cible (nom, titre, LinkedIn), puis FullEnrich récupère téléphone + email vérifiés.

### Priorité des signaux (doctrine encodée dans le prompt)
1. **Champion & people moves** — prise de poste décisionnaire, ex-champion qui bouge (fenêtre chaude, "act before day X")
2. **Company news** — lancement stratégique chez la cible (ex. nouveau programme IA)
3. **Competitor activity** — la cible s'active chez un concurrent (counter-pitch)
4. **Social & intent** — mentions de mots-clés, pain points publics

## Architecture logicielle

- **Python 3.12+ / asyncio / httpx** — pipeline I/O-bound, un seul process, zéro infra.
- **Structured outputs Pydantic** (`client.messages.parse`) — chaque décision de Claude
  est un objet typé validé (`ScoredSignal`, `ICPReport`, `HoldoutPredictions`, `InboundVerdict`,
  `BriefingScript`, …) : l'orchestrateur ne parse jamais de texte libre.
- **Fail soft** — chaque brique dégradée (pas de crédit, feed vide, 4xx) log un warning
  et la campagne continue avec ce qu'elle a.
- **Snapshot cache Sillage** — chaque fetch réussi est snapshoté dans `out/` ; un fetch
  vide ou en erreur sert le dernier snapshot. La démo ne dépend jamais d'un appel live.
- **Garde-fou crédits** — caps durs par service (`FULLENRICH_CAP`, `GAMMA_CAP`, `GRADIUM_CAP`),
  compteur persistant dans `out/_credits.json`. Cap atteint → la brique dégrade, le budget survit.
- **Pseudonymisation à l'import** — le PII contact (nom, email) est hashé avant d'entrer dans
  le ledger ; seuls les titres (niveau rôle) et attributs entreprise nourrissent l'eval.
- **Artefacts persistés** — `out/<account>/campaign.json` + `pitch.wav`, `out/_ledger.json`,
  `out/_icp_report.json`, `out/_briefing.wav` : démo replayable.

```
agent/
├── config.py            # .env → Settings (endpoints, clés, caps crédits, marque)
├── models.py            # contrats Pydantic entre les briques (+ ICP lab, inbound, briefing)
├── brain.py             # brique 5 — étapes cognitives Claude (leads, ICP, holdout, inbound, briefing)
├── orchestrator.py      # le chef d'orchestre (chaîne 1→5, fail-soft, artefacts)
├── ledger.py            # ★ l'outcome ledger — une table, tous les agents y écrivent
├── crm.py               # import CSV HubSpot-format + pseudonymisation (seed du ledger)
├── icp.py               # ★ ICP lab — holdout 70/30, prédiction aveugle, scoring en code
├── briefing.py          # morning briefing (Claude → Gradium)
├── credits.py           # kill switch crédits (caps durs persistants)
└── services/
    ├── sillage.py       # brique 1 — feed de signaux (cursor pagination + snapshot cache)
    ├── fullenrich.py    # brique 2 — enrich bulk + polling → EnrichedContact
    ├── gamma.py         # brique 3 — generations + polling → gammaUrl
    ├── gradium.py       # brique 4 — voices + TTS → wav
    └── retention.py     # radar churn (triage Claude, fallback règles, sample labellisé)
data/crm_sample.csv      # dataset CRM d'exemple — 100% SYNTHÉTIQUE (56 comptes CH/BE fictifs)
main.py                  # CLI : --mode, --no-audio
serve.py                 # dashboard web + API (state, ledger, eval, inbound, briefing, outcome)
```

## Lancer

```bash
pip install -r requirements.txt

# .env contient déjà SILLAGE / FULLENRICH / GAMMA / GRADIUM.
# Ajouter la clé du cerveau :
echo 'ANTHROPIC_API_KEY=sk-ant-...' >> .env

python serve.py                     # dashboard web — les 5 onglets + briefing
python main.py --mode outbound      # CLI : motion outbound sales
```

**Parcours démo (2 minutes)** :
1. Onglet **Ledger · ICP** → « Connect CRM » : 56 comptes importés, PII pseudonymisé, 20 wins / 19 losses seedent le ledger.
2. « Run the holdout eval » (~80 s) → ICP re-dérivé, segments candidats (dont l'hypothétique), anti-patterns → **« Reveal the held-out 30% »** : les comptes.
3. Onglet **Inbound** → « Use example » → score 94, route *hot*, segment HR-tech dérivé matché.
4. Onglet **Outbound** → une campagne construite → logguer un outcome (**la boucle se ferme dans l'UI**).
5. **☀ Briefing** → le matin vocal du founder, 15 secondes de démo.

Pour brancher un **vrai** export CRM : déposer le fichier en `data/crm.csv` (gitignoré — il
prime sur le sample), colonnes attendues dans `agent/crm.py`.

Options `.env` : `GRADIUM_VOICE_ID` (forcer une voix), `BRAND_NAME` / `BRAND_PITCH`
(changer la marque représentée), `CLAUDE_MODEL`, `FULLENRICH_CAP` / `GAMMA_CAP` / `GRADIUM_CAP`.

## Honnêteté du test — ce que le holdout ne peut pas tricher

- Le split est **stratifié et déterministe** (mêmes 70/30 à chaque run).
- Les lignes aveugles sont **nettoyées des fuites** : montant du deal, cycle de vente,
  tenure et date de close n'existent que pour les deals fermés — ils sont retirés.
- Le modèle prédit ; **le code compare aux outcomes cachés** et compte les hits.
- Le CRM enregistre *qui* a converti, pas *quel message* ni *quand* : le ciblage est chaud
  à t=0, le messaging et le timing s'apprennent sur les premières cohortes. L'eval le dit
  dans son propre caveat.

## De la simulation à l'appel réel

La démo **simule** l'appel (lecture locale du WAV Gradium) et **n'envoie aucun email**
(RGPD/nFADP — les drafts restent des drafts). Le chemin production est déjà prévu :

1. Gradium sort nativement du **`ulaw_8000` / `pcm_8000`** (formats téléphonie) —
   changer `output_format` dans `gradium.py`.
2. Brancher au choix :
   - **Twilio** : Programmable Voice + Media Streams (on pousse le flux ulaw dans le call),
     le numéro appelé étant `contact.phone` fourni par FullEnrich ;
   - **LiveKit Agents** : plugin officiel `gradium` TTS (+ STT) pour un voice agent
     full-duplex capable de tenir la conversation, Claude générant les réponses en live.
