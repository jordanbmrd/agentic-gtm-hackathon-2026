# GTM Agent — Agentic GTM Hackathon · Track 1 (Acquisition)

Agent GTM autonome de prospection qui pilote **deux motions** depuis un seul profil d'entreprise :

- **Outbound clients** — prospection commerciale directe : comptes qui pourraient *acheter* le produit. Ciblage de l'**acheteur économique / champion**, page de valeur sur-mesure, pitch = démo / discovery call.
- **Partnerships** — partenariats stratégiques : écosystèmes, incubateurs, accélérateurs. Ciblage du **Head of Partnerships**, landing co-brandée « A × B », pitch = partnership call.

Les deux sections sont séparées dans le dashboard (onglets). Le pipeline est identique ; seules la **doctrine**, le **ciblage du décideur**, la **landing page**, le **script vocal** et l'**email** changent selon le `mode`.

Il transforme **un signal d'intention** en **campagne d'acquisition multimodale (Voix + Web)** :

```
   ┌─────────┐    raw feed    ┌──────────────┐   name+title   ┌────────────┐
   │ SILLAGE │ ─────────────► │    CLAUDE    │ ─────────────► │ FULLENRICH │
   │  radar  │                │ score+select │  (web search)  │ email+phone│
   └─────────┘                └──────┬───────┘                └─────┬──────┘
                                     │ brief                        │
                              ┌──────▼───────┐                      │
                              │    GAMMA     │ ◄────────────────────┘
                              │ landing page │
                              └──────┬───────┘
                                     │ page URL
                              ┌──────▼───────┐        ┌───────────────┐
                              │    CLAUDE    │ ─────► │    GRADIUM    │ ──► 📞
                              │ voice script │        │ TTS + "call"  │
                              └──────────────┘        └───────────────┘
```

## Les 5 briques

| # | Brique | Rôle | Intégration |
|---|--------|------|-------------|
| 1 | **Sillage** | Radar — détection des signaux d'intention (on ne prospecte jamais à froid) | REST v2 `api.getsillage.com/api/v2/workspace/signals` (Bearer `sk_live_`) |
| 2 | **FullEnrich** | Coordonnées du décideur — **téléphone d'abord**, puis email (waterfall 20+ providers) | REST v2 `app.fullenrich.com/api/v2/contact/enrich/bulk` (async + polling) |
| 3 | **Gamma** | Landing page co-brandée générée dynamiquement (ex. "Anthropic x Station F") | `public-api.gamma.app/v1.0/generations`, `format: webpage` (async + polling) |
| 4 | **Gradium** | Voice agent — pitch audio ultra-réaliste qui renvoie vers la page Gamma | `api.gradium.ai/api/post/speech/tts` (`only_audio`, voix auto par langue) |
| 5 | **Claude** | Cerveau cognitif à chaque étape (Opus 4.8, adaptive thinking, structured outputs) | SDK `anthropic`, + **web search server-side** pour identifier le décideur |

### Pourquoi Claude fait la recherche du décideur ?
FullEnrich a besoin d'un **nom + société** pour son waterfall. Le cerveau utilise donc
l'outil server-side `web_search` pour trouver *qui* est le Head of Partnerships de la
cible (nom, titre, LinkedIn), puis FullEnrich récupère téléphone + email vérifiés.

### Priorité des signaux (doctrine encodée dans le prompt)
1. **Champion & people moves** — prise de poste décisionnaire, ex-champion qui bouge (fenêtre chaude, "act before day X")
2. **Company news** — lancement stratégique chez la cible (ex. nouveau programme IA)
3. **Competitor activity** — la cible s'active chez un concurrent (counter-pitch)
4. **Social & intent** — mentions de mots-clés, pain points publics

## Architecture logicielle

- **Python 3.12+ / asyncio / httpx** — pipeline I/O-bound, un seul process, zéro infra.
- **Structured outputs Pydantic** (`client.messages.parse`) — chaque décision de Claude
  est un objet typé validé (`ScoredSignal`, `DeciderIdentity`, `GammaBrief`, `VoiceScript`) :
  l'orchestrateur ne parse jamais de texte libre.
- **Fail soft** — chaque brique dégradée (pas de crédit, feed vide, 4xx) log un warning
  et la campagne continue avec ce qu'elle a. Fallback démo (Station F) si le feed Sillage est vide.
- **Artefacts persistés** — `out/<account>/campaign.json` + `pitch.wav` : démo replayable.

```
agent/
├── config.py            # .env → Settings (endpoints, clés, marque)
├── models.py            # contrats Pydantic entre les briques
├── brain.py             # brique 5 — les 4 étapes cognitives Claude
├── orchestrator.py      # le chef d'orchestre (chaîne 1→5, fail-soft, artefacts)
└── services/
    ├── sillage.py       # brique 1 — feed de signaux (cursor pagination)
    ├── fullenrich.py    # brique 2 — enrich bulk + polling → EnrichedContact
    ├── gamma.py         # brique 3 — generations + polling → gammaUrl
    └── gradium.py       # brique 4 — voices + TTS → pitch.wav
main.py                  # CLI : --demo, --no-audio
```

## Lancer

```bash
pip install -r requirements.txt

# .env contient déjà SILLAGE / FULLENRICH / GAMMA / GRADIUM.
# Ajouter la clé du cerveau :
echo 'ANTHROPIC_API_KEY=sk-ant-...' >> .env

python main.py                      # partnerships (défaut) — lit le feed Sillage
python main.py --mode outbound      # motion outbound sales
python serve.py                     # dashboard web : les 2 sections en onglets
```

Options `.env` : `GRADIUM_VOICE_ID` (forcer une voix), `BRAND_NAME` / `BRAND_PITCH`
(changer la marque représentée), `CLAUDE_MODEL`.

## De la simulation à l'appel réel

La démo **simule** l'appel (lecture locale du WAV Gradium). Le chemin production est déjà prévu :

1. Gradium sort nativement du **`ulaw_8000` / `pcm_8000`** (formats téléphonie) —
   changer `output_format` dans `gradium.py`.
2. Brancher au choix :
   - **Twilio** : Programmable Voice + Media Streams (on pousse le flux ulaw dans le call),
     le numéro appelé étant `contact.phone` fourni par FullEnrich ;
   - **LiveKit Agents** : plugin officiel `gradium` TTS (+ STT) pour un voice agent
     full-duplex capable de tenir la conversation, Claude générant les réponses en live.
