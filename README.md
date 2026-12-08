# natural_20.py — D&D 5e Game Engine for AI Research

A Dungeons and Dragons 5th edition game engine that can be used for AI-related research.

This project provides a complete [Gymnasium](https://gymnasium.farama.org/) compatible environment for performing AI research on the Dungeons and Dragons 5th edition RPGs. It includes a full virtual tabletop (VTT) with LLM-powered NPC and DM interactions.

## Table of Contents

- [Project Overview](#project-overview)
- [Repository Structure](#repository-structure)
- [Disclaimer](#disclaimer)
- [Features](#features)
- [Character Classes](#character-classes)
- [Installation](#installation)
- [Quickstart](#quickstart)
- [Samples](#samples)
- [Visual Effects](#visual-effects)
- [Dice Rolls](#dice-rolls)
- [Running the Webapp](#running-the-webapp)
- [LLM Configuration](#llm-configuration)
- [LLM NPC Controller (MCP)](#llm-npc-controller-mcp)
- [Running Tests](#running-tests)
- [Observation and Action Spaces](#observation-and-action-spaces)
- [Environment Initialization Options](#environment-initialization-options)
- [Citation](#citation)
- [Documentation](#documentation)

---

## Project Overview

natural_20.py is a complete D&D 5e simulation engine with:

It is the actively maintained successor to the original Ruby-based [jedld/natural_20](https://github.com/jedld/natural_20) project, which is now deprecated.

- **Core simulation**: Map rendering, line of sight, cover computation, elevation, turn-based battle system
- **AI research**: Gymnasium-compatible environments for reinforcement learning and LLM agents
- **Web VTT**: Full-featured virtual tabletop with real-time multiplayer support and a sibling Three.js 3D client
- **LLM Integration**: Multi-provider LLM support (OpenAI, Anthropic, Ollama, llama.cpp, JEV System One) for DM conversations, NPC interactions, and combat decisions

## Repository Structure

This repository uses **git submodules** to separate the engine from the VTT and campaign content:

| Path | Remote | Role |
|------|--------|------|
| `natural20/` | — | Core engine (Python package) |
| `templates/` | — | SRD templates (spells, items, classes, maps) |
| `n20-webapp/` | `n20-webapp.git` | Flask VTT, static assets, web tests |
| `user_levels/` | `n20-campaigns.git` | Campaign YAML, maps, assets (audio via Git LFS) |

Clone with submodules:

```bash
git clone --recurse-submodules git@github.com:jedld/natural_20.py.git
cd natural_20.py
git lfs install
git -C user_levels lfs pull
pip install -e .
pip install -e "./n20-webapp[dev]"
cd n20-webapp && npm install && cd ..
```

Existing clone:

```bash
git submodule update --init --recursive
git -C user_levels lfs pull
```

For the full repository layout guide, see [docs/REPOSITORY_SPLIT.md](docs/REPOSITORY_SPLIT.md).

### Expansion packs (not published)

`expansion_packs/` holds YAML for non-SRD sourcebooks (2024 PHB, Tasha's,
Xanathar's). That content is paid third-party material and is **not tracked
in this public repository** — it is git-ignored and lives only on the
private GitLab mirror (`natural20.gitlab`) and in local checkouts. To work
with packs locally, fetch them from a private-remote clone and copy the
`expansion_packs/` directory into your working tree. The engine resolves
packs from a campaign's `index.json` `expansion_packs` entries and simply
skips missing packs, so a public clone loads and runs SRD content normally;
the few pack-dependent tests (marked with
`tests.ranger_spell_helpers.missing_packs`) skip themselves automatically.
Keep SRD/public-domain content in `templates/` instead.

## Disclaimer

This library is an independent research project for AI research. The developers and researchers in this project are in no way affiliated with Wizards of the Coast or Hasbro. D&D is a registered trademark of Wizards of the Coast. This project only includes content from the System Reference Document (SRD). Abilities outside the SRD from official published sources may be included for research purposes but are clearly marked.

## Features

- **D&D 5e Simulation**: Complete map system with line of sight, cover computation, terrain effects, per-square elevation (cliffs, ramps, falls), and campaign-selectable **2014 or 2024 rules** (`game.yml` `ruleset:`, see [docs/RULESETS.md](docs/RULESETS.md))
- **Character Classes**: Fighter, Rogue, Cleric, Mage (Wizard), Paladin, Barbarian, Bard, Druid, Sorcerer, Warlock, Ranger, Monk — plus data-driven YAML-only classes
- **Race System**: Dragonborn, dwarf, elf, gnome, goliath, halfling, half-orc, human, kender, tabaxi and tiefling with racial abilities
- **Weapons & Spells**: Full SRD weapon and spell systems with customizable AoE effects (cones, cubes, spheres, walls) and persistent spell zones (Spike Growth, Flaming Sphere, Spirit Guardians)
- **Battle System**: Turn-based combat with initiative, legendary actions, opportunity attacks, rest mechanics, and reaction windows (Counterspell, Shield, weapon-hit spells, Mantle of Inspiration reaction-step windows)
- **Ready Action**: Hold an action behind a perceivable trigger; it fires reactively mid-round
- **Mounted Combat**: Controlled and uncontrolled mounts, rider rules, and mounted reaction handling ([docs/MOUNTED_COMBAT.md](docs/MOUNTED_COMBAT.md))
- **Takeback / Undo**: An in-memory journal over the live world state — rewind a single action, the current turn, or any earlier step (DM), with **deterministic seeded dice** (`game.yml` `dice_seed:`) so a rewind followed by the same choices replays identically ([docs/UNDO_SYSTEM.md](docs/UNDO_SYSTEM.md))
- **Battle Scripts**: Declarative, campaign-authored map automation that auto-starts battles and runs barriers, recurring hazards, and messages ([docs/BATTLE_SCRIPTS.md](docs/BATTLE_SCRIPTS.md))
- **LLM-Powered NPCs**: Multi-provider LLM integration for NPC conversations and combat decisions; the JEV "System One" decision model for battle brains; in-battle callouts, morale, and battle psychology ([docs/COMBAT_COMMUNICATION.md](docs/COMBAT_COMMUNICATION.md))
- **Web VTT**: Full-featured virtual tabletop with real-time multiplayer, character builder, inventory management, sidekicks, merchant trading, notebook/journal, DM notes, teleport-destination database, and a DM console with battle pacing and an AI Settings panel
- **3D VTT Client**: A sibling Three.js tabletop at `/3d` with draped battlemap floors, extruded walls, water, and HeroForge-style token models ([docs/VTT_3D.md](docs/VTT_3D.md))
- **Gymnasium Integration**: Ready-to-use reinforcement learning environments
- **Encounter simulation**: Seeded Monte Carlo reports for a fixed party and monsters ([docs/ENCOUNTER_SIM.md](docs/ENCOUNTER_SIM.md))
- **Entity Registry**: Centralized UID-based entity lookup and serialization
- **Map Sets & Stacking**: Named map groups that share one player POV world, plus multi-level maps with vertical movement
- **Time of Day**: Day/night cycle affecting gameplay
- **TTS Integration**: Text-to-speech for NPC voices with campaign-specific voice profiles and a low-latency vLLM-Omni streaming sidecar

## Character Classes

| Class | Module | Key Features |
|-------|--------|-------------|
| Fighter | `natural20/entity_class/fighter.py` | Action Surge, Second Wind, fighting styles |
| Rogue | `natural20/entity_class/rogue.py` | Sneak Attack, Cunning Action, Evasion |
| Cleric | `natural20/entity_class/cleric.py` | Spellcasting, Turn Undead, domain abilities |
| Wizard | `natural20/entity_class/wizard.py` | Spellbook, Arcane Recovery, ritual casting |
| Paladin | `natural20/entity_class/paladin.py` | Divine Smite, Lay on Hands, aura abilities |
| Barbarian | `natural20/entity_class/barbarian.py` | Rage, Reckless Attack, Unarmored Defense |
| Bard | `natural20/entity_class/bard.py` | Bardic Inspiration, Magical Secrets, spellcasting |
| Druid | `natural20/entity_class/druid.py` | Wild Shape, spellcasting, druidic lore |
| Sorcerer | `natural20/entity_class/sorcerer.py` | Sorcery Points, Metamagic, spellcasting |
| Warlock | `natural20/entity_class/warlock.py` | Eldritch Blast, Pact Magic, Invocations |
| Ranger | `natural20/entity_class/ranger.py` | Favored Enemy, Spellcasting, Natural Explorer |
| Monk | `natural20/entity_class/monk.py` | Martial Arts, Flurry of Blows, Step of the Wind |

Classes without a Python mixin run from YAML alone as **data-driven classes**
(`natural20/entity_class/data_driven.py`): spellcasting progressions, subclass
features, resource pools, rest effects, and feature actions are declared in
YAML. The artificer (Tasha's) and the 2024 ranger overlay are reference
implementations. See [docs/CAMPAIGN_BUILDING.md](docs/CAMPAIGN_BUILDING.md) →
"Data-driven classes".

## Installation

### Prerequisites

- Python 3.10+
- Node.js 18+ (for webapp JS assets)
- Git LFS (for campaign audio assets)

### Install Dependencies

```bash
# Engine only
pip install -r requirements.txt

# Engine + Webapp (development)
pip install -e .
pip install -e "./n20-webapp[dev]"
cd n20-webapp && npm install && cd ..
```

## Quickstart

Here is a simple example to get started with the gym environment:

```python
from gymnasium import make
from samples.llm_interface import GPT4Interfacer

MAX_EPISODES = 20

# Initialize the environment
env = make("dndenv-v0", root_path="templates", render_mode="ansi")
observation, info = env.reset(seed=42)

# Initialize your language model interfacer
prompt = GPT4Interfacer(debug=True)

# Select an action based on the initial state
action = prompt.select_action_for_state(observation, info)
print(f"Selected action: {action}")

terminal = False
episode = 0
while not terminal and episode < MAX_EPISODES:
    episode += 1
    observation, reward, terminal, truncated, info = env.step(action)
    if not terminal and not truncated:
        print(env.render())
        action = prompt.select_action_for_state(observation, info)
        print(f"Selected action: {action}")

    if terminal or truncated:
        print(f"Reward: {reward}")
        break
```

## Samples

Please see the `samples/` directory for more examples:

| Script | Purpose |
|--------|---------|
| `samples/dnd_dqn.ipynb` | Train an RL agent against rules-based AI |
| `samples/agent_vs_ai.py` | Rules-based AI vs rules-based AI |
| `samples/llm_vs_ai.py` | LLM vs rules-based AI |
| `samples/llm_vs_llm.py` | LLM vs LLM battle |
| `samples/agent_vs_llm.py` | Rules-based AI vs LLM |

DQN training scripts using LLMs (also under `samples/`):

- `samples/DQN_tests_gpt4o.py` — GPT-4o agent training
- `samples/DQN_tests_llama.py` — Local Llama agent training
- `samples/DQN_tests_mistral.py` — Mistral agent training

For local LLM hosting, [VLLM](https://github.com/vllm-project/vllm) is recommended:

```bash
docker run --runtime=nvidia --gpus all -p 8000:8000 -v ~/.cache/huggingface:/root/.cache/huggingface \
       -it vllm --model NousResearch/Meta-Llama-3-8B-Instruct --dtype=auto --api-key token1234
```

## Visual Effects

The web client supports map-wide effects (fog, rain, snow, water) and per-tile fire emitters defined in your map YAML.

### Point Fire Emitters

Point fires are for candles, bonfires, fireplaces, etc. Define them in your map YAML:

```yaml
point_fires:
  - pos: [x, y]            # required tile coordinates
    intensity: 0.0..1.0    # optional, default 0.7
    color: "#ffb347"       # optional hex color, default warm amber
    size_px: 18..48        # optional pixel size; auto-scales if omitted
    speed: 0.5..2.0        # optional flicker speed, default 1.0
    turbulence: 0.0..1.0   # optional randomness, default 0.6
    offset_px: [dx, dy]    # optional pixel offset from tile center
```

### Flame Shapes

Use `shape` to control flame characteristics:

- `bonfire` — larger, hotter core and glow
- `campfire` or `circular` — round campfire glow
- `candle` — tall, thin flame
- `fireflies` — cluster of flickering fireflies around the point

```yaml
point_fires:
  - pos: [9, 8]
    shape: bonfire
    intensity: 1.0
    color: "#ff7a2b"
  - pos: [2, 3]
    shape: candle
    intensity: 0.3
  - pos: [6, 4]
    shape: fireflies
    intensity: 0.6
    color: "#ffe99a"
    spread_px: 28
    fly_count: 8
```

Notes:
- Point fires are automatically sent to clients on map load/switch
- They render relative to tile centers and respect Fog of War
- They appear under tokens/objects and above the background image

### Performance and Disabling Effects

- Toggle with the "Effects: On/Off" button in the web client
- Preference saved in `localStorage` under key `vtt.effects.enabled`
- When disabled, running effects stop and future effects are ignored

## Environment and Setup

Map building and customization is done through `.yml` files. The `templates/` directory contains a complete game setup including NPCs, races, character sheets, maps, and more.

Campaign-specific configurations go in `user_levels/<campaign>/`. See [docs/CAMPAIGN_BUILDING.md](docs/CAMPAIGN_BUILDING.md).

## Dice Rolls

natural_20.py includes a complete D&D dice roll simulator that can be used standalone.

### DieRoll Class Usage

The `DieRoll` class handles dice rolls with advantage/disadvantage, critical hits, and language-aware output.

```python
from natural20.die_roll import DieRoll

# Single d20
result = DieRoll.roll('1d20').result()

# Multiple dice with modifier
result = DieRoll.roll('2d6+2').result()

# Advantage / Disadvantage
adv_roll = DieRoll.roll('1d20', advantage=True)
dis_roll = DieRoll.roll('1d20', disadvantage=True)

# Critical hit (double dice)
critical_roll = DieRoll.roll('1d6', crit=True)

# Expected value
expected = DieRoll.roll('1d6+2').expected()

# Probability
probability = DieRoll.roll('1d20+5').prob(10)

# Complex roll with advantage
complex_roll = DieRoll.roll('2d20', advantage=True)
for roll_pair in complex_roll.rolls:
    print(f"Roll pair: {roll_pair} -> Chosen: {max(roll_pair)}")

# Check for specific conditions
contains_max = any(roll == complex_roll.die_sides for roll in complex_roll.rolls)
```

## Running the Webapp

### Development Mode

The simplest way to run the webapp is from the repository root:

```bash
# Defaults to wild_sheep_chase campaign
./start_web.sh

# Specify a campaign
./start_web.sh death_house
./start_web.sh wild_sheep_chase
./start_web.sh pvp

# Or use the submodule launcher directly
./n20-webapp/start_web.sh wild_sheep_chase

# Optional startup flags (accepted before or after the campaign argument):
#   --reset  wipe persisted save state at boot (saves, campaign logs,
#            notebook + attachments, NPC memories) so the campaign starts fresh
#   --edit   DM sessions start in campaign edit mode after login
./start_web.sh wild_sheep_chase --reset
./start_web.sh --edit --reset death_house
#   --new    create the campaign (index.json, game.yml, one empty map, DM login
#            dm/admin) if it doesn't exist yet, then boot it
./start_web.sh --new --edit my_campaign            # slug -> user_levels/my_campaign
./n20-webapp/start_web.sh --new ../user_levels/x   # paths are relative to your cwd
```

The dev server runs on port 5001 by default (`http://localhost:5001`).

### Production Mode (Gunicorn)

```bash
N20_USE_GUNICORN=1 ./start_web.sh user_levels/death_house
```

Or standalone:

```bash
N20_USE_GUNICORN=1 ./n20-webapp/start_web.sh ../user_levels/death_house
```

### Remote Access via ngrok (in tmux)

1. Create tmux session:
   ```bash
   tmux new-session -d -s n20
   ```

2. Start the webapp in the session:
   ```bash
   tmux send-keys -t n20 './start_web.sh death_house' Enter
   ```

3. Split and start ngrok:
   ```bash
   tmux split-window -t n20 -v
   tmux send-keys -t n20.1 'ngrok http 5001' Enter
   ```

4. Get the ngrok URL:
   ```bash
   tmux capture-pane -t n20.1 -p
   ```

5. Attach to view:
   ```bash
   tmux attach -t n20
   ```

### Docker

```bash
cd n20-webapp
docker build -t n20-webapp .
docker run --env-file webapp/.env \
  -e TEMPLATE_DIR=/campaigns/wild_sheep_chase \
  -v /path/to/user_levels:/campaigns:ro \
  -p 5001:5001 n20-webapp
```

### Login Credentials

Login details are defined in each campaign's `index.json`. For the bundled templates, the DM login is `dm/admin`. Character logins are listed in `user_levels/<campaign>/index.json`.

### Webapp Architecture

The webapp uses a Flask Blueprint architecture for modular route organization. See [docs/WEBAPP_BLUEPRINTS.md](docs/WEBAPP_BLUEPRINTS.md) for the full blueprint map and conventions.

### Web Assets

```bash
cd n20-webapp
npm run build:assets      # minify JS/CSS -> *.min.js / *.min.css + manifest.assets.json
npm run optimize:images   # tiered raster passes (general 1024px, UI icons 256px, large assets 512px)
npm run optimize:assets   # both
```

Production serves the minified bundles when `FLASK_ENV=production` or
`N20_USE_MINIFIED_ASSETS=1` is set; templates request assets through
`asset_url(...)` so cache-busting via `manifest.assets.json` is automatic.

## LLM Configuration

The webapp supports multiple LLM providers for the DM chatbot and NPC conversations.

### Supported Providers

| Provider | Models | Requirements |
|----------|--------|-------------|
| **OpenAI** | GPT-4o, GPT-4, GPT-3.5 | API key |
| **Anthropic** | Claude 3/3.5 Sonnet | API key |
| **llama.cpp** | Any GGUF model | Local server (OpenAI-compatible) |
| **Ollama** | Gemma, Llama, Mistral, etc. | Local Ollama instance |
| **JEV (System One)** | TypeSafe decision model | `pip install typesafe-sdk`, API key |
| **Mock** | N/A | None (testing only) |

The three AI roles are configured independently — **DM** (narration/chat),
**NPC** (conversation), and **battle** (combat decisions) — each can point at a
different provider. `n20-webapp/webapp/env.example` shows a recommended split:
llama.cpp for DM narration, a fast Gemma endpoint for NPC dialogue, and JEV for
battle decisions.

### Quick Configuration

1. Copy the example environment file:
   ```bash
   cp n20-webapp/webapp/env.example n20-webapp/webapp/.env
   ```

2. Edit `.env` with your preferred configuration:
   ```bash
   # OpenAI
   LLM_PROVIDER=openai
   OPENAI_API_KEY=your_api_key_here
   OPENAI_MODEL=gpt-4o-mini

   # llama.cpp (local)
   LLM_PROVIDER=llama_cpp
   LLAMA_CPP_BASE_URL=http://localhost:8011
   LLAMA_CPP_API_KEY=llama-cpp

   # Ollama (local, default)
   LLM_PROVIDER=ollama
   OLLAMA_BASE_URL=http://localhost:11434
   OLLAMA_MODEL=gemma3:27b
   ```

3. Start the application:
   ```bash
   ./start_web.sh wild_sheep_chase
   ```

### Environment Variables

#### CORS Configuration

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `CORS_ORIGINS` | Comma-separated allowed origins | Development-based | No |

**CORS Defaults:**
- **Development**: `http://localhost:5000`, `http://127.0.0.1:5000`, `http://localhost:5001`, `http://127.0.0.1:5001`
- **Production**: AWS ALB domain + wildcard (`*`)

#### LLM Configuration

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `LLM_PROVIDER` | Provider (`ollama`, `openai`, `anthropic`, `llama_cpp`, `jev`, `mock`) | `ollama` | No |
| `OPENAI_API_KEY` | OpenAI API key | — | Yes (for OpenAI) |
| `OPENAI_MODEL` | OpenAI model name | `gpt-4o-mini` | No |
| `OPENAI_BASE_URL` | Custom OpenAI endpoint | `https://api.openai.com/v1` | No |
| `ANTHROPIC_API_KEY` | Anthropic API key | — | Yes (for Anthropic) |
| `ANTHROPIC_MODEL` | Anthropic model name | `claude-3-5-sonnet-20241022` | No |
| `LLAMA_CPP_BASE_URL` | llama.cpp server URL | `http://localhost:8011` | No |
| `LLAMA_CPP_MODEL` | llama.cpp model name | first available | No |
| `LLAMA_CPP_API_KEY` | llama.cpp API key | `llama-cpp` | No |
| `OLLAMA_BASE_URL` | Ollama server URL | `http://localhost:11434` | No |
| `OLLAMA_MODEL` | Ollama model name | `gemma3:27b` | No |
| `BATTLE_LLM_PROVIDER` | Battle decision provider (`jev`) | DM provider | No |
| `TYPESAFE_API_KEY` | JEV API key | — | Yes (for JEV) |
| `TYPESAFE_BASE_URL` | JEV endpoint (or a local `s1_local` server) | `https://api.typesafe.ai` | No |
| `TYPESAFE_MODEL` | JEV model name | `jev-latest` | No |

#### NPC LLM (Separate Provider for Conversations)

Optional: run a dedicated fast/cheap model for NPC conversations while keeping the DM on a larger model.

| Variable | Description | Default |
|----------|-------------|---------|
| `NPC_LLM_ENABLED` | Enable dedicated NPC LLM | `1` (enabled) |
| `NPC_LLM_PROVIDER` | Provider (`ollama`, `openai`, `anthropic`, `llama_cpp`, `mock`) | Inherits DM provider |
| `NPC_MODEL` / `NPC_OLLAMA_MODEL` | NPC model name | Inherits DM model |
| `NPC_BASE_URL` / `NPC_OLLAMA_BASE_URL` | NPC server URL | Inherits DM URL |
| `NPC_API_KEY` / `NPC_OLLAMA_API_KEY` | NPC API key | Inherits DM key |
| `N20_NPC_BACKGROUND_LLM` | Skip NPC LLM for background ticks | `1` (enabled) |

**NPC Context Budget** (auto-compacts conversation history):
- `N20_NPC_CONTEXT_SIZE` / `N20_LLM_CONTEXT_SIZE` — context window size
- `N20_LLM_CONTEXT_AUTO_DETECT=1` — auto-detect from provider API
- `N20_LLM_CONTEXT_SAFETY_MARGIN` — reserved tokens (default: 512)
- `N20_LLM_CONTEXT_COMPACT_PCT` — compact threshold (default: 85%)
- `N20_NPC_CONTEXT_KEEP_RECENT_TURNS` — keep recent turns (default: 6)

DM override at runtime: `POST /ai/set-context-window` with `{"context_window": 32768, "target": "npc"}`.

#### AI Settings Panel (`.ai.yaml`)

The DM Console → **AI Settings** panel (DM only) configures every AI subsystem
from one place and persists to `<campaign>/.ai.yaml`: provider endpoints per
role (DM / NPC conversation / battle decisions), which NPCs use the
deterministic `ai` controller vs an LLM vs manual control, NPC conversation and
autonomous-task AI, sidekick defaults, and per-NPC overrides keyed by entity.
Both `.ai.yaml` files are git-ignored (they may hold keys; prefer
`api_key_env`). Precedence: `<campaign>/.ai.yaml` → legacy `game.yml` /
`index.json` → `n20-webapp/webapp/.ai.yaml` (path override
`N20_AI_CONFIG_PATH`) → environment variables. See
[docs/AI_CONFIG.md](docs/AI_CONFIG.md) and
[docs/LLM_SETUP.md](docs/LLM_SETUP.md) for the end-to-end guide.

#### Battle Decisions with JEV (System One)

A *decision* model (not a prose generator) can run the combat brains while DM
narration and NPC dialogue stay on a generative model:

```bash
BATTLE_LLM_PROVIDER=jev            # initialize the battle provider from env
TYPESAFE_API_KEY=your_key_here
TYPESAFE_BASE_URL=https://api.typesafe.ai   # optional endpoint override
TYPESAFE_MODEL=jev-latest                     # optional model override
```

With `BATTLE_LLM_PROVIDER` unset, "llm" battle controllers use the DM provider.
The engine ships `s1_local/`, a small fully local trainable JEV-style decision
model that speaks the same HTTP protocol — point `TYPESAFE_BASE_URL` at it and
the engine does not change ([docs/S1_LOCAL.md](docs/S1_LOCAL.md)). See
[docs/JEV_NPC_BATTLE_AI.md](docs/JEV_NPC_BATTLE_AI.md).

#### MCP Bridge

| Variable | Description | Default |
|----------|-------------|---------|
| `N20_MCP_URL` | External MCP server URL for action selection | — |
| `N20_MCP_DM_TOKEN` | Shared secret for unauthenticated MCP tool access | — |
| `N20_LLM_PROMPT_MAX_CHARS` | Max prompt length before truncation | — |

## LLM NPC Controller (MCP)

Drive NPCs with a language model via the built-in LLM controller. Works in both auto battles and manual initiative mode.

### Controller Selection

In the initiative window, each entity has a Controller dropdown: **M** (manual
DM web controller), **AI** (heuristic, policy `generic@1`), **LLM**
(`LlmMcpController`), and **H** (hybrid: deterministic tactics with an LLM
strategist layer), plus named **agent bundles** defined in `.ai.yaml`.

To set the campaign default for NPCs, use `.ai.yaml`
(`combat.npc_controller`) or, in a level config (`user_levels/<campaign>/index.json`):

```json
{
  "npc_default_controller": "llm"
}
```

An optional engine-level `TacticalController` (`natural20/tactical_controller.py`)
layers a three-pass tactical evaluator over the heuristics — focus-fire,
concentration-break value, friendly-fire-aware AoE, BFS positioning — with
`story` / `standard` / `tactical_preview` difficulty profiles. It is ideal for
the Gymnasium environment's `custom_controller`. See
[docs/TACTICAL_BASELINE.md](docs/TACTICAL_BASELINE.md).

### Force LLM for All Combat NPCs

```bash
export NPC_LLM_COMBAT_ENABLED=true
./start_web.sh death_house
```

This override takes precedence over `npc_default_controller` from the campaign config.

### MCP Action Bridge

The LLM controller supports an optional MCP-style HTTP tool for action selection:

```bash
export N20_MCP_URL="http://localhost:3000/mcp/choose_action"
```

Request:
```json
{ "prompt": "...state and actions...", "n_actions": 7 }
```

Response:
```json
{ "index": 2 }
```

### MCP Tool Surface

When `N20_MCP_DM_TOKEN` is set, Cursor, Claude Code, and other MCP hosts can manage the running webapp at `POST /mcp` (Streamable HTTP JSON-RPC) with `Authorization: Bearer <value>` or `X-MCP-Token: <value>`. See **[docs/MCP.md](docs/MCP.md)** for client config (HTTP and stdio).

Legacy REST (`GET /mcp/manifest`, `GET /mcp/tools/list`, `POST /mcp/tools/call`) remains for the in-app LLM bridge.

**Tool Catalogue:**

| Category | Tools |
|----------|-------|
| `tools_world` | `world.list_maps`, `world.get_map`, `world.list_entities`, `world.get_entity`, `world.get_battle`, `world.list_npc_types`, `world.list_object_types` |
| `tools_dm` | **HP/status**: `dm.set_hp`, `dm.heal`, `dm.damage`, `dm.add_status`, `dm.remove_status`, `dm.set_property`. **Inventory/resources**: `dm.add_item`, `dm.remove_item`, `dm.equipment`, `dm.set_resource`. **Progression**: `dm.award_xp`, `dm.grant_level_up`. **Spawning**: `dm.spawn_npc`, `dm.spawn_npc_near`, `dm.spawn_object`, `dm.spawn_object_near`, `dm.remove_entity`, `dm.undo_remove_entity`, `dm.library`. **Battle**: `dm.battle_admin`, `dm.battle_script`, `dm.set_controller`, `dm.configure_group_relationship`, `dm.rest`, `dm.npc_long_rest_simulation`. **World/UI**: `dm.teleport`, `dm.teleport_destination`, `dm.map_set`, `dm.map_settings`, `dm.map_landmark`, `dm.note`, `dm.notebook`, `dm.illumination`, `dm.sound`, `dm.effect`, `dm.token_model`, `dm.sidekick`. **Meta**: `dm.save_load`, `dm.undo`, `dm.advance_time`, `dm.ai_config`, `dm.npc_memory`, `dm.user_admin` |
| `tools_actions` | `actions.list_available`, `actions.execute`, `actions.move`, `actions.end_turn`, `actions.start_battle`, `actions.end_battle`, `actions.instruction` |
| `tools_npc` | `npc.get_location`, `npc.query_area` (spatial awareness for the NPC LLM) |

For the complete tool catalogue with per-tool parameters, see
[AGENTS.md](AGENTS.md).

## Running Tests

### Python Tests

```bash
# Run all tests
pytest

# Run specific test
pytest tests/test_gym.py::TestGym::test_reset

# Parallel runs
pytest -n auto
```

### JavaScript Tests (webapp/engine.js)

```bash
cd n20-webapp
npm install --no-audit --no-fund
npx jest --runInBand --colors
npm run test:coverage
```

### Webapp Endpoint Parity Tests

After any webapp route changes, run:

```bash
python scripts/generate_baseline_artifacts.py
pytest tests/webapp/test_*_parity.py
```

### CI

GitHub Actions runs JS and Python tests on pushes and PRs (`python-tests.yml`, `js-tests.yml`). JS tests include coverage reporting.

Self-hosted GitLab uses [`.gitlab-ci.yml`](.gitlab-ci.yml) (same jobs). That file replaces Auto DevOps, which fails when Container Registry is off (`invalid tag "/master:<sha>"`). See [docs/GITLAB_CI.md](docs/GITLAB_CI.md).

## Observation and Action Spaces

### Observation Space

The observation is a dictionary with:

| Key | Shape | Description |
|-----|-------|-------------|
| `map` | `(viewport_size, viewport_size, 5)` | Game map array |
| `turn_info` | `(3,)` | Turn information |
| `conditions` | `(8,)` | Player conditions |
| `player_ac` | `(1,)` | Player armor class |
| `player_equipped` | `(5,)` | Equipped items |
| `enemy_ac` | `(1,)` | Enemy armor class |
| `health_pct` | `(1,)` | Player health percentage |
| `health_enemy` | `(1,)` | Enemy health percentage |
| `enemy_reactions` | `(1,)` | Enemy reactions |
| `enemy_conditions` | `(8,)` | Enemy conditions |
| `player_type` | `(1,)` | Player type |
| `enemy_type` | `(1,)` | Enemy type |
| `ability_info` | `(8,)` | Player abilities |
| `movement` | `(1,)` | Movement remaining |
| `spell_slots` | `(9,)` | Spell slots by level |
| `is_reaction` | `(1,)` | Whether current action is a reaction |

### Action Space

Tuple containing:

| Element | Shape | Description |
|---------|-------|-------------|
| `action_type` | `(1,)` | Action type identifier |
| `target_position` | `(2,)` | Target coordinates |
| `movement_vector` | `(2,)` | Movement direction |
| `spell_index` | `int` | Spell to cast |
| `item_index` | `int` | Item to use |

## Environment Initialization Options

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `view_port_size` | int | 12 | Viewport size (12x12) |
| `max_rounds` | int | — | Max rounds before auto-end |
| `render_mode` | str | — | Render mode (`ansi`, etc.) |
| `root_path` | str | — | Campaign root path |
| `map_file` | str | — | Specific map file |
| `profiles` | list | — | Hero profiles |
| `enemies` | list | — | Enemy profiles |
| `hero_names` | list/lambda | — | Hero name generator |
| `enemy_names` | list | — | Enemy names |
| `show_logs` | bool | — | Show battle logs |
| `custom_controller` | obj | — | Custom AI controller |
| `custom_agent` | lambda | — | Custom agent function |
| `custom_initializer` | obj | — | Custom initializer |
| `control_groups` | list | — | Agent control groups |
| `damage_based_reward` | bool | — | Damage-based reward function |
| `event_manager` | obj | — | Custom event manager |
| `custom_session` | obj | — | Custom session object |
| `reactions_callback` | func | — | Reaction callback |

## Citation

If you use natural_20.py in your research, please cite the paper describing the environment or the repository itself.

The environment and its LLM-controlled adversary setup are described in:

> **Reinforcement Learning Environment with LLM-Controlled Adversary in D&D 5th Edition Combat**
> Joseph Emmanuel DL Dayo, Michel Onasis S. Ogbinar, Prospero C. Naval Jr
> arXiv:2503.15726 [cs.AI], 2025 — <https://arxiv.org/abs/2503.15726>

BibTeX for the paper:

```bibtex
@article{dayo2025reinforcement,
  title   = {Reinforcement Learning Environment with LLM-Controlled Adversary in D&D 5th Edition Combat},
  author  = {Dayo, Joseph Emmanuel DL and Ogbinar, Michel Onasis S. and Naval, Prospero C.},
  journal = {arXiv preprint arXiv:2503.15726},
  year    = {2025},
  url     = {https://arxiv.org/abs/2503.15726}
}
```

BibTeX for the repository:

```bibtex
@misc{natural_20_py,
  title  = {natural\_20.py: A D\&D 5e Game Engine for AI Research},
  author = {Dayo, Joseph Emmanuel DL and others},
  year   = {2026},
  howpublished = {\url{https://github.com/jedld/natural_20.py}}
}
```

## Documentation

| Document | Description |
|----------|-------------|
| [AGENTS.md](AGENTS.md) | AI agent quick reference and patterns |
| [docs/README.md](docs/README.md) | Full documentation index |
| [docs/LLM_SETUP.md](docs/LLM_SETUP.md) | **LLM + voice setup for the web UI** (conversation LLMs, JEV System One, NPC voice design/TTS) |
| [docs/AI_CONFIG.md](docs/AI_CONFIG.md) | `.ai.yaml` providers, combat controllers, per-NPC AI |
| [docs/JEV_NPC_BATTLE_AI.md](docs/JEV_NPC_BATTLE_AI.md) | JEV "System One" NPC battle AI |
| [docs/S1_LOCAL.md](docs/S1_LOCAL.md) | Local trainable JEV-style battle model |
| [docs/PLAYER_INSTRUCTIONS.md](docs/PLAYER_INSTRUCTIONS.md) | Step-by-step player instructions via System One |
| [docs/CAMPAIGN_BUILDING.md](docs/CAMPAIGN_BUILDING.md) | Campaign creation guide |
| [docs/CAMPAIGN_ASSET_GENERATOR.md](docs/CAMPAIGN_ASSET_GENERATOR.md) | AI asset generation |
| [docs/CONVERSATION_RAG.md](docs/CONVERSATION_RAG.md) | NPC RAG conversation system |
| [docs/DUNGEON_GENERATOR.md](docs/DUNGEON_GENERATOR.md) | Dungeon generation |
| [docs/BATTLEMAP_IMPORTER.md](docs/BATTLEMAP_IMPORTER.md) | **Prefer** when battlemap art already exists: image → map YAML (tile-wise VLM) |
| [docs/MAP_ANNOTATIONS.md](docs/MAP_ANNOTATIONS.md) | Map landmarks and annotations |
| [docs/MAP_IMAGE_GENERATOR.md](docs/MAP_IMAGE_GENERATOR.md) | Map image generation |
| [docs/MAP_SETS.md](docs/MAP_SETS.md) | Party POV worlds (named map sets) |
| [docs/MAP_STACKS.md](docs/MAP_STACKS.md) | Multi-floor map stacks in shared coordinates |
| [docs/MERCHANT_TRADING.md](docs/MERCHANT_TRADING.md) | Merchant trading system |
| [docs/PICKPOCKET.md](docs/PICKPOCKET.md) | Pickpocket mechanics |
| [docs/STEAL_DETECTION.md](docs/STEAL_DETECTION.md) | NPC steal detection |
| [docs/REPOSITORY_SPLIT.md](docs/REPOSITORY_SPLIT.md) | Repository structure |
| [docs/WEBAPP_BLUEPRINTS.md](docs/WEBAPP_BLUEPRINTS.md) | Webapp architecture |
| [docs/CHANGELOG_llm_support_merge.md](docs/CHANGELOG_llm_support_merge.md) | Major merge changelog |
| [docs/TTS_PROVIDERS.md](docs/TTS_PROVIDERS.md) | Text-to-speech providers |
| [docs/TTS_DELIVERY.md](docs/TTS_DELIVERY.md) | TTS delivery modes and the vLLM-Omni streaming sidecar |
| [docs/DESCRIBE_WHAT_I_SEE.md](docs/DESCRIBE_WHAT_I_SEE.md) | NPC visual-description phrases ("describe what you see") |
| [docs/RULESETS.md](docs/RULESETS.md) | Campaign-scoped 5e 2014 / 2024 rulesets and content overlays |
| [docs/REACTIONS.md](docs/REACTIONS.md) | How reactions are offered, ordered and resolved |
| [docs/UNDO_SYSTEM.md](docs/UNDO_SYSTEM.md) | Takeback journal over live world state + deterministic dice seeds |
| [docs/BATTLE_SCRIPTS.md](docs/BATTLE_SCRIPTS.md) | Declarative auto-starting battle scripts |
| [docs/BATTLE_STATISTICS.md](docs/BATTLE_STATISTICS.md) | End-of-combat statistics reports |
| [docs/COMBAT_COMMUNICATION.md](docs/COMBAT_COMMUNICATION.md) | AI battle callouts, strategist plans and morale |
| [docs/TACTICAL_BASELINE.md](docs/TACTICAL_BASELINE.md) | `generic@1` heuristic baseline scores |
| [docs/ENCOUNTER_SIM.md](docs/ENCOUNTER_SIM.md) | Seeded encounter simulation runner |
| [docs/VTT_3D.md](docs/VTT_3D.md) | Three.js 3D tabletop client and token models |
| [docs/ELEVATION.md](docs/ELEVATION.md) | Map elevation, cliffs, ramps and falls |
| [docs/MOUNTED_COMBAT.md](docs/MOUNTED_COMBAT.md) | Mounted combat rules |
| [docs/UNSEEN_TARGETS.md](docs/UNSEEN_TARGETS.md) | Unseen attackers and targets |
| [docs/POCKET_DIMENSIONS.md](docs/POCKET_DIMENSIONS.md) | Rope Trick, Maze and pocket dimensions |
| [docs/TELEPORT_DESTINATIONS.md](docs/TELEPORT_DESTINATIONS.md) | Teleport spell destination database |
| [docs/NOTEBOOK.md](docs/NOTEBOOK.md) | Player/campaign notebook (SQLite; folders, files, sharing) |
| [docs/DM_NOTES.md](docs/DM_NOTES.md) | Play-time DM-only map notes |
| [docs/MCP.md](docs/MCP.md) | Streamable HTTP MCP for Cursor / Claude Code |
| [docs/SAVE_SERIALIZATION.md](docs/SAVE_SERIALIZATION.md) | Save/load serialization and self-reference cycles |
| [docs/DND_5E_2014_PROGRESSION.md](docs/DND_5E_2014_PROGRESSION.md) | XP and milestone progression modes |
| [docs/EXPANSION_PACKS.md](docs/EXPANSION_PACKS.md) | Non-SRD expansion pack wiring |
| [docs/SRD_REFERENCE.md](docs/SRD_REFERENCE.md) | Local SRD 5.1 / 5.2.1 PDF reference |
| [docs/ATTRIBUTION_SRD.md](docs/ATTRIBUTION_SRD.md) | SRD content attribution (CC BY 4.0) |
| [docs/PERFORMANCE_OPTIMIZATIONS.md](docs/PERFORMANCE_OPTIMIZATIONS.md) | Render and POV performance caches |
| [docs/PERFORMANCE_TELEMETRY.md](docs/PERFORMANCE_TELEMETRY.md) | Performance telemetry hooks |
| [docs/GITHUB_CI.md](docs/GITHUB_CI.md) | GitHub Actions CI setup |
| [docs/GITLAB_CI.md](docs/GITLAB_CI.md) | Self-hosted GitLab CI |
