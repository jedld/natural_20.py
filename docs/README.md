# Natural20 Documentation Index

This directory contains the core documentation for the Natural20 D&D simulation engine and VTT.

## Quick Links

| Document | Purpose |
|----------|---------|
| [AGENTS.md](../AGENTS.md) | AI agent orientation, MCP catalogue, battle/spell conventions (primary reference) |
| [WEBAPP_BLUEPRINTS.md](WEBAPP_BLUEPRINTS.md) | Flask blueprint architecture, helper modules, parity workflow |
| [CAMPAIGN_BUILDING.md](CAMPAIGN_BUILDING.md) | Complete campaign creation guide (maps, NPCs, characters, items) |
| [LLM_SETUP.md](LLM_SETUP.md) | End-to-end LLM + voice setup (conversation LLMs, JEV System One, NPC voices/TTS) |
| [MCP.md](MCP.md) | Streamable HTTP MCP for Cursor/Claude (DM tools on a running instance) |
| [BATTLEMAP_IMPORTER.md](BATTLEMAP_IMPORTER.md) | Battlemap image → map YAML (tile-wise VLM; multi-floor pages split automatically) |
| [VTT_3D.md](VTT_3D.md) | Three.js sibling VTT at `/3d` (JSON `/map_state`, extruded tabletop, campaign `vtt3d.yml`) |
| [CHANGELOG](CHANGELOG_llm_support_merge.md) | Merge changelog from `llm_support` → `master` (210 commits) |

### Skills (`.cursor/skills/`)

| Skill | Purpose |
|-------|---------|
| [n20-add-spell](../.cursor/skills/n20-add-spell/SKILL.md) | End-to-end checklist for adding a spell (engine + VTT visuals) |
| [n20-import-battlemap](../.cursor/skills/n20-import-battlemap/SKILL.md) | **Prefer** when battlemap art already exists: image → map YAML |
| [n20-add-sidekick](../.cursor/skills/n20-add-sidekick/SKILL.md) | Campaign sidekick NPCs, join tags, Tasha pack opt-in |

## Combat & Rules

| Document | Purpose |
|----------|---------|
| [RULESETS.md](RULESETS.md) | Campaign-scoped 5e 2014 / 2024 rulesets and content overlays |
| [REACTIONS.md](REACTIONS.md) | How reactions are offered, ordered and resolved (reference) |
| [UNDO_SYSTEM.md](UNDO_SYSTEM.md) | Takeback journal over live world state + deterministic dice seeds |
| [BATTLE_SCRIPTS.md](BATTLE_SCRIPTS.md) | Declarative auto-starting battle scripts (barriers, hazards, messages) |
| [BATTLE_STATISTICS.md](BATTLE_STATISTICS.md) | End-of-combat statistics reports |
| [COMBAT_COMMUNICATION.md](COMBAT_COMMUNICATION.md) | AI battle callouts, strategist plans, morale and battle psychology |
| [TACTICAL_BASELINE.md](TACTICAL_BASELINE.md) | `generic@1` heuristic baseline scores |
| [ENCOUNTER_SIM.md](ENCOUNTER_SIM.md) | Seeded Monte Carlo encounter simulation runner |
| [ELEVATION.md](ELEVATION.md) | Per-square elevation, cliffs, ramps, jumps and falls |
| [MOUNTED_COMBAT.md](MOUNTED_COMBAT.md) | Mounted combat: controlled/uncontrolled mounts, rider rules |
| [UNSEEN_TARGETS.md](UNSEEN_TARGETS.md) | Unseen attackers and targets (blind attacks, sensed squares) |
| [POCKET_DIMENSIONS.md](POCKET_DIMENSIONS.md) | Rope Trick, Maze and dynamically generated pocket dimensions |
| [TELEPORT_DESTINATIONS.md](TELEPORT_DESTINATIONS.md) | Teleport spell destination database and familiarity outcomes |
| [DND_5E_2014_PROGRESSION.md](DND_5E_2014_PROGRESSION.md) | XP and milestone/campaign-gated progression modes |

## Webapp & VTT

| Document | Purpose |
|----------|---------|
| [DM_NOTES.md](DM_NOTES.md) | Play-time DM-only map pins (invisible to PCs and NPCs) |
| [NOTEBOOK.md](NOTEBOOK.md) | Player/campaign notes, journals, files (SQLite; not tied to a PC) |
| [MAP_SETS.md](MAP_SETS.md) | Named map groups sharing one player POV world |
| [MAP_STACKS.md](MAP_STACKS.md) | Multi-floor map stacks in shared world coordinates |
| [MAP_ANNOTATIONS.md](MAP_ANNOTATIONS.md) | Map landmarks and annotations for NPC navigation/LLM context |
| [MERCHANT_TRADING.md](MERCHANT_TRADING.md) | NPC merchant trading with discounts and sessions |
| [PICKPOCKET.md](PICKPOCKET.md) | Pickpocket mechanics |
| [STEAL_DETECTION.md](STEAL_DETECTION.md) | Automatic NPC steal detection and in-character reactions |
| [DESCRIBE_WHAT_I_SEE.md](DESCRIBE_WHAT_I_SEE.md) | NPC visual-description phrases during conversations |
| [SAVE_SERIALIZATION.md](SAVE_SERIALIZATION.md) | Save/load serialization and self-reference cycles |
| [PERFORMANCE_OPTIMIZATIONS.md](PERFORMANCE_OPTIMIZATIONS.md) | Render/POV performance caches (light memo, entity squares, etc.) |
| [PERFORMANCE_TELEMETRY.md](PERFORMANCE_TELEMETRY.md) | Performance telemetry hooks |
| [STACK_RENDERING_PERFORMANCE.md](STACK_RENDERING_PERFORMANCE.md) | Map-stack rendering performance notes |

## AI & LLM

| Document | Purpose |
|----------|---------|
| [AI_CONFIG.md](AI_CONFIG.md) | `.ai.yaml` providers, combat controllers, per-NPC AI overrides |
| [JEV_NPC_BATTLE_AI.md](JEV_NPC_BATTLE_AI.md) | JEV "System One" NPC battle AI |
| [S1_LOCAL.md](S1_LOCAL.md) | Local trainable JEV-style battle model (`s1_local/`) |
| [PLAYER_INSTRUCTIONS.md](PLAYER_INSTRUCTIONS.md) | Step-by-step player instructions via System One |
| [CONVERSATION_RAG.md](CONVERSATION_RAG.md) | Entity RAG handler, NPC conversation flow, context management |

## Voice / TTS

| Document | Purpose |
|----------|---------|
| [TTS_PROVIDERS.md](TTS_PROVIDERS.md) | Text-to-speech providers |
| [TTS_DELIVERY.md](TTS_DELIVERY.md) | TTS delivery modes and the vLLM-Omni streaming sidecar |
| [TTS_VLLM_OMNI_SPIKE.md](TTS_VLLM_OMNI_SPIKE.md) | vLLM-Omni integration spike notes |
| [COSYVOICE_INSTALL.md](COSYVOICE_INSTALL.md) | CosyVoice installation |
| [tts_voice_recommendations.md](tts_voice_recommendations.md) | Voice profile recommendations |

## Content & Campaigns

| Document | Purpose |
|----------|---------|
| [SRD_REFERENCE.md](SRD_REFERENCE.md) | Local SRD 5.1 / 5.2.1 PDF + extracted text reference |
| [ATTRIBUTION_SRD.md](ATTRIBUTION_SRD.md) | SRD content attribution (CC BY 4.0) |
| [EXPANSION_PACKS.md](EXPANSION_PACKS.md) | Non-SRD expansion pack wiring (2024 PHB, Tasha's, Xanathar's) |
| [CAMPAIGN_ASSET_GENERATOR.md](CAMPAIGN_ASSET_GENERATOR.md) | AI asset generation for campaigns |
| [MAP_IMAGE_GENERATOR.md](MAP_IMAGE_GENERATOR.md) | Map image generation |
| [DUNGEON_GENERATOR.md](DUNGEON_GENERATOR.md) | Procedural dungeon generation |
| [ADVENTURE_RECOMMENDATIONS.md](ADVENTURE_RECOMMENDATIONS.md) | Adventure recommendations |
| [ADVENTURE_WILD_SHEEP_CHASE.md](ADVENTURE_WILD_SHEEP_CHASE.md) | Wild Sheep Chase adventure notes |
| [OUTCASTS_PATH_STORY.md](OUTCASTS_PATH_STORY.md) | Outcasts path: story content |
| [OUTCASTS_PATH_MAGIC.md](OUTCASTS_PATH_MAGIC.md) | Outcasts path: magic content |
| [TORTLE_RACE.md](TORTLE_RACE.md) | Tortle race implementation |

## Infrastructure & CI

| Document | Purpose |
|----------|---------|
| [REPOSITORY_SPLIT.md](REPOSITORY_SPLIT.md) | Repository structure (engine / webapp / campaigns submodules) |
| [GITHUB_CI.md](GITHUB_CI.md) | GitHub Actions CI setup (deploy keys, engine job sizing) |
| [GITLAB_CI.md](GITLAB_CI.md) | Self-hosted GitLab pipeline (replaces Auto DevOps) |
| [TEST_MEMORY_DIAGNOSTICS.md](TEST_MEMORY_DIAGNOSTICS.md) | Test memory diagnostics |
| [COVERAGE_IMPROVEMENT_PLAN.md](COVERAGE_IMPROVEMENT_PLAN.md) | Coverage improvement plan |
| [RELEASE_AUDIT_n20-webapp.md](RELEASE_AUDIT_n20-webapp.md) | Release audit notes for the n20-webapp split |

## Architecture Documents

### Web Application
- **WEBAPP_BLUEPRINTS.md** — Blueprint map, helper modules, parity harness, wiring checklist
- **VTT_3D.md** — Three.js VTT at `/3d`, `GET /map_state`, camera/controls
- **MCP.md** — Streamable HTTP MCP for Cursor/Claude (DM tools on a running instance)
- **DM_NOTES.md** — Play-time DM-only map pins (not landmarks)
- **NOTEBOOK.md** — Player/campaign notes and journals (SQLite, folders, sharing)
- **CONVERSATION_RAG.md** — Entity RAG handler, NPC conversation flow, context management

### Game Engine
- **AGENTS.md** — Core patterns, battle loop, LLM controller, spell/class extension points
- **CAMPAIGN_BUILDING.md** — YAML-driven resource creation, map editing, entity design
- **BATTLEMAP_IMPORTER.md** — Tile-wise VLM import from battlemap images

## Developer Workflows

### Running the Webapp
```bash
# Development
cd webapp && python -m flask run

# Production with gunicorn + ngrok (see AGENTS.md for full tmux setup)
cd webapp && TEMPLATE_DIR=../user_levels/<level> gunicorn --worker-class eventlet --workers 1 --bind 0.0.0.0:5001 --timeout 120 app:app
```

### Testing
```bash
# Python tests
pytest
pytest -n auto  # parallel

# JavaScript tests
npm install && npx jest

# Parity tests (after route moves)
python scripts/generate_baseline_artifacts.py
pytest tests/webapp/test_*_parity.py
```

GitHub Actions runs the same suites (`python-tests.yml`, `js-tests.yml`); see
[GITHUB_CI.md](GITHUB_CI.md). Self-hosted GitLab runs them via
[`.gitlab-ci.yml`](../.gitlab-ci.yml). See [GITLAB_CI.md](GITLAB_CI.md).

### MCP Tool Surface

External hosts (Cursor, Claude Code) use Streamable HTTP JSON-RPC:

```
POST /mcp
Authorization: Bearer <N20_MCP_DM_TOKEN>
```

Legacy REST (in-app LLM) is unchanged: `GET /mcp/manifest`, `GET /mcp/tools/list`, `POST /mcp/tools/call`. Full setup: [MCP.md](MCP.md).

## Key Directories

| Directory | Contents |
|-----------|----------|
| `natural20/` | Core engine (session, battle, entity, controllers, actions) |
| `natural20/actions/` | Action implementations (attack, spell, movement, class abilities) |
| `natural20/entity_class/` | Character class mixins (Fighter, Rogue, Wizard, etc.) and data-driven classes |
| `natural20/spell/` | Spell class implementations |
| `n20-webapp/webapp/` | Flask web application, blueprints, templates, static assets |
| `n20-webapp/webapp/mcp/` | MCP tool surface implementation |
| `n20-webapp/client-3d/` | Three.js 3D VTT client |
| `templates/` | YAML-driven resources (maps, characters, NPCs, spells, items) |
| `expansion_packs/` | Opt-in third-party packs (e.g. Tasha’s sidekicks); not SRD |
| `user_levels/` | Campaign folders (Wild Sheep Chase, PVP, etc.) |
| `benchmarks/` | Encounter-sim scenarios and suite files |
| `s1_local/` | Local trainable JEV-style battle model |
| `tests/` | Test suite (pytest + Jest) |
| `scripts/` | Utility scripts (baseline generation, importers, asset tools) |

## Environment Variables

| Variable | Purpose | Default |
|----------|---------|---------|
| `LLM_PROVIDER` | LLM backend (ollama/openai/anthropic/llama_cpp/jev/mock) | `ollama` |
| `BATTLE_LLM_PROVIDER` | Battle decision provider (`jev`) | DM provider |
| `OLLAMA_BASE_URL` | Ollama endpoint URL | `http://localhost:11434` |
| `OLLAMA_MODEL` | Ollama model name | — |
| `TYPESAFE_API_KEY` | Jev (TypeSafe "System One") API key (provider `jev`) | — |
| `TYPESAFE_BASE_URL` | Jev API endpoint | `https://api.typesafe.ai` |
| `TYPESAFE_MODEL` / `TYPESAFE_DEFAULT_MODEL` | Jev model name | `jev-latest` |
| `JEV_TIMEOUT` | Jev request timeout (seconds) | `8` |
| `OPENAI_API_KEY` | OpenAI API key | — |
| `ANTHROPIC_API_KEY` | Anthropic API key | — |
| `N20_MCP_URL` | External MCP bridge URL | — |
| `N20_MCP_DM_TOKEN` | MCP auth shared secret | — |
| `N20_LLM_PROMPT_MAX_CHARS` | Prompt truncation limit | — |
| `TEMPLATE_DIR` | Campaign template directory | `../templates` |
| `CORS_ORIGINS` | Allowed CORS origins | — |