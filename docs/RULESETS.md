# Campaign rulesets (5e 2014 / 5e 2024)

Natural20 supports **campaign-scoped** D&D 5e edition selection. The ruleset is
owned by the campaign (`game.yml`), not by individual play sessions or save
files.

## Setting the ruleset

In `user_levels/<campaign>/game.yml`:

```yaml
ruleset: 5e-2014   # default if omitted
# or:
# ruleset: 5e-2024

# optional fine-grained overrides (advanced):
# ruleset_overrides:
#   weapon_mastery_enabled: true
```

Accepted aliases: `2014`, `2024`, `srd-5.1`, `srd-5.2`.

At Session load, `Session.ruleset` is a read-through of that field via
`natural20.ruleset.factory.get_ruleset`. Saves do **not** own a diverging
edition; reloading always re-reads the campaign `game.yml`.

## Content overlays

| Path | Role |
|------|------|
| [`templates/`](../templates/) | 2014 / SRD 5.1 baseline (unchanged default) |
| [`templates/rulesets/5e-2024/`](../templates/rulesets/5e-2024/) | SRD 5.2 overlays (only files that differ) |

When `ruleset: 5e-2024`, YAML resolution order is:

1. Campaign local  
2. Campaign imports  
3. Expansion packs  
4. `templates/rulesets/5e-2024/`  
5. `templates/` (fallback)

Missing overlay files fall back to 2014 templates (with no hard error).

**Item tables are edition-split.** `templates/items/weapons.yml` is kept exactly
SRD 5.1 (2014) — e.g. dagger 1 lb., spear 3 lb., warhammer 2 lb., lance 1d12,
war_pick without Versatile, trident 1d6 with Versatile (1d8) (SRD 5.1 pp. 65-66). Every SRD 5.2.1 item
difference goes in the overlay files `templates/rulesets/5e-2024/items/weapons.yml`
/ `equipment.yml` as a delta only: masteries, stat changes (warhammer 5 lb.,
lance 1d10 Heavy/Two-Handed, trident 1d8/1d10 Versatile, war_pick Versatile
1d10 — SRD 5.2.1 pp. 90-91), and 2024-only entries (musket, pistol, bullets).
Overlay list values replace the base list wholesale, so a `properties:` delta
must repeat the base properties it keeps. Tests: `tests/test_srd_item_rulesets.py`.

**Per-character race edition.** A sheet with `race_edition: 5e-2024` loads its race from `templates/rulesets/5e-2024/races/` even when the campaign runs another ruleset. For example, a 2024 gnome imported from D&D Beyond into a 2014 campaign keeps Gnomish Cunning (`save_advantage`) and its lineage `spells`.

**2024 Ranger and Human.** The ranger overlay casts from level 1 with half-caster slots rounding up (`spellcasting.progression: half_round_up`), and has the 2024 progression: Favored Enemy as free Hunter's Mark casts, Deft Explorer, Roving (+10 ft speed unless in heavy armor), Expertise and Tireless (temporary HP action, and a short rest removes one Exhaustion level). Subclasses go under `subclasses.<name>` keyed by `ranger_archetype`. The Gloom Stalker ships in the `players_handbook_2024` pack. The 2024 Human has no ability bonuses and gets Heroic Inspiration after each long rest (`inspiration_on_long_rest`). The D&D Beyond importer rounds single-class half-caster levels up (2014 rangers and paladins get no slots at level 1) and also rounds them up for multiclass characters in 2024 campaigns.

**Campaign-local files win.** If a campaign ships its own `char_classes/fighter.yml`
(or race/background), that file shadows the ruleset overlay. Prefer omitting
local copies and relying on templates + overlays, or `inherit: "@templates/..."`
and add only campaign-specific deltas (including any needed 2024 features).

## Impact surfaces

A campaign ruleset must affect:

1. **Weapons / items** — weapon mastery (Push, Sap, Vex, Nick, …), TWF/Nick, item overlays  
2. **Character creation** — ASI from background vs species, origin feats, HP default, filtered pickers  
3. **Spells / abilities** — spell overlays, Counterspell resolution, class feature gates  
4. **Core mechanics** — surprise/initiative, Exhaustion −2/level on D20 Tests, Heroic Inspiration, grapple/shove saves  

### Inspiration / Heroic Inspiration

Gated by `Ruleset.heroic_inspiration_enabled()` (on for `5e-2024`). Both editions
use the same boolean token on the entity (`properties.inspiration`, via
`Entity.has_inspiration()` / `set_inspiration()` / `consume_inspiration()`).

| | 2014 (SRD 5.1) | 2024 (SRD 5.2) |
|---|---|---|
| **Sheet label** | Inspiration | Heroic Inspiration |
| **Token** | One yes/no pip (DM-granted) | Same |
| **Spending on a roll** | Not auto-applied yet (token only) | Not auto-applied yet (token only) |

The Basic Info sheet shows the pip next to proficiency bonus. The DM grants or
clears it from the sheet or with `dm.set_resource` (`resource_type=inspiration`,
value `0` or `1`). Do not enable the 2024 label under `5e-2014`.

### Grapple / Shove

| | 2014 (SRD 5.1) | 2024 (SRD 5.2) |
|---|---|---|
| **Resolution** | Strength (Athletics) contested by the target’s Athletics or Acrobatics (target chooses; engine picks the better modifier) | Target Strength or Dexterity **saving throw** vs DC `8 + STR + PB` |
| **Tie** | Situation unchanged (attacker does not win) | Save succeeds on a tie (`roll >= DC` keeps the target unmoved) |
| **Effect** | Knock prone **or** push 5 feet (attacker chooses; two action buttons) | Same |
| **Limits** | Target no more than one size larger; within **5-ft reach** (weapon Reach does not apply) | Same |

Hook: `Ruleset.grapple_shove_resolution()` → `contested_check` or `target_saving_throw`.

#### Grappler-side rules (`natural20/utils/grappling.py`)

| | 2014 | 2024 |
|---|---|---|
| **Dragging** | Each square costs 1 extra (speed halved) unless the grappled creature is two or more sizes smaller | Same, and Tiny creatures are also exempt (`phb_2024_grapple_move_cost()`) |
| **Release** | Free, any time (no action) | Same |
| **Grapple ends** | Grappler incapacitated, grappled creature dies, or it ends up out of the grappler's reach | Same |
| **Attacks** | No penalty for grappler or grappled | Grappled creature has disadvantage on attacks against anyone but its grappler (`grappled_attack_disadvantage()`) |

`Entity.make_dead` releases every grappler holding the creature, and `Battle.start_turn` calls
`prune_invalid_grapples` for the acting creature and its grapplers. Releases log
`drop_grapple` with a `reason` (e.g. "target died"). A `grapple_instead` hit deals no damage,
so it never calls `take_damage` (no death-save failure on an unconscious target).
When a grappler drags its catch, the target trails one step behind along the grappler's
path but can never END on an occupied square (`MoveAction.drag_square_free` drops trailing
steps until the trail's last square is free — the grappler's own square counts as free since
it is vacating it): the grappler may still pass through an ally's square, the target simply
stops at the last open square, and `prune_invalid_grapples` ends the grapple at the next
turn start if that left it out of reach. A Large (2x2) grappler only
partly vacates its old footprint, so the squares it still occupies at the end
of the move (`grappler_stay_squares`) also block the trail's end — the catch
can never be dropped inside the grappler's own body.

AI: `GenericController.grapple_release_action` frees held creatures that are dead, unconscious,
or not hostile before choosing anything else (also before legendary actions). NPCs get one
`DropGrappleAction` per held creature in `available_actions`, so LLM / JEV controllers can
choose "release grapple on X (free)". The LLM sheet, the JEV state, and the LLM path tools
(`movement_cost_ft`, reachable squares) include the doubled drag cost via
`grapple_status_text` / `drag_cost_multiplier`.

### Grid movement

Square counting is the same in both editions: every square, straight or diagonal, costs 5 feet, and a diagonal step is illegal when either shoulder square is blocked by a wall or other terrain that fills its space (`diagonal_corners_open`, pathfinding `diagonal_clear`). Melee reach, including opportunity attacks (`Entity.entered_melee`), uses that same square count, so a reach weapon threatens a target two squares away on a diagonal.

| | 2014 | 2024 |
|---|---|---|
| **Another creature's space** | Difficult terrain | Difficult terrain unless the creature is Tiny or your ally (`ally_or_tiny_ignores_difficult_terrain()`) |

### Drawing and stowing weapons with an attack

| | 2014 (SRD 5.1 p. 91) | 2024 (SRD 5.2.1 p. 177, Thrown p. 90) |
|---|---|---|
| **Allowance** | The turn's one free object interaction (`free_object_interaction`, shared with doors and pickups) | One equip or unequip with each attack of the Attack action |
| **Draw a Thrown weapon to throw it** | Spends the free interaction | Part of the throw; the attack's unequip stays free |

Hook: `Ruleset.attack_weapon_swap_model()` → `object_interaction` or `per_attack` (`natural20/utils/weapon_swap.py`).
An Attack-action attack with a weapon that is carried at the top level of the inventory but not held draws it
(`AttackAction.resolve` equips it before the roll); `AttackAction.stow_after` puts a held weapon back into the
inventory after the attack (stowing stands in for sheathing and dropping). The drawn weapon must fit the free hands
(`Entity.check_equip`). `PlayerCharacter` lists a draw attack (and a throw) for each carried weapon the hands can
take, and an attack-then-stow when one or more stows can make room for a carried weapon. Switching from two held
weapons to a two-handed weapon takes two separate stows. Each attack still stows at most one weapon.
If a held weapon runs out of ammunition, an Unarmed Strike can put it away to free the hand for a carried weapon.
Opportunity, bonus-action and legendary attacks and NPC stat-block attacks never draw or stow. Not modelled:
drawing a weapon you do not attack with, unequipping before an attack, equipping after one.
Validation keys: `validation.attack.hands_full`, `one_weapon_swap`, `no_object_interaction`, `weapon_swap`.
Tests: `tests/test_attack_weapon_swap.py`.

### Weapon Mastery (SRD 5.2)

Gated by `Ruleset.weapon_mastery_enabled()` (on for `5e-2024`). Weapon properties live in [`templates/rulesets/5e-2024/items/weapons.yml`](../templates/rulesets/5e-2024/items/weapons.yml). Class feature overlays: Fighter (3 known at 1st), Barbarian / Paladin / Ranger / Rogue (2 at 1st).

| Mastery | When | Engine |
|---------|------|--------|
| **Push** | Optional after a hit vs Large or smaller | Push 10 ft (`push_from` + `move_to`); web players are prompted |
| **Topple** | Optional after a hit | CON save DC `8 + attack ability + PB` or Prone |
| **Sap** | After a hit | Disadvantage on the target's next attack, until the start of *your* next turn |
| **Vex** | After a damaging hit | Advantage on *your* next attack vs that creature, until the end of *your* next turn |
| **Slow** | Optional after a damaging hit | −10 ft Speed until the start of *your* next turn (does not stack) |
| **Graze** | On a miss | Damage equal to the attack ability modifier |
| **Nick / Cleave** | YAML only in this slice | TWF rewrite / extra attack not implemented yet |

Chargen (2024 classes with the feature) asks the player to pick that many **weapon kinds** you are proficient with; each chosen weapon grants you its Mastery (SRD 5.2.1 counts weapon kinds, not mastery names). The chosen weapons are stored as `known_weapon_masteries` on the PC YAML (weapon ids like `longsword`). Legacy sheets that stored mastery names keep working for weapons carrying that mastery, and legacy sheets with the feature but no list still receive every mastery on weapons they are proficient with. 2014 campaigns ignore `weapon_mastery` on items.

Attack buttons and the character sheet show the mastery when the campaign ruleset enables it. Combat log events use `event: weapon_mastery`.

Marker lifecycle (`natural20/weapon_mastery.py`): the one-shot markers
(`_sap_next_attack`, `_vex_advantage_vs`, `_mastery_slow_from`) are spent by
*real attack rolls only*. Scoring and preview paths — `AttackAction.compute_hit_probability`,
spell hit estimates, JEV, the VTT `/target` preview — call
`compute_advantages_and_disadvantages(..., consume_masteries=False)`, which
peeks via `has_sap_disadvantage` / `has_vex_advantage` without clearing
anything. Sap and Slow expire at the start of the applier's next turn even
when the applier is incapacitated (`Battle.start_turn` runs
`expire_mastery_start_of_turn` before any action) or dead (turns skipped by
`Battle.skip_dead_turns` expire its markers).

### Weapon properties and 2024 feats (all editions)

- **Loading** is enforced for player characters in both editions: one Loading shot per Attack action, whatever Extra Attack allows (`natural20/utils/weapon_loading.py`). Feat `weapon_attack_rules` `ignore_properties: [loading]` waives it.
- **Long range** compares the distance in feet with the weapon's normal `range` (the `thrown.range` for thrown weapons).
- **Archery** adds +2 to ranged weapon *attack rolls* only, not damage.
- 2024 Lucky (luck points), Sharpshooter and Crossbow Expert are YAML in the `players_handbook_2024` expansion pack; the mechanics are generic (`feat_mechanics.py`, `luck_points.py`). See `docs/CAMPAIGN_BUILDING.md` → "Other feat YAML mechanics". Lucky is offered after the d20 is rolled, with the same odds as spending it beforehand.

### Attacks and hiding (edition differences)

- **Automatic criticals.** In both editions any attack *roll that hits* is a
  critical hit when the attacker is within 5 feet of a paralyzed or
  unconscious creature — melee, ranged and spell attacks alike
  (`AttackAction.resolve`, `spell_attack_is_critical` in
  `natural20/utils/spell_attack_util.py`). A natural 20 always crits at any
  range.
- **Hiding.** 2014: hiding fails outright while any conscious foe can see the
  hider (`HideAction.resolve` → `Map.can_see`); hidden-vs-searcher resolution
  is Stealth vs passive Perception. 2024: you may only hide when out of every
  foe's line of sight and heavily obscured or behind three-quarters/total
  cover (`Map.can_hide`), then pass a DC 15 Dexterity (Stealth) check.
- **Thrown weapons** land in the target's space on a hit (as a `Ground`
  object), never in the target's inventory; picking one up is an object
  interaction. SRD 5.2.1 thrown ranges: dagger and handaxe 20/60.

### Paladin and feats

| Feature | 2014 | 2024 |
|---------|------|------|
| Channel Divinity | 1 use, all back on a short rest | 2 uses (3 at 11th), one back on a short rest |
| Sacred Weapon (`Ruleset.sacred_weapon_model`) | Action, 1 minute | Part of the Attack action (no action cost), 10 minutes |
| Improved Divine Smite / Radiant Strikes | +1d8 radiant on melee weapon hits (11th) | Same, renamed Radiant Strikes |
| Abjure Foes | — | 9th level Channel Divinity option |
| Great Weapon Master | Hew bonus attack | Hew plus +PB damage with heavy weapons |

A character can use one feat's rules from another edition through
`feat_editions` (for example `great_weapon_master: 5e-2024` in a 2014
campaign). 2024 class features that the campaign's class YAML doesn't grant can
be listed under `class_features`, and `channel_divinity_uses` overrides the
Channel Divinity table. The D&D Beyond importer writes all three for 2024
sheets imported into 2014 campaigns.

### Magic item attunement (both editions)

The attunement rules are the same in DMG 2014 and DMG 2024: attuning takes a
short rest focused on one item while holding it, a creature can be attuned to
at most three items (one copy of each), and attunement ends on death, after 24
hours away from the item, or after another short rest (not while the item is
cursed). Both rulesets therefore share the defaults:

| Hook | Default | `ruleset_overrides` key |
|------|---------|-------------------------|
| `attunement_limit()` | 3 | `attunement_limit` |
| `attunement_requires_rest()` | `true` | `attunement_requires_rest` (`false`: instant outside combat) |
| `attunements_per_rest('short_rest' / 'long_rest')` | 1 / 2 | `attunements_per_short_rest` / `attunements_per_long_rest` |

Class features raise the limit through class YAML `attunement` entries. The
Artificer from `tashas_cauldron` goes to 4, 5 and 6 items. Without attunement,
an item gives only its nonmagical benefits. See `docs/CAMPAIGN_BUILDING.md` →
"Managing attunement".

### Wild Shape CR progression (edition differences)

Wild Shape legality is level- and edition-aware (`natural20/entity_class/wild_shape.py`
plus the ruleset hooks below). The druid's beast menu is scanned from the
campaign/import/expansion/template `npcs` roots: every statblock with
`race: [beast]` that passes the gates is offered, so adding SRD beasts to
`templates/npcs/` automatically grows the menu for every druid.

| Hook | 5e-2014 default | 5e-2024 default | `ruleset_overrides` key |
|------|-----------------|-----------------|-------------------------|
| `wild_shape_max_cr(level, subclass)` | CR 1/4 until 8, CR 1 at 8+ | CR 1/4 at 2-3, CR 1/2 at 4-7, CR 1 at 8+ | `wild_shape_max_cr` table via a custom ruleset |
| `wild_shape_flight_level()` | 8 | 8 | — |
| `wild_shape_swim_level()` | 4 (Circle of the Moon: 2) | 2 (no swim restriction) | — |
| `wild_shape_uses(level)` | 2 from level 2 | 2 at 2, 3 at 6, 4 at 17 | — |
| `wild_shape_short_rest_recharge()` | `all` | `one` (long rest still refills all) | — |

Circle of the Moon (detected from the sheet's `druidic_circle` /
`druid_circle` / `subclass` property) raises the CR cap: 2014 CR 1 at 2 then
+1 at 6/10/14/18 (max 5); 2024 CR 1 at 3 then +1 at 6/9/12/15/18 (max 6).

Under 2024 rules, Wild Shape retains the druid's HP and creature type and grants
temporary HP equal to druid level. Re-shifting spends another use; incapacitation
ends the form when detected (unconsciousness and timed conditions are handled
immediately, and combat commits check for other conditions). The 2014 beast-HP
swap remains in effect for 2014 Wild Shape and
the existing Polymorph overlay. Beast Multiattack uses the shared attack state.

Simplifications: forms are not limited to a "known forms" list, and beast special riders that need extra
engine machinery (giant spider web restraint, bear bonus damage vs prone,
shark blood frenzy) are documented in the statblock YAML comments instead.
The SRD beast statblocks added for the level-based menu (ape, bears, dire
wolf, giant octopus/spider, sharks, horses, ...) live in `templates/npcs/`.

Tests: `tests/test_wild_shape.py` (per-level gates, Moon circle, 2024
progression).

### Reactions, Kits and Familiars

Uncanny Dodge is offered on a hit from an attacker the target can see; players
may decline, while the generic AI uses the first eligible hit (SRD 5.2.1 p. 63).
The reduction covers the whole hit, including damage riders.

A healer's kit has ten uses, tracked per kit in its inventory stack and
preserved through saves and transfers (SRD 5.2.1 p. 97). First aid spends a use
when committed and stabilizes without a Medicine check.

Find Familiar offers Celestial, Fey and Fiend forms; the original bare animal
IDs default to Fey. A familiar on the map joins its owner's combat team and
rolls its own initiative (SRD 5.2.1 p. 130).

## Spells (ruleset)

Under `ruleset: 5e-2024`, [`templates/rulesets/5e-2024/items/spells.yml`](../templates/rulesets/5e-2024/items/spells.yml)
overlays SRD 5.2 text/metadata onto the shared spell catalogue.

| Spell | 2014 behavior | 2024 behavior |
|-------|---------------|---------------|
| **Counterspell** | Auto-succeed if slot ≥ target level; else INT check | Target makes **CON save** vs your spell save DC |
| **Divine Smite** | Free after melee weapon hit (slot only) | **Bonus action** spell after melee/unarmed hit; no 5d8 base dice cap |
| **True Strike** | Concentration advantage cantrip | Weapon attack using spellcasting ability; optional radiant; cantrip upgrade d6s |
| **Hex** | Same core curse (SRD 5.2 text in catalogue) | Extra 1d6 necrotic on attack hits + ability-check disadv (concentration) |
| **Searing Smite** | Not offered as post-hit BA | **Bonus action** after melee/unarmed hit; ongoing fire + CON save to end (not concentration) |
| **Shining Smite** | Offered as post-hit BA (no 2014 counterpart, so not gated) | Same: 2d6 radiant (+1d6/slot above 2nd), target glows, attacks vs it have advantage, no Invisible benefit |
| **Aura of Vitality** | Cast as an action, no heal on cast; BA heal usable the same turn | Cast as a **bonus action** and heals one creature on cast (that turn's pulse); Cleric/Druid/Paladin list |
| **Shield** | +5 AC until the start of your next turn | +5 AC (unchanged in SRD 5.2.1, p. 161); engine width via `ruleset.shield_ac_bonus()` |
| **Divine Favor** | 1d4 radiant on weapon attacks, concentration 1 h | Same dice, **no concentration** (SRD 5.2.1) |
| **Lesser Restoration** | Action | **Bonus action** |

| **Cure Wounds** | 1d8 + mod, +1d8 per slot above 1st | 2d8 + mod, +2d8 per slot above 1st |
| **Healing Word** | 1d4 + mod, +1d4 per slot above 1st | 2d4 + mod, +2d4 per slot above 1st |

Campaign-local `items/spells.yml` entries still win over the overlay for matching keys.

Both editions carry SRD catalogue metadata fixes: Protection from Evil and
Good is **Touch** range and consumes one vial of holy water (the generic
`consumed_materials` machinery in `natural20/utils/spell_requirements.py`),
Bless lists the holy symbol material component, and recasting Magic Weapon
ends the previous one early (SRD "can't be cast again while active"-style
consistency handled in `natural20/spell/magic_weapon_spell.py`).

Slot healing dice are YAML-driven: `heal_dice` (base) plus `heal_dice_per_slot` times the levels above the spell's base level (`slot_healing_dice` in `natural20/spell/cure_wounds_spell.py`).

### SRD staples promoted from catalogue stubs

`templates/items/spells.yml` keeps SRD entries whose engine behavior is still
"implementation pending" (they appear on sheets but do nothing). Four of them
were wired up for the `dnd_pvp` imports (tests: `tests/test_pvp_ddb_spells_wave2.py`):

| Spell | Engine model | Not modelled |
|---|---|---|
| **Longstrider** (`natural20/spell/longstrider_spell.py`) | stacked `speed_override` handler adding 10 ft to `Entity.speed()`, concentration 1 h | none |
| **Enhance Ability** (`enhance_ability_spell.py`) | `select_choice` aspect menu; Bear/Cat register `save_advantage_modifier`, Bull/Fox/Owl register `ability_check_advantage_modifier` (the same hooks Hex and Silvery Barbs use), Spider's Climb registers `climb_speed` | Bull's Strength carrying capacity; the check advantage does not extend to attack rolls |
| **Goodberry** (`goodberry_spell.py`) | adds 10 `goodberry` consumables (`EffectConsumableItem`, `heal: 1`, `templates/items/magic_items.yml`) to the caster's inventory, shareable through give/loot | the "withers at the end of the day" expiry; the item text carries the one-day-of-rations rule |
| **Thaumaturgy** (`thaumaturgy_spell.py`) | `text_input` step describing the trick, logged as a `thaumaturgy` event | the cosmetic effects stay DM-adjudicated |

Both concentration effects end through `dismiss()`, which is also what the
concentration auto-break (`Battle.start_concentration`) and the spell's own
`concentration_replaced` path call — that path passes the **caster**, so an
effect registered on another creature must also clean up its stored `target`.

### SRD staples promoted from catalogue stubs

`templates/items/spells.yml` keeps SRD entries whose engine behavior is still
"implementation pending" (they appear on sheets but do nothing). Four of them
were wired up for the `dnd_pvp` imports (tests: `tests/test_pvp_ddb_spells_wave2.py`):

| Spell | Engine model | Not modelled |
|---|---|---|
| **Longstrider** (`natural20/spell/longstrider_spell.py`) | stacked `speed_override` handler adding 10 ft to `Entity.speed()`, concentration 1 h | none |
| **Enhance Ability** (`enhance_ability_spell.py`) | `select_choice` aspect menu; Bear/Cat register `save_advantage_modifier`, Bull/Fox/Owl register `ability_check_advantage_modifier` (same hooks as Hex / Silvery Barbs), Spider's Climb registers `climb_speed` | Bull's Strength carrying capacity; advantage does not extend to attack rolls |
| **Goodberry** (`goodberry_spell.py`) | adds 10 `goodberry` consumables (`EffectConsumableItem`, `heal: 1`) to the caster's inventory, shareable via give/loot | the "withers at the end of the day" expiry |
| **Thaumaturgy** (`thaumaturgy_spell.py`) | `text_input` step describing the trick; logs a `thaumaturgy` event | cosmetic effects stay DM-adjudicated |

Both concentration effects clean up through `dismiss()`, which is also what the
concentration auto-break (`Battle.start_concentration`) and the spell's own
`concentration_replaced` path call — note that this passes the **caster**, so
effects must dismiss themselves on their stored `target` (the pattern these four
follow).

### Spells per turn

`Ruleset.spells_per_turn_model()` sets the limit, and `natural20/utils/spell_requirements.py` `spells_this_turn_issue` enforces it from `SpellAction.can_cast`. Each action or bonus-action cast is recorded in the turn state as `casted_spells` (level and resource).

| Ruleset | Model | Rule |
|---------|-------|------|
| `5e-2014` | `bonus_action_spell` | After casting a bonus-action spell, you can only cast a cantrip with a casting time of 1 action. A bonus-action spell is also blocked if you already cast a leveled spell or a non-cantrip with your action this turn. |
| `5e-2024` | `one_slot_per_turn` | You can spend only one spell slot per turn. Cantrips are unrestricted. |

Reactions (Shield, Counterspell) are not counted.

### Reaction windows (overview)

How reactions are offered to humans vs AI, the per-feature `select_reaction`
contract, ordering when several creatures react to one trigger, where an
opportunity attack interrupts a move, save/load and replay semantics, and
how "decline" is represented: **[REACTIONS.md](REACTIONS.md)**.

### Counterspell reaction window

`SpellAction.resolve` runs `natural20/utils/counterspell.py`'s `run_counterspell_window` before a spell takes effect during a battle. Any **hostile** creature on the same map gets a `select_reaction` prompt (event `type: counterspell`, with `caster`, `spell`, `target_spell_level`) if it meets all of these conditions:

- It is conscious.
- It has `counterspell` prepared.
- It still has a reaction and a 3rd-level-or-higher slot.
- It can see the caster within 60 ft.

- **Choices:** one Counterspell action per slot level the creature can spend. The VTT shows them in `reactions/counterspell.html`. `GenericController` (and LLM/JEV, which inherit it) uses `choose_counterspell`: it never counters cantrips. Under 2014 rules it upcasts to the lowest slot that auto-succeeds; under 2024 rules it always uses the lowest slot.
- **Outcome:** a successful counter replaces the spell's result with the check events plus `spell_countered`. The caster still loses the action. Under 2014 rules the caster's slot is also spent; under 2024 rules it isn't. A failed counter lets the next eligible creature try, then the spell resolves normally.
- **Async players:** `WebController` prompts raise `AsyncReactionHandler(reaction_type='counterspell')`. Progress is cached on the action (`_counterspell_state`), so re-resolving after the prompt doesn't re-ask or re-charge creatures that already reacted. `Action.add_reaction` stores answers per source, so several creatures can be asked during one action.
- **Readied spells:** the Ready action (`natural20/ready_action.py`) pays the slot at declare time (`prepare_held_spell`) and starts concentration on a `HeldSpellEffect` marker; a broken concentration dissipates the held magic (`ready_action_dissipated`, no slot refund). At release the built `SpellAction` carries `skip_consume_at_resolve`, so the slot is not charged twice — and the counterspell window above is gated on that same flag, so it is skipped for the release (the spell was already cast when it was readied).
- **Not modelled:** countering a Counterspell (the counter resolves directly through the spell class's `resolve`, not through `SpellAction.resolve`, so no nested counterspell window runs for it).

### Reaction-spell budget (both editions)

A creature gets one **reaction spell** per turn on top of its reaction. The
battle entity state carries a `reaction_spell` counter (reset in
`Entity.reset_turn`), `Battle.can_cast_reaction_spell` /
`Battle.consume_reaction_spell` read and spend it, `SpellAction.can_cast`
refuses reaction spells once it is spent, and `consume_resource`
(`natural20/spell/spell.py`) spends it for every reaction-spell cast
(Counterspell, Shield, Defensive Cast, Hellish Rebuke, ...). Opportunity
attacks and other non-spell reactions still use the plain `reaction`.
Override with `ruleset_overrides: {reaction_spell_per_turn: N}`.

### Defensive reactions on an attack roll

`natural20/utils/attack_util.py` `after_attack_roll_hook` offers each
prepared reaction spell on the target a chance to answer the attack via its
`after_attack_roll`:

- **Shield** (both editions) only prompts when its AC bonus could turn the
  hit into a miss (near-miss window `AC .. AC+bonus-1`). The bonus is
  read from `Ruleset.shield_ac_bonus()` (+5 in both editions), used by the
  window, the effect's `ac_bonus` handler and the force-miss check.
- **Defensive Cast** (PHB 2024; `Natural20::DefensiveCast`,
  `natural20/spell/defensive_cast_spell.py`) prompts when the attack
  actually hits. Its options come from the spell YAML
  `defensive_cast_options` list: `{id: bolster, temp_hp_base: 2,
  temp_hp_ability: <optional>}` grants temp HP (committed as
  `battle` `temp_hp`), `{id: dueling, ac_bonus: 2, speed_bonus: 10}` grants
  AC (and optional speed) until the start of the defender's next turn and
  can force-miss the triggering attack. `choose_defensive_cast_option`
  (used by `GenericController` and the LLM/JEV controllers) prefers the AC
  option, since it is only offered when it negates the attack. The PHB-only
  spell YAML lives in `expansion_packs/players_handbook_2024/items/spells.yml`.
- Web prompts raise `AsyncReactionHandler(reaction_type='defensive_cast')`;
  the generic reaction modal lists the options
  (`SpellAction.__str__` appends the option `label`).

### Dispel Magic

`DispelMagicSpell` (`natural20/spell/wizard_spells.py`) works the same in both editions. `natural20/utils/dispel.py` `spells_on(target, battle)` finds the leveled spells *on* the target: effects registered on it, plus any combatant's `casted_effects` entry that targets it. That covers a held Polymorph, Bless, Shield and so on. Spells the target cast on others are not included. Each spell at or below the slot level ends. A higher-level spell needs a check with the caster's spellcasting ability (plus proficiency with Improved Abjuration) against DC 10 + the spell's level. `end_spell_on` ends a single-target concentration spell through the caster's `dismiss_effect`, so the caster's concentration drops and a Polymorph reverts. Otherwise it removes the effect from the target only. The log reads "X casts Dispel Magic on Y with a level 3 slot: Polymorph (level 4) holds (check ... vs DC 14)." AI options are dropped unless the target carries a spell cast by an opponent (`worth_dispelling`).

SRD "creature, object, or **magical effect**" targeting is supported for persistent spell zones (Spike Growth, Web, ...): the caster clicks any square the zone covers instead of a token. `DispelMagicSpell.build_map` flags its `select_target` param `allow_effects: true`, which lets the web `/action` route accept a coordinate click; it finds the covering zones with `natural20/utils/dispel.py` `zones_at` (battle `active_zones` + map `environment_zones`). One covering zone is auto-selected; several overlapping the square return `status: multiple_effects` and the VTT shows an effect picker, re-posting with `opts.effect_id` so the caster chooses which effect to dispel. `zone_for_target` resolves the zone (zone object, zone-tile marker, square, or id), `zone_spell_level` reports the spell's level — the upcast level when the owner-side effect entry is found — for the DC 10 + level check, and `end_spell_zone` ends it by dismissing the caster's tied effect first (so concentration drops and the spell's own dismiss hook removes the tiles), falling back to `zone.dismiss()`. Tests: `tests/test_dispel_zones.py` and `n20-webapp/tests/webapp/test_dispel_zone_route.py`.

### Darkness and magical light (SRD)

`DarknessSpell` (`natural20/spell/darkness_spell.py`) implements the SRD text end to end:

* **Modes** (`select_choice` first, like Daylight): `point` places a `Darkness` map
  object at the chosen square — the point may be **occupied** (RAW "on an object you
  are holding"); the targeting param is `select_square`, not `select_empty_space`.
  `held` carries the darkness with the caster via a `dark_override` effect read by
  the new generic `Entity.dark_properties()` (`natural20/entity.py`), so the sphere
  travels with the entity (the engine has no separate portable map objects).
* **Fixed 15-ft radius (no upcast)**: neither the SRD 5.1 (2014) nor the 2024
  PHB text has an "At Higher Levels" clause for Darkness — the sphere is always
  15 ft regardless of the slot used (the old `radius_per_level: 10` was a
  transcription error and has been removed; repeated casts after low slots run
  out still bump to higher slots, but the radius no longer grows). The dispel
  interactions also key off the **spell's own level (2)**, never the slot used.
* **Edition differences** (`session.ruleset`): 2014 offers the *held* option
  ("an object you are holding… moves with it" → `dark_override` on the caster);
  the 2024 ruleset instead offers *object* ("an object that isn't being worn or
  carried", filled by a 15-foot **emanation** from it) which resolves like
  point mode — the sphere is pinned to the object's square (the engine has no
  portable map objects, so the emanation is approximated by a same-radius
  sphere that stays put). The 2024 PHB description lives in the ruleset overlay
  `templates/rulesets/5e-2024/items/spells.yml`.
* **Spreads around corners**: coverage is straight-line (Euclidean) square-center
  distance — a *rounded* sphere, not a Chebyshev square block (a 15-ft sphere covers
  29 squares; the diagonal shoulders at ~(3,1) squares fall outside) — with no LOS
  test (`StaticLightBuilder.magical_darkness_at`); `Map.light_at` zeroes the square and
  `Map.can_see` / `terrain_blocks_ray` block sight — including through darkvision.
  The light↔darkness dispel overlap checks use the same circle/circle rule
  (center distance ≤ radius sum). Other spell AoE builders keep the repo-wide
  Chebyshev grid convention (`Map.squares_in_radius`); only magical darkness'
  lighting/vision model is Euclidean.
* **Light dispel (both directions)**: on cast, `light_areas_dispelled_by` finds
  `light_override` effects with a `spell_level` attribute ≤ 2 (Light cantrip) and
  `DaylightSource`-style objects ≤ 2 and ends them (`dispel_light_source`). The
  reverse (`darkness_dispelled_by` / `dispel_darkness_object` in
  `natural20/spell/daylight_spell.py`) now also finds **held-mode** darkness —
  entries are either `Darkness` objects or `(carrier, DarknessEffect)` tuples.
* **Targeting preview**: the point step is a `select_square` carrying
  `preview_radius` (fixed 15 ft), so the VTT hover shows the spell's own
  **round sphere footprint** (Euclidean disc, clipped to the map) instead of the
  old default 2×2 block. A bare `select_square` with no `size` now previews a
  single 1×1 point (the previous `size` default of 10 ft rendered as a
  misleading 2×2 square).
* **Not modelled**: "completely covering the source with an opaque object blocks
  the darkness" (no generic "source covered" state yet; the Light cantrip has the
  same gap).

Rendering ("looming dark cloud of thick smoke"):

* **2D VTT**: `JsonRenderer` emits a per-tile `magical_darkness` flag; `map.html`
  and `map_overlay_tiles.html` render a `.magical-darkness-cloud` div per covered
  square (styles.css: layered blurred radial puffs + `--darkness-seed`-staggered
  loom/drift animations so neighbouring blobs merge into one churning mass). The
  `Darkness` map object itself has no token image anymore.
* **3D VTT**: `/map_state` gains a `darkness:` array
  (`Map.magical_darkness_zones()` → `{x, y, radius_ft, spell_level}`);
  `client-3d/src/scene/darknessClouds.js` ray-marches each sphere against scrolling
  3D fbm (ShaderMaterial, BackSide bounding sphere + soft ground disc) and
  `MapScene._buildDarknessClouds` ticks it from the render loop.
* Tests: `tests/test_darkness_spell.py` (both modes, upcast, occupied target, light
  dispel both directions, save/load round-trips) and
  `client-3d/src/scene/darknessClouds.test.js` (layout helper).

### Casting a second concentration spell

Both editions end your current concentration as soon as you cast another concentration spell, whether or not the new spell lands. `SpellAction.resolve` handles this generically: when a spell with `concentration: true` in its YAML goes off (it isn't countered and didn't fail to cast), it puts a `concentration_replaced` item ahead of the spell's own results. At commit, `SpellAction.apply` dismisses the old effect through `dismiss_effect`, which also lifts it from its targets, so a held Polymorph reverts. This only happens if the caster is still concentrating on that same effect. Spells therefore only need to call `battle.start_concentration` on success, and a passed save still costs the caster the old spell.


### Mirror Image

`Ruleset.mirror_image_model()` picks the mechanic; `natural20/spell/mirror_image_spell.py` (`MirrorImageSpell.check_attack`) implements both. Weapon attacks (`AttackAction`) and spell attacks (`evaluate_spell_attack`) call it.

| Ruleset | Model | Behaviour |
|---------|-------|-----------|
| `5e-2014` | `d20_redirect` | Every attack rolls a separate d20: 6+ / 8+ / 11+ with 3 / 2 / 1 duplicates redirects it. The attack roll is then compared to the duplicate's AC (10 + caster Dex mod; a natural 20 always hits it, a natural 1 always misses). A hit destroys the duplicate. Either way, a redirected attack never hits the caster. |
| `5e-2024` | `d6_on_hit` | Only when the attack hits: roll a d6 per remaining duplicate. If any die shows 3+, a duplicate takes the hit and is destroyed. |

Attackers who are blinded, can't see the caster, or perceive the caster with `blindsight` / `truesight` in range are unaffected. A diverted attack logs a `mirror_image_duplicate` event in place of the plain miss line: "...but struck one of X's Mirror Image duplicates instead (duplicate roll ...). The duplicate vanishes (2 left)." The VTT tile carries `mirror_images` (duplicates left). `status_effects.js` draws one drifting, translucent copy of the token per duplicate, and the 3D client shows a pale-blue ring.

Spells that make several attack rolls in one cast (Scorching Ray, Eldritch Blast) pass `opts['attack_index']` to `evaluate_spell_attack`. Each ray then gets its own roll, cached per index for re-resolves. One-shot advantage such as Guiding Bolt's is used up by the first ray only.

**Sequential ray resolution** (issue #28, SRD 5.2.1 p.161 "Make a ranged spell attack for each ray"): *Scorching Ray* resolves its rays one at a time inside `ScorchingRaySpell.resolve` — ray *i*'s damage is applied (`_apply_ray_damage_now`, mirroring the `spell_damage` branch of `SpellAction.apply`) before ray *i+1* is rolled. Consequences:

- A later ray's *Shield* offer sees the target's post-damage state: a foe knocked to 0 HP by rays 1-2 is unconscious, so it gets no Shield offer on ray 3 (Shield requires a conscious creature), and attacks against the now-unconscious foe reflect that.
- The combat log keeps ray order: ray 1's damage line is logged before ray 3's Shield reaction is processed.
- Each ray is tagged `ray_index` and `_ray_retargeted` at resolve. A ray whose assigned target is already dead (killed by an earlier ray of the same cast) re-aims at the nearest living enemy the caster can see within range (`_ray_retarget_candidate`) and makes a fresh attack roll, logged as a `spell_ray_retarget` event. Rays damaged at resolve time carry `_damage_applied` so the commit-time pass does not apply them twice; a retargeted ray clears that flag so its fresh roll lands on the new target at commit.
- Per-ray spell roll bonuses (Alchemical Savant) are applied inside the resolve loop (`apply_spell_roll_bonuses` per ray), so each ray can carry the bonus; the whole-result pass in `SpellAction.resolve` skips items already tagged `roll_bonuses` (idempotency guard).

### Targeting wards, action restrictions and spell follow-ups

These generic hooks work the same in both editions. Any spell, item or monster trait can reuse them.

**Targeting wards** (`natural20/utils/targeting_ward.py`). An effect registers `targeting_ward` with a handler that returns `{'save_type', 'dc', 'label'}`. A creature that targets the warded creature makes that save first:

- An attack checks the ward in `AttackAction.resolve`. On a failed save the attack is spent but never rolled.
- A harmful spell (per `friendly_fire.is_harmful`) checks it in `SpellAction.resolve`. A failed save drops the warded creature from the spell's targets. If no creature target is left, the spell and its slot are lost.
- Area spells aimed at a point are not blocked.
- Every save logs a `targeting_ward` line: "Ogre tests Crysania's Sanctuary (wisdom save ...) and loses the attack."

Sanctuary (`natural20/spell/sanctuary_spell.py`) uses the ward. It ends when the warded creature attacks (`attack_resolved` hook), casts a spell that affects an enemy (`spell_cast`), or deals damage (`dealt_damage`, which `damage_event` fires on the source).

**Action restrictions** (`natural20/utils/action_restrictions.py`). A stacked `action_restriction` effect returns forbidden kinds. `attack`, `spell`, `speak` and `interact` are checked by `AttackAction.can`, `SpellAction.can_cast`, `SpeakAction.can` and `InteractAction.can`. Gaseous Form (`natural20/spell/gaseous_form_spell.py`) forbids all four. It also gives a 10 ft fly speed (`fly_speed` + `speed_override`), resistance to nonmagical bludgeoning, piercing and slashing damage, and advantage on STR/DEX/CON saves.

**Bonus-action follow-ups.** Flaming Sphere (`natural20/spell/flaming_sphere_spell.py`) places a `FlamingSphereZone`, a persistent zone over the 3×3 squares around the sphere. Any creature whose turn ends there makes a DEX save for half damage. While the caster concentrates on it, `FlamingSphereAction` is offered once per turn as a bonus action:

- It is a `select_radius` whose `origin` is the sphere's square, with a range of 30 ft.
- Picking an occupied square moves the sphere next to that creature and rams it, forcing the same save.
- Picking an empty square just moves the sphere.

PCs get the action from `class_feature_registry` and NPCs from `Npc.available_actions`. The VTT marks the sphere's square with `flaming_sphere_marker`.

**Other small SRD spells:**

- Faerie Fire outlines creatures in a 20-foot cube that fail a DEX save. Attackers that can see an outlined creature get advantage (`targeted_advantage_override`), it can't benefit from invisibility (`invisibility_suppressed`), and it sheds dim light.
- Lesser Restoration ends paralyzed > blinded > poisoned > deafened > a `disease*` status, in that order, unless `opts['condition']` names one.
- Ray of Sickness poisons a creature that fails its CON save until the end of the caster's next turn.
- Melf's Acid Arrow deals delayed acid damage at the end of the target's next turn (`AcidArrowBurn`). A miss deals half the initial damage and nothing later.
- Feather Fall, Prestidigitation, Mending and Identify (`natural20/spell/utility_spells.py`) log an event. Feather Fall's `feather_fall` status also cancels fall damage in `map_stack_descent`.

Entity event hooks are not saved. Effects that need them define `restore_hooks()`, which `relink_spell_entities` calls after a load.

### Ranger and utility spells (edition differences)

| Spell | 2014 (templates) | 2024 (`templates/rulesets/5e-2024/` or pack) |
|---|---|---|
| Ensnaring Strike | Bonus-action cast, then fires on the next weapon hit (`weapon_hit.timing: next_hit`) | Bonus action right after a weapon hit (`after_hit`) |
| Hail of Thorns (pack only) | Not in the SRD. Template entry is a stub (`ExpansionPackOnly`) | `expansion_packs/players_handbook_2024/`: after a ranged hit, 2d10 (+1d10 per slot), no concentration |
| Magic Weapon | Concentration, +2 at 4th, +3 at 6th | No concentration, +2 at 3rd, +3 at 6th |

How weapon-hit spells work (`natural20/spell/extensions/weapon_hit_spell.py`):

- With `after_hit`, the hit offers `WeaponHitSpellCastAction` through the reaction prompt, and the spell is not on the normal cast list.
- With `next_hit`, the cast arms the caster, and the first qualifying hit fires the spell.

Ensnaring Strike: the target makes a STR save, with advantage if it is Large or bigger. On a failure it is restrained and takes 1d6 piercing per slot level at the start of each of its turns. `BreakFreeAction` makes the escape check (Athletics against the spell DC) for the target or for an adjacent ally.

Other spells added alongside (the same in both editions):

- **Spike Growth.** Difficult terrain, plus 2d4 piercing per 5 ft moved inside. Per-square movement hooks fire in combat (`Battle.trigger_movement_step` over `battle.active_zones`) **and** out of combat (`natural20/environment_zones.trigger_environment_movement_step` over `battle_map.environment_zones`); `MoveAction.apply` dispatches each path square through both, so the damage also lands when the spell was cast during exploration or when the zone was never promoted into the current battle.
- **Create Bonfire (Xanathar's, expansion pack).** Bonus-action 5-ft flame cube with concentration (1 min). The zone (`CreateBonfireZone`) places a `BonfireTile` per square (`type: bonfire_tile`, `bonfire: true`); the bonus-action strike fires automatically at the caster's turn start. Rendering: `bonfire_marker` flag (`natural20/web/json_renderer.py`) → `.bonfire-marker` animated flame overlay (`map.html` / `map_overlay_tiles.html` / `styles.css`) in 2D; `bonfire_tile` → the lit `campfire` fixture kind in `natural20/web/map_state.py` and `client-3d/src/scene/fixtureKinds.js` (so it also emits light) in 3D. Cast VFX: `create_bonfire` renderer in `spell_effects.js` and the 3D `spellCatalog.js`. Tests: `tests/test_create_bonfire_rendering.py`.
- **Wall of Thorns.** SRD shape: a 60-ft straight wall or a 20-ft-diameter ring, chosen with a `select_choice` step (`wall` / `wall_ns` / `circle`) and anchored with a centered `select_square` (`wall_of_thorns_squares` in `natural20/spell/wall_of_thorns_spell.py`; the `/target` preview supports `centered`/`width`/`height` on `select_square`). Squares are `opaque: true` (block line of sight) with `movement_cost: 4` (SRD 4 ft per 1 ft). Opaque obstacles that should still be *seen* set `see_own_square: true`: `Map._object_opaque_at` + an `inclusive=False` endpoint retry in `can_see_square`/`can_see` make the wall itself visible through fog (2D markers and 3D fixtures included) while everything behind it stays hidden — deliberately opt-in so door/secret-door/shutter visibility rules are untouched. The retry only applies when the first walk INCLUDED the endpoint — the web render mode (`session.render_for_text = False` → `can_see_square`'s `inclusive` defaults to True; text/ASCII maps already exclude it): that guard was inverted once and fogged the thorn tiles out of the VTT while engine tests stayed green under `render_for_text=True`, hence the explicit web-mode regression test `test_wall_itself_is_visible_in_web_render_mode`. Appearance: 7d8 piercing, Dex save half. First entry on a turn (`zone.on_enter`, deduped per turn) **or** ending a turn inside (`zone.on_turn_end`): 7d8 slashing, Dex save half. Casting above 6th adds 1d8 to both dice (`_scaled_dice`). The chosen shape is stored on the spell instance and must survive `clone()` (see `WallOfThornsSpell.clone`). Rendering: `wall_of_thorns_marker` (2D CSS overlay in `map.html` / `styles.css`) and `wall_of_thorns_tile` → `thorns` in `natural20/web/map_state.py` (3D). Tests: `tests/test_wall_of_thorns_spell.py`, `n20-webapp/tests/webapp/test_wall_of_thorns_route.py`.
- **Wall of Force.** SRD shape: up to ten 10-ft panels (a straight wall up to 100 ft, `wall` east-west / `wall_ns` north-south), a hemispherical dome/sphere up to 10 ft radius (`sphere`, the shell ring around the anchor), plus a VTT-only square `cube` ring (up to `cube_side: 50` ft). The build chain is `select_choice` (shape) → `select_slider` (size in feet) → centered `select_square`. **`select_slider`** is a generic numeric-choice param type (`field`, `label`, `min`, `max`, `step`, `default`, `unit`): the web VTT pops a range-slider modal (`case "select_slider"` in `engine.js handleAction`, posting `opts[field]`), the /action and /target route walkers resolve it from `opts`, and `natural20/utils/action_builder.build_params` lets autobuild/AI/MCP pass a plain number via match (`actions.execute` `opts.size`) — always clamped to the YAML caps (`wall_length` / `sphere_radius` / `cube_side`). Geometry: `wall_of_force_squares` in `natural20/spell/objects/wall_of_force.py`. Rules: the wall squares are impassable to movement **and** forced movement, and they block spell/attack *lines* (validation issue keys `spell.force_wall.blocks_spell_line` / `validation.attack.force_wall` via `force_wall_blocks_line`) while being invisible — not opaque, LOS passes through. A creature the wall appears inside is pushed to the side away from the caster (outward for dome/cube) via `Map.forced_move_to(..., cause='a wall of force')` + the `wall_of_force_pushed` event. Tiles are `immune_to_all_damage` (`take_damage` → 0) and the zone carries `undispellable` / `disintegrate_destroys` — `DispelMagicSpell` reports "can't be dispelled", `DisintegrateSpell` (coordinate-clickable via `allow_effects`) destroys it instantly (`disintegrate_wall` event). Flyers with `altitude_ft >= wall_height` (10 ft) may pass *over* (`passable_for`). Rendering: `wall_of_force_marker` (2D shimmer overlay in `map.html` / `map_overlay_tiles.html` / `styles.css`) and `wall_of_force_tile` → `force_wall` fixture kind in 3D. Tests: `tests/test_wall_of_force_spell.py`, `n20-webapp/tests/webapp/test_wall_of_force_route.py`.
- **Chain Lightning.** SRD targeting: the caster picks ONE primary target (`select_target` `num: 1`, 150 ft) — the old free `num: 4` multi-pick let players pick four unrelated creatures, showed no pickable targets when fewer enemies existed, and the 3D client can't do multi-pick at all. The leaping bolts resolve in `ChainLightningSpell.resolve`: up to `bolts: 3` (YAML) + 1 per slot above 6th, hostile creatures (group mismatch via `battle.entity_group_for`) within `jump_range: 30` ft (Chebyshev) of the PRIMARY, nearest first, one bolt per target, caster/primary excluded. (RAW targets may also be objects; the auto-leap only prefers creatures.) Per-target Dexterity save, 10d8 lightning, half on success (shared `resolve_save_for_half`, evasion-aware). VFX payload: `animation_extra()` ships `special_effect`/`spell` = `chain_lightning` plus `bolts` (the leap squares, captured on the spell instance during resolve); 2D `register('chain_lightning', …)` in `spell_effects.js` draws jagged arcs caster→primary→each bolt; 3D gets a `chain` recipe kind (`spellCatalog.js` + the `'chain'` case in `SpellEffects.js`: `fx.beam` + `fx.burst` per square). Tests: `tests/test_chain_lightning_spell.py`, `n20-webapp/tests/webapp/test_chain_lightning_route.py`, `client-3d/src/fx/spell{Catalog,Effects}.test.js`.
- **Creature aura rendering (generic).** Anything that projects a visible aura centred on a creature renders on its token in both VTT views via `natural20/utils/creature_auras.py`: emanation zones (`PersistentAoEZone` with `shape='emanation'` + `radius_ft`, e.g. Spirit Guardians, Investiture of Flame — the zone name comes from the class attribute `zone_name`, subclass it per spell) plus the YAML/class-feature support auras of `natural20/utils/auras.py` (`active_auras_of`). `JsonRenderer` puts `creature_auras` on the entity tile; `map_state.py` forwards it into the 3D entity payload. 2D: `.creature-aura` CSS rings in `map.html`/`map_overlay_tiles.html` + `styles.css` (per-name styling, e.g. `.aura-investiture_of_flame`). 3D: `statusAuras.js::creatureAuraRings` + `MapScene._attachCreatureAuras` draw ground footprint rings. Token effect icons dedupe (`dict.fromkeys` in the renderer). Tests: `tests/test_creature_auras.py`, `client-3d/src/fx/statusAuras.test.js`.
- **Fireball VFX (spell and Necklace of Fireballs bead).** Both cast paths animate identically: `AreaSaveSpell.animation_extra()` (`natural20/spell/wizard_spells.py`) ships `special_effect`/`spell` (the spell id → the registered 2D renderer / 3D `spellCatalog.js` combo), `target_squares` (the exact footprint, captured in `resolve()` via `_target_squares`) and `lingering: {kind: 'fire', seconds: 6}` — fire-damage area spells linger by default; YAML `vfx_lingering` overrides the kind or disables it (`false`). `SpellAction.animation_extra()` delegates to the spell class, and crucially `UseItemAction.animation_extra()` does too, so item-triggered casts (Necklace of Fireballs, wands, scrolls — anything where `MagicSpellItem`/`SpellScroll` set `action.spell_action`) reuse the spell's renderer instead of the bare `use_item` payload. The `action_animator` spell and generic branches merge `animation_extra`; the generic branch also carries `source_pos` so 3D can anchor the projectile without an entity lookup. Lingering aftermath (cosmetic, never queued): 2D `spell_effects.js` `playLingeringFire` draws burnt decals + flickering flames on the footprint for >= 5 s; 3D `FxRuntime.lingeringFire` spawns scorch discs + flickering cone flames per cell (`scheduleLingeringVfx` in `fx/SpellEffects.js`). Tests: `tests/test_fireball_spell.py` (payload wiring), `client-3d/src/fx/spellEffects.test.js`.
- **Investiture of Flame (expansion pack `elemental_evolution`).** 5-ft emanation aura (`InvestitureFlameAuraZone`, Spirit Guardians machinery with `dc=100` = no save) + fire immunity / cold resistance + SRD light: a `light_override` effect handler (bright 30 ft, dim an additional 30 ft — the engine's `dim` is the *extra* ring, see `StaticLightBuilder.light_at`) feeds the 2D light map, the 3D token lamp (`origin: 'effect'`) and clears when the effect object is removed (`remove_effect` matches by effect-object identity, so all registrations go together). Its **Line of Flame** action (`natural20/actions/flame_line_action.py`, `class_feature_registry` feature `investiture_flame_line`): zero-arg `build_map(self)` (the web `/action` route calls `action.build_map()`; a spell-style signature 500s the button click), `preview_target_squares(battle_map, x, y)` for the `/target` hover preview (generic `_feature_action_preview` branch in `blueprints/battle.py`), and `animation_extra()` merged into `action_animator`'s payload: `special_effect='investiture_flame_line'` selects the renderer and `target_squares` carries the exact footprint. 2D VFX: `spell_effects.js` flame-band renderer; 3D: `spellCatalog.js` kind `'line'` → `FxRuntime.flameWall`. Combat log event: `investiture_flame_line` in `event_manager.py`. Tests: `tests/test_pvp_campaign_spells.py`, `n20-webapp/tests/webapp/test_flame_line_route.py`.
- **Silence.** Blocks verbal spells, speech and hearing inside, and grants thunder immunity. Creatures are not given the Deafened status.
- **Pass without Trace.** +10 Stealth, but only for creatures chosen at cast time (the 2024 emanation is simplified the same way).
- **Disguise Self.** Cosmetic. Observers see through it with an Investigation check against the spell DC (`see_through_disguise`).
- **Rope Trick.** Out of combat only. Members can't be targeted and can't attack or cast. Full map model: the rope is a real entrance object on the map and the party climbs into a generated pocket-dimension map — see [POCKET_DIMENSIONS.md](POCKET_DIMENSIONS.md).
- **Teleport (PHB 7th level).** Destination-driven: each caster keeps a personal destination database in `properties['teleport_destinations']` (`natural20/utils/teleport_destinations.py`), and an **empty database blocks the spell** (`requires_known_destination: true` gates `SpellAction.can_cast`, so no action-bar button and no AI option). Destinations are map squares (`coords`) or *anchor persons/objects* (`entity_uid`, resolving to the anchor's current position at cast time). The `select_choice` step lists every destination **with its familiarity rating** (`Tower Library (Seen casually)`), which drives the PHB d100 outcome table (`roll_outcome`): Mishap = 3d10 force per teleporter then reroll; Similar Area = nearest other map sharing an `area_themes:` tag; Off Target = 2d12 miles + 1d8 direction, landed on the destination's `off_target_map`; unresolvable map/anchor = false destination. Casting gathers the caster + up to 8 friendly creatures within 10 ft the caster can see (auto, like Rope Trick); cross-map arrival uses `place_entity_instance` and the webapp follows POVs (result type `teleport`). Manageable by DM (Console → Teleport tab, `GET/POST /dm/teleport_destinations`), by AI (MCP `dm.teleport_destination`), by game events (`apply_destination_ops`), and authored via map YAML `triggers: type: teleport_destinations` or map-object `teleport_destinations:` (`on_enter` pads). VFX: `teleport` in `spell_effects.js` + 3D `spellCatalog.js`. Tests: `tests/test_teleport_spell.py`, `n20-webapp/tests/webapp/test_teleport_destinations_routes.py`. See **`docs/TELEPORT_DESTINATIONS.md`**.
- **Maze.** The target is banished into a procedurally generated labyrinth map (`maze_map_properties` in `natural20/utils/pocket_dimension.py`) with a hostile minotaur (`templates/npcs/minotaur.yml`) spawned at the corridor cell farthest from the entrance. The trapped creature keeps its effects unrestricted (it acts and is targetable inside) and gets a `maze_escape` action: DC `escape_dc` (20) Intelligence check; creatures whose kind/race matches the YAML `auto_escape` list (minotaur, goristro) succeed automatically. Success, concentration loss, expiry, Dispel Magic on the entrance square, or the caster dismissing the spell collapses the demiplane: the target reappears on the exact square it vanished from (`zone.return_square`, nearest unoccupied if taken) and the minotaur vanishes with the space (`PocketDimensionZone.on_dismiss` unregisters any non-member entity still inside). The webapp pairs minotaur+victim as an aggressive pair after the cast so combat starts inside the labyrinth despite the walls. Cast VFX (plays on the victim before it is banished): a `maze` renderer in `spell_effects.js` (counter-rotating rune rings with labyrinth-style right-angle spokes that implode into a flash) and a `maze` combo recipe (aura + implosion burst, silver-indigo) in the 3D `client-3d/src/fx/spellCatalog.js`; both key off the spell name, so no `animation_extra()` is needed. Tests: `tests/test_maze_spell.py`, `tests/test_minotaur_charge.py`, `n20-webapp/client-3d/src/fx/spellCatalog.test.js`.
- **Fear.** 30-ft cone, WIS save or frightened with forced flight. The creature repeats the save at the end of its turn only when it can't see the caster. Victims don't drop held items.
- Xanathar's pack (`expansion_packs/xanathars_guide/`):
  - **Zephyr Strike.** No opportunity attacks, plus one surge: advantage, +1d8 force on a hit, +30 ft of movement after the attack roll.
  - **Gust.** STR save or a Medium-or-smaller creature is pushed 5 ft. Its object and sensory uses are narrative only.

Magic Weapon's bonus does not make the weapon count as magical for resistance.

### Warlock and Archfey spells (edition differences)

| Spell | 2014 (templates) | 2024 (`templates/rulesets/5e-2024/` or pack) |
|---|---|---|
| Blink | d20 at the end of each turn, 11+ goes ethereal | d6, 4+ goes ethereal |
| Phantasmal Force | 1d6 psychic per turn | 2d8 psychic per turn |
| Blade Ward | Resistance to bludgeoning, piercing and slashing from weapons for 1 round (`blade_ward.mode: resistance`) | PHB 2024 pack: concentration, attackers subtract 1d4 from attack rolls against you (`mode: attack_penalty`) |

Notes on the other spells (the same in both editions):

- **Banishment, Blink.** The target goes off-plane (`natural20/utils/off_plane.py`). Blink returns you to your own square, or to the nearest free one if it is taken. You don't choose the square. Banishment's "native to another plane" rule isn't modelled.
- **Hypnotic Pattern, Hold Monster, Dominate spells.** Use `ConditionSaveSpell`. Shaking a creature awake from Hypnotic Pattern isn't modelled.
- **Calm Emotions.** Allies become immune to charmed and frightened. The ward doesn't suppress a charm or fear that is already on them.
- **Detect Evil and Good / Detect Poison and Disease.** At the start of each turn, logs the matching creatures within range that the caster has line of sight to.
- **Contact Other Plane.** INT save, or the caster takes damage and is incapacitated. Contact Patron's free cast succeeds automatically.
- **Plant Growth.** Overgrowth covers the whole area (`movement_cost: 4`). The rule that lets you exclude some creatures isn't modelled.
- **Seeming.** Disguise Self for up to 6 creatures. Unwilling targets make a CHA save.
- Xanathar's pack: **Thunder Step** (teleport, plus 3d10 thunder to creatures near the departure square; bringing a passenger isn't modelled) and **Synaptic Static** (8d6 psychic, and failed saves become Muddled: −1d6 on attack rolls and concentration saves, INT save at the end of each turn to end it; the ability-check penalty isn't modelled).
- PHB 2024 pack: **Summon Fiend** (demon, devil or yugoloth spirit). The demon's Death Throes fire at 0 HP or when the spell ends, the devil has Devil's Sight and can mix Fiery Strike melee and ranged, and the yugoloth can teleport 30 ft after each Claws attack. The spirit vanishes at 0 HP, which ends the spell. Climb speed isn't modelled.
- **Dimension Door** (SRD). Uses `MistyStepSpell` with YAML `range: 500` and `require_los: false`, so any empty square in range works. `ai_max_destinations` caps how many squares AI auto-targeting considers. Bringing a willing creature along and the 4d6 damage for an occupied destination aren't modelled; occupied squares can't be picked.
- **Sending** (SRD). Picks a creature on the same map and logs a `sending` event, with the text taken from `spell_action.message` when set. Creatures with INT 1 or lower get the meaning but not the words (`understood: false`). It is a non-combat spell (`ai_in_combat: false`).

### Core SRD combat rules (both editions)

Fixed against the "dice tape" replays (issue #6, second batch); regression
tests live in [`tests/test_rules_bug_fixes.py`](../tests/test_rules_bug_fixes.py).

- **Reactions from combat start.** `Battle.add` seeds `reaction: 1` for every
  combatant: opportunity attacks, Shield, Counterspell and NPC reactions work
  before the creature's first turn (surprise is not modelled).
- **Pack Tactics** (`Battle.ally_within_enemy_melee_range`): the flanking ally
  must stand within 5 ft of the *target* and not be incapacitated; the ally's
  own reach and weapons are irrelevant (a bowman next to the target counts, a
  10-ft-reach ally 10 ft away does not), the ally need not be visible to the
  target, and dead allies never help.
- **Death saves without healing** (`Entity.can_gain_hit_points`): swarms and
  `no-healing` riders (`heal_override` ≤ 0, e.g. Chill Touch) can't regain
  hit points, so a natural 20 death save counts as an ordinary success — the
  creature stays down. The `death_save` event carries `no_healing: true`.
- **Protection from Evil and Good** (`natural20/spell/protection_from_evil_and_good_spell.py`):
  per-casting `ProtectionEvilAndGoodEffect` registers a
  `targeted_advantage_override` (listed creature types attack the warded
  creature at disadvantage) and a source-aware `condition_immunity` (no
  charm/fear/possession *from those types*). `Entity.immune_to_condition`
  takes an optional `source=` and every fear/charm path passes it.
- **Rage** (`natural20/entity_class/barbarian.py`): benefits require not
  wearing heavy armor (`Entity.wearing_heavy_armor`, armor items with
  `subtype: heavy`; RageAction won't activate in heavy armor, and the
  resistance / +damage / STR save-and-check advantage are all gated). Rage
  ends early when the raging creature's turn ends after attacking no hostile
  creature and taking no damage since its last turn
  (`_BarbarianTurnHooks` on the `attack_resolved` / `end_of_turn` entity
  triggers; `Battle.next_turn` now passes `{'battle': self}` to
  `end_of_turn` triggers), and on being knocked unconscious. Reckless Attack
  must be declared on/before the *first* attack of the turn (battle state
  key `attacks_this_turn`). Spellcasting and concentration are blocked while
  raging (`SpellAction.can_cast`).
- **Failing to notice a hidden creature** must not turn off the observer's
  other senses: a lost Perception contest only suppresses *visual* sight, so
  blindsight (and truesight, `properties.truesight`) still locate the hidden
  creature in range (`Map.can_see`, `hidden_undetected`).
- **Weapon catalog**: the missing SRD simple/martial weapons (`club`,
  `sickle`, `blowgun`, `flail`, `glaive`, `greatsword`, `halberd`, `maul`,
  `pike`, `war_pick`, `whip`) are defined in
  [`templates/items/weapons.yml`](../templates/items/weapons.yml); the 2024
  mastery overlay already referenced them.

### Core SRD grid, vision and resource rules (issue #6, third batch)

Reported by the "Forests and Faeries" Rust-port team after ~1,000 AI-played
games; fixed on `master` with regression tests in
[`tests/test_rules_bug_fixes.py`](../tests/test_rules_bug_fixes.py).

- **Grid distance is square-counting** (`Map.distance`,
  `Map.distance_to_square`): per "Playing on a Grid" (SRD 5.2.1 p.13) a
  diagonal step counts the same as an orthogonal one, so distance is the
  Chebyshev (chessboard) square count, not floored Euclidean.
  (11,2)→(5,7) is 6 squares = 30 ft.
- **Creatures are not walls** ("Moving Around Other Creatures"):
  - Diagonal corner-cutting checks (`PlayerCharacter` move menu) only
    require the two flanking squares to be open *terrain* — an ally, a
    downed ally or a body beside a diagonal no longer removes the option
    (`Map.placeable(..., ignore_creature_occupants=True)`).
  - When a straight one-step option is blocked only by a creature token,
    both the PC menu and `autobuild` offer the two-square path that
    *passes through* the occupied square and ends beyond it
    (`Map.passable_through`).
  - A dead creature never holds its square: `Map._entities_can_share_space`
    treats any dead occupant as shareable, so corpses are standable
    terrain-sized obstructions.
- **Line of sight is symmetric** (`Map.squares_in_path`): the Bresenham
  rasterizer now always runs from a canonical endpoint (and the result is
  flipped back to the caller's orientation), so `A→B` and `B→A` clip the
  same wall corners. A wall can no longer grant the unseen-attacker bonus
  in only one direction.
- **Areas of effect need line of effect**: the Thunderwave directional-cube
  resolver skips creatures with no `line_of_sight` from the origin
  (total cover), matching the sphere/line AoE fixes from the second batch.
- **Dodge needs sight** (`natural20/weapons.py`): the "attack rolls have
  disadvantage" penalty only applies while the dodging creature can see
  the attacker; a hidden or invisible striker in the dark is not
  penalized by Dodge.
- **Dodge/Disengage end at the start of your next turn** even when that
  turn is skipped or never arrives: `Battle.start_turn` and the
  dead-turn skip in `skip_dead_turns` clear the `dodge`/`disengage`
  status flags for unconscious / incapacitated / dead creatures (the
  `Entity.reset_turn` clear only runs on a normal turn).
- **Hiding ends on moving into clear view** (`MoveAction.apply` →
  `reveal_if_exposed`): after a hidden creature's move commits, the hide
  is broken if any conscious enemy has plain (light + line of sight)
  vision of the new square; otherwise the previous stealth value is
  restored. Hiding behind walls, in darkness or while invisible still
  works.
- **Opportunity attacks interrupt the move**
  (`MoveAction.check_opportunity_attacks`): the mover is physically placed
  on the square it is provoking from *before* the reaction resolves, so
  cover, sight and range use the real board position, and a mover knocked
  unconscious or knocked down ends its move on that square instead of
  snapping back to its starting square.
- **Deferred reactions keep the interrupted move** (Nov-26 fix): a
  player reaction taken *inside* the opportunity attack — the mover's own
  Shield or Silvery Barbs window — escapes `resolve()` as an
  `AsyncReactionHandler` carrying only the attack, so the resuming webapp
  (`/reaction` in `blueprints/battle.py` and `app.py`) used to re-run the
  attack and silently drop the interrupted move, stranding the mover even
  when Shield deflected the attack. `MoveAction` now tags the escaping
  handler with `interrupted_action`, and `/reaction` re-runs it after the
  reaction commits. 5e: the attack interrupts the move, it does not end
  it.
- **A resumed move fails closed when the attack disables the mover**
  (`MoveAction.resolve` + `Entity.available_movement`): replaying the
  interrupted path respects what the attack did — death, unconsciousness,
  stun, paralysis, petrification and sleep block the replay outright
  (`incapacitated()` guard); grapple leaves no movement budget; restraint
  zeroes `speed()` (both `Entity.speed` and the `PlayerCharacter.speed`
  override, and a 0 speed now also caps in-battle `available_movement`,
  even mid-turn after a Dash top-up). A prone (toppled but conscious)
  mover still crawls the rest of the path. If the reaction *displaced*
  the mover (push rider, knockback, teleport) the stale path never
  teleports it back: the move resumes from the current square when that
  square is still on the path, and is otherwise dropped with the movement
  budget unspent. Regression tests: `tests/test_rules_bug_fixes.py`
  (`DeferredReactionKeepsInterruptedMoveTest`, `DeadMoverCannotResumeMoveTest`,
  `InterruptedMoveDisablementTest`, `DisplacedMoverResumeTest`).
- **One concentration save per hit** (`Entity.take_damage` +
  `Battle.commit`): an attack whose damage lands as several items
  (weapon hit plus `additional_damage` riders) pools the damage through
  the shared `_hit_state['concentration_damage']` and rolls a single
  Constitution save at the pooled DC after the whole hit is committed
  (`Entity._concentration_damage_check`,
  `Battle._pending_concentration_checks`).
- **Bless/Bane on death saving throws** (`Entity.death_saving_throw`):
  death saves are saving throws, so the d4 riders join the d20 (the
  `DieRolls` sum keeps `nat_20()`/`nat_1()` reading the d20 face).
- **Scorching Ray re-aims lost rays** (`ScorchingRaySpell.resolve` /
  `.apply`): each ray is tagged `ray_index` at resolve; rays resolve one
  at a time (damage applied before the next ray is rolled — see
  "Sequential ray resolution" above), and when a ray's target is already
  dead by the time the ray is rolled, it re-aims at the nearest living
  enemy the caster can see within range and makes a fresh attack roll
  (logged as a `spell_ray_retarget` event).
- **Free casts don't spend slots** (`Spell.consume` +
  `spell_requirements.spells_this_turn_issue`): every `casted_spells`
  entry now carries `slot_paid`; the 2024 "One Spell with a Spell Slot
  per Turn" limit only counts casts that actually paid a slot, while the
  2014 bonus-action-cantrip rule keeps using the spell level. Players can
  also opt to pay a slot and save a free/feature use via
  `SpellAction.use_slot` (AI keeps the free-cast-first default).
- **Font of Magic conversion** (`natural20/actions/create_spell_slot_action.py`):
  `CreateSpellSlotAction` (`action_type: create_spell_slot`, bonus
  action) turns Sorcery Points into a level 1-5 spell slot at the SRD
  costs 2/3/5/6/7; it is offered to any creature with the
  `font_of_magic` class feature and appears in `available_actions`.
  Sorcery points persist through `properties['sorcery_points']` as before.
  See the fourth batch below for the level gate and the reverse direction.

### Rules follow-ups (issue #6, fourth batch: Nov-23 note + Nov-24 report)

The same team compared `5187e276` with their Rust port and reported a few
behaviours where the two engines diverge (Nov-23 note), plus one fresh
replay bug (Nov-24). Regression tests are in the same
[`tests/test_rules_bug_fixes.py`](../tests/test_rules_bug_fixes.py) file.

- **Unconscious enemies can't spot a hider** (`MoveAction.reveal_if_exposed`):
  the observer loop skips any creature that is not conscious, not just
  dead ones, so a 0-HP goblin no longer breaks a Hide. (Checking every
  square of the path and re-checking stationary hiders when an enemy
  moves are deliberate design choices on our side, not bugs.)
- **The 2024 one-slot limit looks at the *incoming* cast too**
  (`spell_requirements.spells_this_turn_issue(pays_slot=...)`): a cast
  that spends no slot — free/feature at-will, Mystic Arcanum, scroll,
  cantrip — never conflicts, in either order. `SpellAction.can_cast`
  derives `pays_slot` from `as_scroll`, level 0, or a
  `class_mechanics.free_cast_pool_for` hit at the spell's own level
  (the default builder uses the free pool first).
- **Dodge ends early on incapacity or lost speed** (`Entity.end_dodge` /
  `Entity.dodge`): SRD Dodge says the benefit ends early if you become
  incapacitated **or if you lose your speed**. `make_unconscious` clears
  the `dodge` status immediately (like Rage), and `Entity.dodge`
  re-checks `incapacitated()`, `grappled()` and `speed() <= 0` on read —
  a dodging creature that gets grabbed (or restrained) stops imposing
  Disadvantage, and healing it before its next turn does not restore the
  Dodge.
- **Flexible Casting is level-gated and two-way**
  (`CreateSpellSlotAction`): the SRD table gates the highest *creatable*
  slot by sorcerer level (`MIN_CREATOR_LEVELS`: level 2/3/5/7/9 create
  slots 1-5), so a level-2 sorcerer only ever sees level-1 slots; the
  reverse conversion (slot -> 2/3/5/6/7 points, `convert_slot_to_points`
  action item, `Sorcerer.recover_sorcery_points`) is offered when a slot
  exists and the gain stays within the Font of Magic pool maximum.
- **Blind attacks respect legend-defined walls** (`unseen_targets.blind_attack_issue`,
  Nov-24 report): the total-cover test was the literal `'#'` glyph in
  `base_map`, so a creature heard standing *inside* an `H` Stone Wall
  (legend-defined) could be hit through it. It now calls
  `Map.wall(x, y)`, which also covers legend glyphs and wall objects.
- **Move through a run of creatures, straight or diagonal**
  (`natural20/utils/movement.py:pass_through_creature_run`): the batch-3
  "pass through the one creature blocking the corridor" option could not
  cross two allies in a row or a diagonal line of bodies. The PC menu and
  `autobuild` now walk the whole ray of creature-blocked squares (keeping
  the terrain corner rule for diagonals) and offer the path ending just
  beyond the run.
- **An opportunity attack only stops the mover if it knocked it down**
  (`MoveAction.check_opportunity_attacks`): the knock-down check recorded
  "the mover is prone after the attack", which also caught a creature
  that was *already* prone and crawling. A crawling creature that
  survives the reaction now finishes its path; only a knock-down from
  this very attack cuts the move short (it still ends on the provoking
  square).
- **Squeezing actually sets its status and owns the footprint**
  (Nov-25 report, Large creatures): `Map.move_to` used to call the
  read-only `Entity.squeezed()` getter, so the `squeezed` status was
  never set and nothing downstream saw it. `Entity.do_squeeze()` is the
  setter now. `Map.entity_squares` / `entity_squares_at_pos` default to
  the creature's own status (`squeeze=None`): while squeezed, a Large
  creature *occupies, threatens and is targeted as* its single reduced
  cell — including cells the 2x2 body used to cover inside walls.
  `MoveAction` trims its path with `placeable(..., squeeze=True)` so a
  move may END squeezed, matching the reachable-squares menu (which
  already pathfinds through squeeze-only gaps). The squeeze attack
  modifiers (disadvantage for the squeezing creature, advantage on
  attacks against it — our engine's model of the SRD 5.1 ±2) are
  edition-gated by `Ruleset.squeeze_attack_modifiers()`: on for 2014,
  off for 2024, where squeezing is purely a movement constraint. The +1
  movement cost per squeezed square applies in both editions
  (`natural20/utils/movement.py`).
- **Cover takes the GREATEST cover over all square pairs**
  (`natural20/utils/ac_utils.cover_calculation`): with multi-square
  creatures, the result used to be decided by the first source-target
  square pair that had any LOS line, making it loop-order dependent.
  Every pair with line of sight is now scanned and the best cover wins,
  matching the DMG grid convention ("draw lines to each of the target's
  squares; apply the greatest applicable cover"). Pairs without LOS are
  skipped and never lower the target's cover; unreachability is the
  separate LOS check callers already do.
- **Melee reach is a Chebyshev ring around the BODY squares**
  (`Entity.melee_squares`): reach covers every square within
  `melee_distance` of ANY body square, minus the body itself. A Medium
  creature keeps the classic 8-cell ring; a Large 2x2 creature with 5-ft
  reach threatens the 12 cells around it. The old anchor-offset math
  collapsed the Large ring to 8 wrong cells (and `adjacent_only` leaked
  the body's own squares because tuples were tested against lists).
  While squeezed, the ring follows the squeezed cell.
- **A Large grappler never drops its catch inside its own body**
  (`MoveAction` + `drag_square_free(..., grappler_stay_squares=)`): a
  2x2 grappler only partly vacates its old footprint. The grappler's own
  path is now trimmed *before* the drag trails are built, and the
  squares the grappler still occupies at the move's end block the
  target's trail end, so a 2x2 grappler stepping west or north cannot
  leave its catch under itself.
- **SRD 5.2.1 Ogre and Owlbear overlays**
  (`templates/rulesets/5e-2024/npcs/`): full NPC sheets shadow the base
  templates when the campaign runs `ruleset: 5e-2024` (Ogre 68 HP
  8d10+24, bludgeoning Greatclub, melee-or-thrown Javelin, passive
  Perception 8; Owlbear climb 40, Perception +5 / Stealth +2, passive
  15, Multiattack two Rend +7 2d8+5 slashing, no Keen Sight and Smell).
  The 2014 base templates were also corrected to the SRD 5.1 text
  (Ogre 59 = 7d10+21 / 450 XP / Stealth -1 / bludgeoning Greatclub;
  Owlbear 59 = 7d10+21, `perception` spelling, claws 14 = 2d8+5
  slashing; hit-dice formulas must stay consistent with the listed
  maximum — Nov-29 follow-up).

### Rules follow-ups (issue #34: 2024 Warlock vs SRD 5.2.1)

Reported against the 2024 Warlock (Fiend) build. Regression tests:
[`tests/test_hellish_rebuke.py`](../tests/test_hellish_rebuke.py),
[`tests/test_warlock_2024_features.py`](../tests/test_warlock_2024_features.py),
[`tests/test_stunned_movement.py`](../tests/test_stunned_movement.py),
[`tests/test_divine_smite.py`](../tests/test_divine_smite.py),
[`tests/test_absorb_elements.py`](../tests/test_absorb_elements.py) and
[`n20-webapp/tests/webapp/test_eldritch_blast_route.py`](../n20-webapp/tests/webapp/test_eldritch_blast_route.py).

- **Reactions take place immediately after their trigger** (Q1;
  `Entity.take_damage`). SRD 5.2.1: *"In terms of timing, a Reaction
  takes place immediately after its trigger unless the Reaction's
  description says otherwise."* The damage-triggered reaction window
  (Hellish Rebuke, Absorb Elements —
  `natural20/utils/attack_util.after_take_damage_hook`) now opens after
  the triggering hit has fully resolved: HP is applied and the
  death-save / unconscious / beast-form-drop follow-ups have run. A
  Warlock knocked out by the very blow that triggers Hellish Rebuke is
  already Unconscious — Incapacitated means no reactions — so no Rebuke
  fires; a Warlock at 1 HP still answers. Absorb Elements'
  retroactive resistance still halves the triggering hit: the mitigated
  portion is healed back onto the target and the pooled concentration
  damage shrinks by it.
- **Temporary HP still counts as "dealt damage"** (Q2). The reaction
  gate mirrors the concentration gate (`should_trigger_damage`): a hit
  fully absorbed by temporary HP opens the damage-reaction window just
  like a Concentration save does; a hit that deals no damage opens
  nothing.
- **Eldritch Blast resolves beam-after-beam** (Q3;
  `natural20/spell/eldritch_blast_spell.py`). Beams work like
  Scorching Ray's rays: the target list is locked at cast time
  (`select_target` with `num` = beam count from level), each beam rolls
  its own attack and damage, and results feed the next beam — a target
  dropped by beam 1 is dead for beam 2, and a beam-1 Repelling Blast
  push lands before later beams resolve. `EldritchBlastSpell.resolve`
  lands each beam's damage (`_apply_ray_damage_now`) and push before it
  rolls the next beam, as Scorching Ray does (issue #28). When a beam's
  target is dead by the time the beam is rolled (killed by an earlier
  beam or an interrupting reaction), it re-aims at the nearest living
  opposing enemy the caster can see within range (no total cover,
  `_ray_retarget_candidate`), the attack is rolled there (logged as
  `spell_ray_retarget`), and a hit deals normal damage and carries its
  own Repelling Blast push.
- **Repelling Blast push is optional** (Q4). With the invocation, the
  cast opens a push menu — Push 10 ft / Push 5 ft / No push
  (`select_choice`, `ai_first_only` so AI builds don't multiply every
  target combination by every choice) — before targets are picked. The
  answer is stored as `push_choice_ft` on the action (`None` = the
  invocation's full distance) and only *narrows* each hit's push
  (`min(choice, invocation)`); choosing 0 drops the push item entirely.
  The VTT posts the answer as a top-level `choice` (the build-chain gate
  is `if choice is not None`, so 0 is a valid answer), AI/MCP pass
  `opts.choice`.
- **"Straight away from you" when not aligned** (Q4;
  `Entity.push_from`). The push direction is resolved against the
  target's *bounding box*: source due north/south/east/west of the box
  pushes straight along that axis; source at a diagonal corner pushes
  diagonally; anything else (the source is neither axis-aligned nor at a
  corner — e.g. reach-attacking from two squares off) falls back to a
  push along the sign of the delta on both axes, i.e. the nearest
  diagonal-ish direction away from the pusher. The feet offset is
  converted to squares via `feet_per_grid`, then walked one square at a
  time to the furthest legal square (terrain, occupants and map edges
  respected), stopping early when blocked.
- **Stunned keeps its Speed in 2024** (Q5; `Entity.speed`,
  `PlayerCharacter.speed`, `Ruleset.stunned_sets_speed_zero`). SRD
  5.2.1 sets "Speed 0" only for Paralyzed, Petrified and Unconscious
  (plus the engine's `sleep`/`dead` equivalents); Stunned instead loses
  Actions, Bonus Actions and Reactions through Incapacitated. So
  `Entity.speed()` returns 0 for the zero-Speed statuses in both
  editions, while Stunned goes through the ruleset hook: 2014 Stunned
  says "can't move" (speed 0), 2024 keeps the creature's Speed.
  `Battle.while_active`'s incapacitated branch refreshes the turn
  (`reset_turn` grants the movement budget from Speed), zeroes the
  action / bonus action / reaction / reaction-spell budgets, fires a
  `turn_skipped` event and still plays the turn through the controller
  callback (mirroring the webapp's `ai_loop`): a 2024 stunned creature
  walks its full Speed off its own turn, while paralyzed / unconscious
  creatures come out of `MoveAction` with a 0 budget.
- **Divine Smite works with thrown melee weapons in 2024** (Q6;
  `Paladin._is_valid_melee_hit`). SRD 5.2.1's trigger is *"immediately
  after hitting a target with a Melee weapon or an Unarmed Strike"*, and
  the Javelin is a Simple **Melee** weapon with the Thrown property — so
  a thrown Javelin (or Handaxe, Spear, …) hit qualifies in 2024, and
  Unarmed Strikes qualify too. 2014 keeps its narrower trigger ("when
  you hit a creature with a melee weapon attack"): thrown hits are
  rejected (a thrown manufactured weapon makes a *ranged* weapon
  attack) and Unarmed Strikes don't count. Weapons whose type is
  `ranged_attack` (the Dart) never qualify in either edition.

## SRD 5.2 Paladin features and devotions (2024)

- **Spellcasting at level 1** (`natural20/entity_class/paladin.py::PALADIN_SPELL_SLOT_TABLE_2024`
  + `templates/rulesets/5e-2024/char_classes/paladin.yml`): the 2024 Paladin
  gets Spellcasting at level 1 with two 1st-level slots (2014 keeps level 2 /
  zero). The slot table is chosen by `Ruleset.name`, so the same fixture
  characters differ per edition.
- **Divine Smite is a spell (2024)**: `Ruleset.paladin_smite_is_spell()` gates
  the 2024 behavior — the after-hit offer requires an unspent **Bonus
  Action** and spends the slot at cast time like any spell (`SpellAction`-
  style consumption inside `DivineSmiteAction`). 2014 keeps the free
  class-feature smite. Slot-funded smites stay open to any paladin
  spellcaster (the engine does not model paladin preparation choices).
- **Paladin's Smite (level 2)** (`free_casts` entry + `paladins_smite` pool
  in `_init_paladin_feature_pools`): Divine Smite becomes always prepared
  (`extra_prepared_spells`) and gains one **slot-less cast per Long Rest**;
  the free cast appears as a `slot_level 0` "Free Divine Smite" option in
  the after-hit reaction menu and is paid by the pool.
- **Lay On Hands is a Bonus Action (2024)**:
  `Ruleset.lay_on_hands_action_cost()` (`action` in 2014, `bonus_action` in
  2024) is honored by `LayOnHandsAction.can`/`apply`.
- **Turn Undead (Channel Divinity)**
  (`natural20/actions/turn_undead_action.py`): 30-ft, Wisdom save or the
  Undead is frightened of the caster for 1 minute and *must* spend its turn
  fleeing (no reactions, per SRD 5.1 "The turned creature can't take
  reactions"); 2024 additionally forbids the Dash (movement-only flee, the
  Incapacitated reading) and ends early if the caster is Incapacitated. The
  fear ends early on damage in both editions. It rides the source-linked
  fear table (`natural20/utils/fear.py` `apply_fear` with
  `spends_turn_fleeing` / `no_dash` / `blocks_reaction` /
  `end_if_source_incapacitated`), which `GenericController.select_action`
  and `Entity.has_reaction` enforce. Destroy Undead (the 2014 CR cap) is
  2014-only; SRD 5.2.1 has no destroy option on Turn Undead (Sear Undead is
  a separate, still-unimplemented 2024 Cleric feature).
- **Faithful Steed (level 5)** (`templates/rulesets/5e-2024/char_classes/paladin.yml`):
  Find Steed is always prepared (class `free_casts` entry) and casts once
  per Long Rest without a slot; the `faithful_steed` pool is created in
  `natural20/entity_class/paladin.py::_init_paladin_feature_pools` (the
  paladin is a mixin class, so YAML `resource_pools` do not apply).
- **Find Steed** (`natural20/spell/find_steed_spell.py` +
  `templates/npcs/otherworldly_steed.yml`) scales the Otherworldly Steed
  block per slot level (AC 10+level, HP 5+10/level, Fly 60 at level 4+,
  slam = caster's spell attack, 1d8+level radiant/psychic/necrotic by the
  chosen Celestial/Fey/Fiend type), joins the caster's initiative like a
  familiar, and replaces any previous steed on recast. The steed's bonus
  actions (Fell Glare / Fey Step / Healing Touch) are PHB-only options not
  in SRD 5.2.1; the Life Bond telepathic link stays DM-adjudicated
  (documented simplification).
- **Smite of Protection** (`natural20/utils/holy_nimbus.py`): every
  `DivineSmiteAction.apply` grants the paladin and allies inside the Aura
  of Protection half cover (the generic stacked `ac_bonus` effect, +2 AC)
  until the start of the paladin's next turn (an entity `start_of_turn`
  hook on the caster).
- **Holy Nimbus** (`natural20/actions/holy_nimbus_action.py`, bonus
  action, 1/Long Rest pool `holy_nimbus`, recoverable with a level 5 slot
  via `opts['consume_slot']`): a `HolyNimbusZone` emanation (Spirit
  Guardians-shaped, no save) deals Charisma-mod + PB radiant to enemies
  starting their turn in the aura, and the **Holy Ward** gives advantage
  on saving throws *forced by a Fiend or Undead* — `Entity._roll_save_throw`
  consults `holy_nimbus.holy_ward_save_advantage(self, opts['source'])`,
  so save callers pass `opts['source']` whenever a creature forces the save.
- **Feature placement**: SRD 5.2.1 prints Smite of Protection at Oath
  level 15 and Holy Nimbus at 20; the Player's Handbook 2024 moves them to
  3 and 11 — that overlay is
  `expansion_packs/players_handbook_2024/char_classes/paladin.yml`
  (`sacred_oaths.oath_of_devotion`).

## Aid and max-HP bonuses

Aid (`natural20/spell/aid_spell.py`) uses a generic stacked `max_hp_bonus`
effect evaluated in both `Entity.max_hp` and `PlayerCharacter.max_hp`, so
healing, overheal clamping and death checks see the raised maximum; the
bonus rides on the per-cast spell properties (`aid_bonus`) and drops when
the spell is dismissed or expires (current HP then clamp on the next
heal/damage change, matching the SRD's "when the spell ends" wording).

## Command and Zone of Truth enforcement

- **Command** (`natural20/spell/command_spell.py`) attaches a
  `CommandedEffect` (status `commanded`) that expires at the end of the
  target's next turn (same hook pattern as `TimedConditionEffect`).
  `GenericController` enforces it: flee reuses `utils/fear.flee_choice`,
  grovel is `ProneAction`, halt refuses action+move, drop unequips held
  weapons, approach re-targets the move menu on the commander. Manually
  controlled characters get the status + a combat-log line and the DM
  adjudicates (documented simplification).
- **Zone of Truth** (`natural20/spell/zone_of_truth_spell.py`) is a
  non-concentration `PersistentAoEZone`; a failed Charisma save attaches
  an `action_restriction` effect forbidding the `speak` action kind while
  the creature stands in the area. Truthful-but-reluctant roleplay stays
  with the DM/chat.

## Changing edition mid-campaign

Edit `game.yml` only. Treat it as a **migration**: rebuild or re-check PCs
(ability scores are baked at chargen). Not a mid-session toggle.

## Legal

SRD 5.2 content is CC BY 4.0 — see [`docs/ATTRIBUTION_SRD.md`](ATTRIBUTION_SRD.md).
Do not copy non-SRD copyrighted PHB/MM text into `templates/` or `natural20/`.
