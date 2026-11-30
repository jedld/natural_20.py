# Campaign Asset Generator (Image Gen MCP)

Generate **circular NPC tokens** and **login / title backgrounds** for a Natural20
campaign using the local **Image Gen MCP** server
(`Image Gen MCP (local)`, typically `http://127.0.0.1:8020/mcp`).

Tokens are post-processed with the same circular stamp used by the webapp
character builder (`natural20.image_gen.tokens.make_circular_token` —
256×256, brown ring border, transparent corners).

## Prerequisites

1. Start the Image Gen MCP server (streamable HTTP), e.g. on port 8020.
2. Ensure the GPU has free VRAM (the server returns CUDA OOM if another model
   already filled the card). First `generate_image` call lazy-loads the pipeline.
3. Optional env overrides:
   - `N20_IMAGE_GEN_MCP_URL` / `IMAGE_GEN_MCP_URL` — MCP endpoint
     (default `http://127.0.0.1:8020/mcp`)

**Model notes:** Default active model is often `flux-dev`. Do **not** pass
`aspect_ratio` for FLUX presets (Qwen-only). This tool uses explicit `WxH`
sizes (`1024x1024` tokens, `1280x720` login backgrounds).

## Quick start

```bash
# Probe readiness
python scripts/generate_campaign_assets.py \
  --campaign user_levels/outcasts_path \
  --status

# Preview what would be generated
python scripts/generate_campaign_assets.py \
  --campaign user_levels/outcasts_path \
  --dry-run

# Generate missing NPC tokens + login background
python scripts/generate_campaign_assets.py \
  --campaign user_levels/outcasts_path

# Force regenerate everything (tokens + title art + character portraits)
python scripts/generate_campaign_assets.py \
  --campaign user_levels/outcasts_path \
  --force \
  --portraits \
  --mcp-url http://127.0.0.1:8020/mcp
```

## What gets written

| Asset | Path | Notes |
|-------|------|--------|
| NPC tokens | `assets/token_<kind>.png` | Circular, 256px, ring border |
| NPC scene portraits | `assets/portraits/portrait_<kind>.jpg` | When NPC YAML has `portrait_scene` |
| NPC full-body sheet art | `assets/portraits/full_body_<kind>.jpg` | When NPC YAML has `full_body_scene` or `full_body_image` |
| Login / title | `assets/<login_background>` from `index.json` | e.g. `thyros_cityscape.jpg` |
| PC portraits (optional) | `assets/characters/<name>.png` | `--portraits` |

When `--update-yaml` is on (default), each NPC YAML also gets:

```yaml
token_image: token_whisper.png
```

For NPCs with `portrait_scene` (`tavern`, `market`, `street`, `town`), the tool also writes:

```yaml
profile_image: portraits/portrait_whisper.jpg
```

`Entity.profile_image()` prefers `profile_image` for dialog/info UI; `token_image` is the circular map token.

Optional per-NPC fields:

| Field | Purpose |
|-------|---------|
| `portrait_scene` | Scene key from `asset_prompts.yml` → `scenes` (e.g. `tavern`, `durst_manor`) |
| `full_body_scene` | Scene key for full-body character sheet art (defaults to `portrait_scene`) |
| `full_body_image` | Output path under `assets/` (default `portraits/full_body_<kind>.jpg`) |
| `full_body_prompt` | Override auto full-body diffusion prompt (CLIP-safe; prefer under ~65 words) |
| `full_body_negative_prompt` | Extra negative prompt terms appended when generating full-body art |
| `sheet_images` | Optional gallery entries `{label, image}` shown on the NPC character sheet |
| `image_gallery` | Gallery entries `{id, label, image, description}` for sheet UI and NPC `[PORTRAIT: id]` dialog switching |
| `gallery_prompt` | Per-entry diffusion prompt override (on `image_gallery` items) |
| `gallery_negative_prompt` | Per-entry extra negative prompt terms |
| `gallery_scene` | Scene key from `asset_prompts.yml` when auto-building gallery prompts |
| `outward_appearance` | Physical look used for token/portrait prompts (preferred over `description`) |
| `image_prompt` | Override auto-generated diffusion prompt (keep under ~65 words for CLIP) |

Campaign-wide prompt configuration (keep **out of** `natural20/image_gen/prompts.py`):

| Field | Location | Purpose |
|-------|----------|---------|
| `asset_theme` | `game.yml` | Short mood string appended to prompts (CLIP-safe; not the full story description) |
| `asset_prompts.yml` | campaign root | Token/portrait styles, login art scenes, and named `scenes:` backdrops |

Example `user_levels/<campaign>/asset_prompts.yml`:

```yaml
token_style: fantasy VTT token bust, painterly gothic horror, ...
portrait_style: painterly gothic horror portrait, ...
full_body_style: painterly fantasy full body character art, ...
login_scene: foggy road, decaying manor, ...
character_selection_scene: adventurers outside manor, ...
scenes:
  durst_manor: decaying Victorian interior, candlelight
  barovia_road: foggy Old Svalich Road
```

See `user_levels/death_house/asset_prompts.yml` and `user_levels/wild_sheep_chase/asset_prompts.yml`.
Loader: `natural20.image_gen.campaign_prompt_profile.load_campaign_prompt_profile`.
Generic defaults live in `campaign_prompt_profile.py`; only SRD-wide icon hints stay in `prompts.py`.

`Entity.token_image()` resolves generated tokens under `/assets/`.

## CLI flags

| Flag | Effect |
|------|--------|
| `--tokens` / `--no-tokens` | NPC circular tokens (default on) |
| `--background` / `--no-background` | Login/title image (default on) |
| `--portraits` | Selectable character portraits |
| `--full-body` / `--no-full-body` | NPC full-body sheet images (default on when YAML requests them) |
| `--force` | Overwrite existing files |
| `--dry-run` | Print plan; no MCP calls |
| `--only KIND` | Limit to NPC kind / portrait name (repeatable) |
| `--token-size N` | Output token size (default 256) |
| `--quality low\|medium\|high\|auto` | MCP quality preset |
| `--status` | MCP readiness probe |

## NPC image gallery

Generate additional `image_gallery` JPEGs (character sheet + JRPG `[PORTRAIT: id]` switching):

```bash
# List configured gallery entries
python scripts/generate_npc_gallery_images.py \
  --campaign user_levels/wild_sheep_chase \
  --npc pip_barmaid --list

# Generate entries defined in NPC YAML (uses gallery_prompt per entry)
python scripts/generate_npc_gallery_images.py \
  --campaign user_levels/wild_sheep_chase \
  --npc pip_barmaid \
  --id bedroom_doorway --id bedroom_lounging

# Fully custom one-off image + append to YAML
python scripts/generate_npc_gallery_images.py \
  --campaign user_levels/wild_sheep_chase \
  --npc pip_barmaid \
  --id my_scene \
  --output portraits/pip_my_scene.jpg \
  --label "My Scene" \
  --description "When to use this portrait in dialog." \
  --scene tavern_bedroom \
  --prompt-file prompts/pip_my_scene.txt \
  --negative-file prompts/pip_my_scene_negative.txt \
  --append-yaml --force
```

Per-entry YAML fields on `image_gallery` items: `gallery_prompt`, `gallery_negative_prompt`, `gallery_scene`.

**CLIP limit:** diffusion prompts are trimmed to ~48 words (~60 tokens). Avoid `D&D` (use `DnD` or `fantasy`), long comma chains, and repeating "halfling". Put the most important pose/scene details first. Use `--dry-run` to see word/token estimates.

## Programmatic use

```python
from natural20.image_gen.campaign_assets import generate_campaign_assets

report = generate_campaign_assets(
    "user_levels/outcasts_path",
    mcp_url="http://127.0.0.1:8020/mcp",
    tokens=True,
    background=True,
    force=False,
)
```

Inject a fake generator in tests via `generator=callable`.

Gallery images:

```python
from natural20.image_gen.campaign_assets import generate_npc_gallery_images

report = generate_npc_gallery_images(
    "user_levels/wild_sheep_chase",
    "pip_barmaid",
    entry_ids=["bedroom_doorway"],
    force=False,
)
```

## Item and spell icons

Use `scripts/generate_game_icons.py` to find missing inventory / spell bar / **action bar**
icons and generate them via the same Image Gen MCP server. Generated PNGs are
**optimized in place** by default (PNG compression + optional `.webp` companions).

```bash
# List gaps (no GPU)
python scripts/generate_game_icons.py --root templates --scan-only | head

# Preview prompts
python scripts/generate_game_icons.py --root templates --dry-run --limit 3 \
  --icon-style "flat style icons, bold silhouette, dark vignette"

# Generate missing bundled icons (SRD / template items)
python scripts/generate_game_icons.py --root templates --icon-style "flat style icons"

# Action icons only (webapp/static/actions)
python scripts/generate_game_icons.py --root templates --no-items --no-spells \
  --icon-style "flat style icons"

# Campaign session: campaign-only items write to <campaign>/assets/items
# (SRD items still go to bundled static). `--write-to auto` is the default.
python scripts/generate_game_icons.py --campaign user_levels/death_house

# Force template-item icons into the campaign folder (optional overrides)
python scripts/generate_game_icons.py --campaign user_levels/wild_sheep_chase \
  --write-to campaign --only healing_potion
```

| Flag | Effect |
|------|--------|
| `--icon-style` | Style phrase for every prompt (default: flat style fantasy game icon…) |
| `--items` / `--spells` / `--actions` | Toggle which catalogs to scan (all on by default) |
| `--scan-only` | JSON list of missing icons, no MCP |
| `--write-to auto\|bundled\|campaign` | Item output directory. **auto** (default): campaign-only YAML items → `<campaign>/assets/items`, SRD items → bundled static. Campaign-only items never write to bundled. Spells → `webapp/static/spells`, actions → `webapp/static/actions` |
| `--optimize` / `--no-optimize` | PNG compress after save (default: on) |
| `--webp` | Also emit `.webp` siblings (UI still uses `.png` unless templates are updated) |
| `--only ID` | Limit to one item/spell/action slug (repeatable) |
| `--include-spell-stubs` | Also scan spells.yml "implementation pending" catalogue rows — sheets still render their icon, so the art is worth generating (default: off) |
| `--item-size` / `--spell-size` / `--action-size` | Resize output (default 128px) |
| `--audit-effects` | With `--scan-only`, include runtime `*Effect` class slug audit |
| `--effect-fallback auto\|copy\|placeholder\|mcp\|none` | Effect icon strategy before MCP (default: `auto`) |

Per-entry YAML overrides: `image_prompt` or `icon_prompt` on the item/spell entry.

### Character sheet / builder backgrounds

Wide header backdrops (1024x576 PNG + WebP) live in
`webapp/static/assets/{class,race,class_race}_backgrounds/`. The sheet resolves
them **server-side** (`sheet_background_url` in
`n20-webapp/webapp/blueprints/helpers/asset_utils.py`; see
`docs/WEBAPP_BLUEPRINTS.md` → "Character sheet header backgrounds"), so a
missing file is simply not requested. To fill gaps:

```bash
python scripts/generate_character_backgrounds.py --race air_genasi custom_lineage
python scripts/generate_character_backgrounds.py --class monk --combo ranger:air_genasi
```

Prompts come from `class_background_prompt` / `race_background_prompt` /
`class_race_background_prompt` (`natural20/image_gen/prompts.py`), with
per-class hints in `_CLASS_BACKGROUND_HINTS` and per-race hints in
`_RACE_BACKGROUND_HINTS` — add an entry when a new race ships.

### Map tile effect icons

Active spell/status effects on tokens load ``assets/effect/<slug>.png`` where
``slug`` is ``str(effect).lower()`` from Python effect classes. Mismatched
``__str__`` values (e.g. ``Light (white)``) or missing PNGs cause 404s in the
browser console.

```bash
# Audit slugs + missing PNGs (exit 1 on problems — suitable for CI)
python scripts/audit_effect_assets.py

# Fill gaps without GPU: copy spell_light.png → effect/light.png, else placeholder
python scripts/audit_effect_assets.py --fix-fallback

# Scan missing icons including effect audit JSON
python scripts/generate_game_icons.py --root templates --scan-only --audit-effects 2>/dev/null | tail

# Generate remaining effect icons: spell-art copy/placeholder first, then MCP
python scripts/generate_game_icons.py --root templates --no-items --no-spells --no-actions \
  --effect-fallback auto --icon-style "flat style icons"
```

Runtime discovery lives in ``natural20/image_gen/effect_assets.py``; it walks
``natural20/**/*Effect`` classes, validates tile slugs, and maps fallbacks to
``webapp/static/spells/spell_<slug>.png`` when available.

Action icons are discovered from `natural20/actions` build literals, attack flavor
suffixes (`attack_melee`, …), class-feature buttons (`divine_smite`, `wild_shape`, …),
and `items/objects.yml` interact `buttons` (`interact_open`, `open_chest`, …).

## Related

- NPC townsfolk workflow: `.github/skills/natural20-npc-generator/SKILL.md`
- Map tile backgrounds (procedural): [MAP_IMAGE_GENERATOR.md](MAP_IMAGE_GENERATOR.md)
- Story bible for Outcasts theme prompts: [OUTCASTS_PATH_STORY.md](OUTCASTS_PATH_STORY.md)
- Character builder token stamp: `webapp/blueprints/helpers/character_builder_utils.py`
