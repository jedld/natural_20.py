"""Generic prompt builders for campaign tokens and title backgrounds.

Campaign-specific token/portrait styles and scene backdrops live in each campaign's
``asset_prompts.yml`` (see ``natural20.image_gen.campaign_prompt_profile``).
``game.yml`` may still set ``asset_theme`` for a short mood string in prompts.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from natural20.image_gen.campaign_prompt_profile import CampaignPromptProfile

# CLIP text encoders (FLUX / SD) truncate at 77 tokens; keep prompts conservative.
CLIP_MAX_TOKENS = 77
CLIP_MAX_WORDS = 65
# Gallery/custom prompts tokenize longer (punctuation, short words); stay well under 77 tokens.
CLIP_GALLERY_MAX_WORDS = 48
CLIP_NEGATIVE_MAX_WORDS = 40


TOKEN_NEGATIVE = (
    "text, watermark, logo, UI, frame collage, multiple characters, full body distant, "
    "blurry, low quality, deformed hands, extra limbs, photograph of real person"
)

BACKGROUND_NEGATIVE = (
    "text, title text, watermark, logo, UI overlay, modern city, cars, neon cyberpunk, "
    "bright cheerful daylight, cartoon sticker sheet"
)


def _resolve_profile(profile: CampaignPromptProfile | None) -> CampaignPromptProfile:
    if profile is not None:
        return profile
    from natural20.image_gen.campaign_prompt_profile import CampaignPromptProfile

    return CampaignPromptProfile.default()


def clip_word_limit(text: str, max_words: int = CLIP_MAX_WORDS) -> str:
    """Trim prompt text to a CLIP-safe word budget (keeps the start)."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    words = cleaned.split()
    if len(words) <= max_words:
        return cleaned
    return " ".join(words[:max_words]).rstrip(".,;:")


def normalize_for_clip(text: str) -> str:
    """Collapse whitespace and replace patterns that inflate CLIP token counts."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    cleaned = re.sub(r"\bD\s*&\s*D\b", "DnD", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bpainterly fantasy DnD halfling\b", "painterly fantasy halfling", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def estimate_clip_tokens(text: str) -> int:
    """Rough CLIP token estimate without loading the tokenizer."""
    cleaned = normalize_for_clip(text)
    if not cleaned:
        return 0
    words = cleaned.split()
    punctuation = sum(cleaned.count(c) for c in ",.;:!?()[]\"'")
    specials = len(re.findall(r"[&/\\-]", cleaned))
    return max(len(words), int(len(words) * 1.12) + punctuation + specials)


def fit_gallery_prompt(text: str, max_words: int = CLIP_GALLERY_MAX_WORDS) -> str:
    """Normalize and trim gallery/custom diffusion prompts for CLIP safety."""
    return clip_word_limit(normalize_for_clip(text), max_words=max_words)


def fit_negative_prompt(text: str, max_words: int = CLIP_NEGATIVE_MAX_WORDS) -> str:
    return clip_word_limit(normalize_for_clip(text), max_words=max_words)


def fit_clip_prompt(*segments: str, max_words: int = CLIP_MAX_WORDS) -> str:
    """Join prompt segments and enforce a CLIP-safe word budget."""
    parts = [re.sub(r"\s+", " ", (segment or "").strip()) for segment in segments if segment and segment.strip()]
    return clip_word_limit(". ".join(parts), max_words=max_words)


def npc_visual_description(npc: dict[str, Any]) -> str:
    """Physical look for diffusion prompts; prefers outward_appearance over role description."""
    outward = (npc.get("outward_appearance") or "").strip()
    if outward:
        return outward
    return (npc.get("description") or "").strip()


def campaign_theme_blurb(campaign_meta: dict[str, Any]) -> str:
    title = campaign_meta.get("title") or campaign_meta.get("name") or "fantasy campaign"
    if isinstance(title, list):
        title = " ".join(str(part) for part in title)
    description = (campaign_meta.get("description") or "").strip()
    asset_theme = (campaign_meta.get("asset_theme") or "").strip()
    parts = [str(title), description, asset_theme]
    return ". ".join(part for part in parts if part).strip()


def campaign_asset_mood(campaign_meta: dict[str, Any]) -> str:
    """Short mood string for image prompts — avoids story-length campaign descriptions."""
    asset_theme = (campaign_meta.get("asset_theme") or "").strip()
    if asset_theme:
        return clip_word_limit(asset_theme, 12)
    title = campaign_meta.get("title") or campaign_meta.get("name") or ""
    if isinstance(title, list):
        title = title[0] if title else ""
    return clip_word_limit(str(title).strip(), 8)


def scene_backdrop(scene: str, profile: CampaignPromptProfile | None = None) -> str:
    return _resolve_profile(profile).scene_backdrop(scene)


def npc_full_body_prompt(
    *,
    name: str,
    kind: str,
    description: str,
    race: str | None = None,
    scene: str = "tavern",
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    resolved = _resolve_profile(profile)
    race_bit = f"{race} " if race else ""
    subject = f"Full body illustration of {name}, a {race_bit}{kind.replace('_', ' ')}"
    desc = clip_word_limit((description or "").replace("\n", " "), 28)
    scene_bit = resolved.scene_backdrop(scene)
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    return fit_clip_prompt(
        subject,
        desc,
        scene_bit,
        resolved.full_body_style,
        f"Mood: {mood_bit}" if mood_bit else "",
        max_words=CLIP_MAX_WORDS,
    )


def npc_scene_portrait_prompt(
    *,
    name: str,
    kind: str,
    description: str,
    race: str | None = None,
    scene: str = "tavern",
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    resolved = _resolve_profile(profile)
    race_bit = f"{race} " if race else ""
    subject = f"Portrait of {name}, a {race_bit}{kind.replace('_', ' ')}"
    desc = clip_word_limit((description or "").replace("\n", " "), 28)
    scene_bit = resolved.scene_backdrop(scene)
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    return fit_clip_prompt(
        subject,
        desc,
        scene_bit,
        resolved.portrait_style,
        f"Mood: {mood_bit}" if mood_bit else "",
        max_words=CLIP_MAX_WORDS,
    )


def npc_token_prompt(
    *,
    name: str,
    kind: str,
    description: str,
    race: str | None = None,
    alignment: str | None = None,
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    resolved = _resolve_profile(profile)
    race_bit = f"{race} " if race else ""
    align_bit = f", {alignment}" if alignment else ""
    subject = f"VTT bust of {name}, a {race_bit}{kind.replace('_', ' ')}{align_bit}"
    desc = clip_word_limit((description or "").replace("\n", " "), 30)
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    return fit_clip_prompt(
        subject,
        desc,
        resolved.token_style,
        f"Mood: {mood_bit}" if mood_bit else "",
        max_words=CLIP_MAX_WORDS,
    )


def login_background_prompt(
    *,
    title: str,
    description: str,
    theme_keywords: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    resolved = _resolve_profile(profile)
    theme = theme_keywords or "medieval fantasy, warm afternoon light"
    desc = clip_word_limit((description or "").replace("\n", " "), 40)
    return fit_clip_prompt(
        f"Cinematic wide establishing shot for D&D campaign '{title}'",
        desc,
        resolved.login_scene,
        f"Atmosphere: {clip_word_limit(theme, 12)}",
        "No readable text, no UI, painterly 16:9, warm volumetric lighting",
        max_words=75,
    )


def character_selection_background_prompt(
    *,
    title: str,
    description: str,
    theme_keywords: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    resolved = _resolve_profile(profile)
    theme = theme_keywords or "medieval fantasy, warm afternoon light"
    desc = clip_word_limit((description or "").replace("\n", " "), 35)
    return fit_clip_prompt(
        f"Character selection splash art for D&D campaign '{title}'",
        desc,
        resolved.character_selection_scene,
        f"Atmosphere: {clip_word_limit(theme, 12)}",
        "No readable text, no UI, painterly 16:9, warm heroic lighting",
        max_words=75,
    )


def character_portrait_prompt(
    *,
    name: str,
    description: str,
    race: str | None = None,
    character_class: str | None = None,
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    resolved = _resolve_profile(profile)
    race_bit = f"{race.replace('_', ' ')} " if race else ""
    class_bit = f"{character_class.replace('_', ' ')} " if character_class else ""
    subject = f"Character select portrait of {name}, {race_bit}{class_bit}fantasy adventurer".replace("  ", " ")
    desc = clip_word_limit((description or "").replace("\n", " "), 35)
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    return fit_clip_prompt(
        subject,
        desc,
        resolved.portrait_style,
        f"Mood: {mood_bit}" if mood_bit else "",
        max_words=CLIP_MAX_WORDS,
    )


ICON_NEGATIVE = (
    "text, letters, watermark, logo, UI frame, multiple items, busy background, "
    "photorealistic, 3d render, painterly illustration, cinematic scene, landscape, "
    "forest, dungeon interior, character, creature, demon, devil, imp, face, "
    "portrait, person, hands, full body, dark moody atmosphere, vignette, blurry, "
    "modern gun, rifle, pistol, firearm, sniper scope, long barrel, low quality"
)

DEFAULT_ICON_STYLE = (
    "flat vector fantasy game icon, bold dark outline, simple gradient fills, "
    "centered symbol, plain light gray background"
)

SPELL_ICON_COMPOSITION = (
    "single symbolic spell effect only, flat vector art, bold dark outline, "
    "bright saturated colors, no characters, no scenery"
)

_SPELL_VISUAL_HINTS: dict[str, str] = {
    "message": (
        "curved magical sound wave arcs and whisper lines, copper wire coil motif, "
        "silent telepathy symbol"
    ),
    "teleport": (
        "swirling arcane portal circle with runes, silhouette dissolving into "
        "sparkling mist trails, dimensional gateway"
    ),
    "stinking_cloud": (
        "billowing sickly green-yellow toxic gas cloud, nauseating vapor fumes"
    ),
    "minor_illusion": (
        "shimmering translucent ghost image fragment, magic sparkle and wand tip, "
        "floating illusion glyph"
    ),
    "misty_step": (
        "silvery mist swirl with footprints vanishing, short-range blink portal"
    ),
    "darkness": (
        "black void sphere with curling shadow tendrils, magical darkness orb"
    ),
    "detect_magic": (
        "open eye with arcane aura rings, magical sight symbol"
    ),
    "grease": (
        "spilled oil puddle with slick shine, slippery grease splash"
    ),
    "hex": (
        "cursed purple-green hex sigil over a shadowed figure, warlock curse mark"
    ),
    "blight": (
        "withered black plant and crumbling leaves, necrotic green-black energy, "
        "desiccated vine"
    ),
    "invisibility": (
        "fading translucent silhouette, shimmering empty outline, invisibility cloak"
    ),
    "greater_invisibility": (
        "fully vanished figure outlined in faint silver sparkles, greater invisibility"
    ),
    "searing_smite": (
        "burning sword strike with white-hot flames along the blade, paladin smite"
    ),
    "tiny_hut": (
        "hemispherical shimmering dome of force, Leomund shelter bubble"
    ),
    "leomunds_tiny_hut": (
        "hemispherical shimmering dome of force, Leomund shelter bubble"
    ),
    "wrath_of_the_storm": (
        "cleric storm wrath symbol, blue-white lightning bolt through a storm cloud"
    ),
    "shining_smite": (
        "sword strike bursting with brilliant golden radiant light, glowing halo outline, paladin smite"
    ),
    "beacon_of_hope": (
        "radiant lighthouse beacon of warm golden light, rising hopeful rays, divine blessing"
    ),
    "daylight": (
        "blazing miniature sun orb radiating bright daylight rays"
    ),
    "remove_curse": (
        "dark chains of a curse shattering around a glowing holy rune"
    ),
    "aura_of_vitality": (
        "soft green and gold healing aura ring with rising life sparkles"
    ),
    "ensnaring_strike": (
        "arrow wrapped in thorny green vines lashing outward, binding briar coils"
    ),
    "hail_of_thorns": (
        "arrowhead bursting into a spray of sharp wooden thorns, scattering barbs"
    ),
    "spike_growth": (
        "patch of ground bristling with sharp brown thorns and spikes, hazardous terrain"
    ),
    "silence": (
        "translucent pale blue sphere with a crossed-out sound wave, muted stillness"
    ),
    "magic_weapon": (
        "plain steel sword glowing with blue arcane runes along the blade, enchantment"
    ),
    "pass_without_trace": (
        "faint footprints fading into soft grey shadow and mist, stealth"
    ),
    "disguise_self": (
        "theatrical mask shimmering with violet illusion sparkles, changing face"
    ),
    "rope_trick": (
        "coiled rope rising straight up into a glowing rectangular doorway in the air"
    ),
    "fear": (
        "dark purple cone of swirling nightmare shapes with a screaming shadow face"
    ),
    "zephyr_strike": (
        "swift white wind swirl wrapped around an arrow, gust trails, speed"
    ),
    "gust": (
        "curling pale blue wind gust with leaves blowing sideways, push of air"
    ),
    # Effect-tile slugs (status icons on tokens)
    "sacred_weapon": (
        "longsword glowing with holy white light and radiant aura, consecrated blade"
    ),
    "no_healing": (
        "withered black necrotic wound with broken red heart, healing blocked symbol"
    ),
    "next_attack_advantage": (
        "golden upward double chevron above a sword, advantage symbol"
    ),
    "attack_option": (
        "knight crest sword with focused golden spark, special combat technique"
    ),
    "giant_ancestry": (
        "stone giant rune carved in grey granite, ancestral giant power"
    ),
    "large_form": (
        "growing silhouette with upward arrows, size enlarge symbol"
    ),
    "consumable_buff": (
        "small glass vial with glowing swirling liquid and rising sparkles, drunk potion boon"
    ),
    "acid_arrow": (
        "green acid droplets sizzling and eating into skin, lingering acid burn"
    ),
    "ray_of_sickness": (
        "sickly green nauseous swirl over a pale face, poisoned symbol"
    ),
    "silence_ward": (
        "muted mouth with a translucent blue sound-blocking bubble, silenced"
    ),
    "disguise_self": (
        "theatrical mask shimmering with illusion sparkles, magical disguise"
    ),
    "rope_trick": (
        "rope rising into a shimmering hidden doorway in the air, extradimensional refuge"
    ),
    "frostbite": (
        "glacier-blue frost crystals with spreading white rime, bitter cold burst glyph"
    ),
    "create_bonfire": (
        "small conjured campfire flame with dancing orange sparks, glowing bonfire embers"
    ),
    "healing_spirit": (
        "translucent four-legged spirit beast of soft green healing light, glowing summon outline"
    ),
    "summon_elemental": (
        "swirling elemental vortex quadrant of flame, water, wind and stone, conjuration circle"
    ),
    "wind_walk": (
        "billowing pale mist figure shape with swift wind swirls and motion streaks"
    ),
    "freedom_of_movement": (
        "snapped manacle chains with a striding boot and light motion swirls, unbound stride"
    ),
    "regenerate": (
        "glowing green knitting light around a limb outline, mending sparks, restorative spiral"
    ),
    "wall_of_thorns": (
        "thick braided bramble wall of sharp thorns, green-brown tangled briar barrier"
    ),
    "wall_of_force": (
        "translucent pale-blue shimmering force pane with faint glowing edges, "
        "invisible barrier made of magical force"
    ),
    "confusion": (
        "overlapping dizzy swirl spirals with orbiting stars and tilted discordant glyphs"
    ),
    "conjure_animals": (
        "conjuration light burst with stag, boar and owl silhouettes forming from sparks"
    ),
    "plant_growth": (
        "surging tangle of thick green vines and knee-high brambles bursting from soil, "
        "difficult-terrain glyph"
    ),
    "investiture_of_flame": (
        "elemental flame transformation aura with dripping fire droplets and ember wings"
    ),
    "rune_strike": (
        "carved glowing rune on a weapon blade edge, arcane sigil with strike sparks"
    ),
    "defensive_cast": (
        "arcane ward shield glyph with radiant barrier rim and bulwark sparkles"
    ),
    "levitate": (
        "floating figure hovering above the ground with upward motion swirls, "
        "levitation spell glyph"
    ),
    "greater_restoration": (
        "golden healing light breaking a shattered stone chain and withered curse "
        "glyph, restoration radiance"
    ),
    "mass_cure_wounds": (
        "cluster of glowing golden wound-healing sigils with multiple heart and "
        "restoration lights rising together"
    ),
    "etherealness": (
        "translucent ghostly figure fading between planes, soft blue-violet "
        "ethereal mist veil"
    ),
    "life_transference": (
        "twin figures linked by a glowing red life-thread between their hearts, "
        "shared vitality glyph"
    ),
    "scatter": (
        "circle of adventurers dispersed into separate swirling teleport vortexes, "
        "group teleportation runes"
    ),
    "gift_of_alacrity": (
        "gleaming d20 die wreathed in golden speed streaks and lightning wisps, "
        "fortune and swiftness glyph"
    ),
    "raulothims_psychic_lance": (
        "sharp violet psychic lance of shimmering mind energy thrust from a "
        "dragon-eyed silhouette, telepathic beam"
    ),
    "ethereal": (
        "translucent ghostly silhouette drifting in soft blue-violet mist, "
        "phase-shifted state"
    ),
    "restrained": (
        "bound figure wrapped in thick glossy straps and cords, restraint glyph"
    ),
    "fly_spell": (
        "pair of glowing feathered wings with upward wind swirls, flight buff glyph"
    ),
    "longstrider": (
        "large boot with trailing speed streaks and long footprints, "
        "swift-stride enchantment glyph"
    ),
    "enhance_ability": (
        "glowing animal totem silhouettes of bear, bull, cat and owl around "
        "an upward ability arrow, boon glyph"
    ),
    "goodberry": (
        "handful of plump gray-green magical berries with soft green "
        "nourishment glow"
    ),
    "thaumaturgy": (
        "small magical trick glyphs: puffed sound waves, flickering colored "
        "flame and tiny sparks from an open palm"
    ),
    "aid": (
        "radiant golden column of light over upraised shield and spear, "
        "hardened resolve glyph"
    ),
    "charm_person": (
        "soft pink heart-shaped enchantment glow drifting toward a listening "
        "silhouette, charm glyph"
    ),
    "command": (
        "authoritative outstretched hand with a bold resonating word-ring, "
        "obedience glyph"
    ),
    "dissonant_whispers": (
        "overlapping jagged whisper ribbons in discordant violet and green "
        "around a troubled mind glyph"
    ),
    "entangle": (
        "twisted thorned vines and roots bursting from the ground binding "
        "a struggling silhouette, snare glyph"
    ),
    "find_steed": (
        "summoning circle with a glowing spectral horse rising in silver "
        "mist, bonded mount glyph"
    ),
    "moonbeam": (
        "pale moonlit pillar descending through night sky onto a silver "
        "rune circle, moonlight glyph"
    ),
    "see_invisibility": (
        "wide eye revealing translucent outlined figures behind glassy "
        "spectacles, true-sight glyph"
    ),
    "shillelagh": (
        "gnarled wooden club wrapped in faint green druidic light and oak "
        "leaves, enchanted cudgel glyph"
    ),
    "speak_with_animals": (
        "open hand beside an attentive deer and owl with shared speech "
        "spark between them, beast-speech glyph"
    ),
    "thorn_whip": (
        "coiled barbed vine lashed from a druid's hand with flying green "
        "sparks, thorn lash glyph"
    ),
    "zone_of_truth": (
        "shimmering circular ward boundary with a glowing scale and open "
        "mouth glyph inside, truth zone glyph"
    ),
    "emboldening_bond": (
        "linked golden rings forming a triangle with radiant spark between them, "
        "bonded allies glyph"
    ),
}

_FIRE_SPELL_SLUGS = frozenset(
    {
        "fireball",
        "firebolt",
        "burning_hands",
        "flame_strike",
        "green_flame_blade",
        "hellish_rebuke",
        "scorching_ray",
        "wall_of_fire",
        "witch_bolt",
        "searing_smite",
    }
)


ITEM_ICON_COMPOSITION = (
    "single inventory object only, flat vector art, bold dark outline, "
    "bright saturated colors, clear recognizable silhouette, no characters, no scenery"
)

ACTION_ICON_COMPOSITION = (
    "single abstract combat maneuver symbol only, flat vector game icon, "
    "bold dark outline, bright saturated colors, no characters, no faces, "
    "no creatures, no scenery, plain background"
)

_ACTION_VISUAL_HINTS: dict[str, str] = {
    "disarming_attack": (
        "medieval sword knocked from grasp, parry and disarm symbol, "
        "crossed blade and gauntlet, weapon falling away"
    ),
    "riposte": (
        "counterattack riposte symbol, crossed rapiers with spark, "
        "defensive parry into thrust"
    ),
    "pickpocket": (
        "stealthy hand lifting coin purse, thief maneuver symbol, "
        "single gloved hand and small pouch"
    ),
    "find_familiar": (
        "arcane summoning circle with small owl or cat silhouette, "
        "wizard familiar spell symbol"
    ),
    "dismiss_familiar": (
        "arcane circle fading with small bird silhouette dissolving"
    ),
    "mage_hand_command": (
        "glowing spectral hand symbol, arcane magic hand gesture icon"
    ),
    "channel_divinity_turn_undead": (
        "holy radiant sunburst with skeletal skull warding symbol, "
        "cleric turn undead ability, divine light repelling bones"
    ),
    "interact_store": (
        "open wooden chest with downward arrow, deposit items symbol"
    ),
    "interact_loot": (
        "open treasure chest with upward arrow, take items symbol"
    ),
    "interact_take": (
        "open palm taking a small object, pick up item UI symbol, loot take"
    ),
    "interact_open": (
        "wooden door panel swinging open with curved arrow, door open UI symbol, "
        "medieval latch visible"
    ),
    "interact_close": (
        "closed wooden door with inward arrow, shut door UI symbol, iron hinges"
    ),
    "interact_lock": (
        "iron padlock on door latch, lock door UI symbol, closed shackle"
    ),
    "interact_unlock": (
        "open padlock with small key, unlock door UI symbol, raised shackle"
    ),
    "open_chest": (
        "wooden treasure chest with lid raised open, glowing contents hint, "
        "open chest UI symbol"
    ),
    "closed_chest": (
        "closed wooden treasure chest with metal bands and padlock hasp, "
        "shut chest UI symbol"
    ),
    "grapple": (
        "two hands gripping wrists, wrestling grapple symbol"
    ),
    "push": (
        "open palm shove symbol, forceful push maneuver"
    ),
    "abjure_foes": (
        "radiant holy symbol blazing outward, enemies recoiling in fear, paladin divine warding"
    ),
    "aura_of_vitality_heal": (
        "green healing pulse from a glowing aura ring, plus sign of life"
    ),
    "channel_divinity_sacred_weapon": (
        "upright sword wreathed in holy white light, paladin sacred weapon"
    ),
    "large_form": (
        "giant silhouette growing taller with upward arrows, enlarge size"
    ),
    "clouds_jaunt": (
        "swirl of white cloud mist with teleport arrow, cloud step"
    ),
    "break_free": (
        "hands tearing apart thorny vines and snapped bindings, escape restraint"
    ),
    "attack_surge": (
        "sword thrust riding a white wind swirl with speed lines, empowered strike"
    ),
    "attack_option": (
        "precise sword thrust with golden target spark, special attack technique"
    ),
    "call_lightning_bolt": (
        "lightning bolt striking down from a dark storm cloud"
    ),
    "end_turn": (
        "hourglass with circular arrow, end turn symbol"
    ),
    "craft_item": (
        "bubbling alchemy flask over a small flame with a tiny wrench, crafting symbol"
    ),
    "tireless": (
        "glowing green vigor shield over a hiker silhouette, renewed stamina"
    ),
    "extinguish_flames": (
        "hand patting out flames on a cloak with puffs of smoke, put out fire"
    ),
    "dancing_weapon_toss": (
        "sword tossed into the air spinning with magical blue glow, animated blade"
    ),
    "dancing_weapon_command": (
        "floating enchanted sword slashing on its own with blue magic trails"
    ),
    "dancing_weapon_catch": (
        "open gauntlet hand catching a glowing floating sword"
    ),
    "emboldening_bond": (
        "three linked golden rings with radiant spark between them, bonded "
        "allies blessing symbol"
    ),
    "balm_of_peace": (
        "soft golden dove silhouette over a radiating calm light halo with "
        "healing sparkles, soothing divine burst"
    ),
    "mantle_of_inspiration": (
        "glowing bardic mantle cloak unfurling with violet inspire sparkles "
        "and temporary hit-point shield glow"
    ),
    "beguiling_magic": (
        "enchanted heart pierced by a small pink arrow inside a shimmer of "
        "charm spell sparkles"
    ),
    "horizon_shift": (
        "twilight horizon line with a teleporting figure blinking along it, "
        "fading footsteps and dusk gradient"
    ),
    "ethereal_step": (
        "figure stepping sideways into a soft blue-violet mist veil, "
        "phase-door silhouette"
    ),
    "detect_portal": (
        "glowing magical portal ring revealed by a scanning arc of divination "
        "light, eye glyph"
    ),
    "planar_warrior": (
        "astral-blue force energy wreathing a warrior's weapon strike, "
        "planar distortion slash glyph"
    ),
}

_ARMOR_TORSO = (
    "front view wearable body armor torso with shoulder pauldrons, "
    "inventory icon"
)

_ARMOR_ITEM_SLUGS = frozenset({
    "chain_mail", "chain_shirt", "ring_mail", "splint", "plate", "breastplate",
    "half_plate", "scale_mail", "leather_armor", "padded", "studded_leather",
})

_ARMOR_NEGATIVE = (
    "shield, buckler, heater shield, round shield, tower shield, "
    "treasure chest, wooden chest, box, crate, container, barrel"
)

_ITEM_VISUAL_HINTS: dict[str, str] = {
    "sling": (
        "primitive leather sling in Y-shape with stone pouch and two cords, "
        "ancient ranged weapon, not a gun"
    ),
    "light_crossbow": (
        "small medieval crossbow side view, horizontal bow limbs with bowstring, "
        "short wooden stock, no scope, no rifle barrel"
    ),
    "heavy_crossbow": (
        "large medieval crossbow side view, thick bow limbs, wooden stock with "
        "windlass crank, no scope, no rifle barrel"
    ),
    "hand_crossbow": (
        "compact one-handed medieval crossbow, short horizontal bow limbs, "
        "small pistol-grip stock, no scope, no rifle barrel"
    ),
    "longbow": "tall curved wooden longbow with bowstring",
    "shortbow": "short curved wooden bow with bowstring",
    "greatclub": "large thick knobbly wooden log club, no axe blades",
    "morningstar": "spiked metal ball on short wooden handle flail mace, not an axe",
    "warhammer": "metal war hammer with long handle",
    "mace": "metal flanged mace head on handle",
    "trident": "three-pronged spear trident weapon",
    "javelin": "light throwing spear javelin",
    "spear": "wooden spear with metal tip",
    "quarterstaff": "wooden staff weapon",
    "battleaxe": "single-bladed battle axe",
    "greataxe": "large two-handed battle axe",
    "handaxe": "small one-handed axe",
    "dagger": "short dagger knife blade",
    "longsword": "straight longsword blade with crossguard",
    "shortsword": "short curved scimitar blade",
    "rapier": "thin rapier fencing sword",
    "scimitar": "curved scimitar sword",
    "warhammer": "heavy war hammer",
    "bolts": "bundle of short crossbow bolts with metal tips",
    "arrows": "quiver of arrows with fletching",
    "chain_mail": (
        f"{_ARMOR_TORSO}, chain mail hauberk with interlocking metal rings, not a shield"
    ),
    "ring_mail": (
        f"{_ARMOR_TORSO}, ring mail armor with metal rings sewn onto leather, not a shield"
    ),
    "plate": (
        f"{_ARMOR_TORSO}, full plate knight armor with metal plates on chest, not a shield"
    ),
    "splint": (
        f"{_ARMOR_TORSO}, splint armor with vertical metal strips on leather, "
        "not a treasure chest or box"
    ),
    "breastplate": f"{_ARMOR_TORSO}, metal breastplate cuirass covering chest only, not a shield",
    "half_plate": (
        f"{_ARMOR_TORSO}, half plate armor combining plate and chain mail, not a shield"
    ),
    "chain_shirt": (
        f"{_ARMOR_TORSO}, short chain mail shirt with interlocking metal rings, not a shield"
    ),
    "scale_mail": (
        f"{_ARMOR_TORSO}, scale mail armor with overlapping metal scales, not a shield"
    ),
    "leather_armor": f"{_ARMOR_TORSO}, brown leather armor vest with shoulder pads",
    "padded": f"{_ARMOR_TORSO}, quilted padded cloth gambeson armor",
    "studded_leather": (
        f"{_ARMOR_TORSO}, leather armor vest with metal studs and rivets"
    ),
    "shield": "round wooden shield",
    "holy_symbol": "gold holy symbol amulet pendant",
    "arcane_focus": "crystal orb arcane focus",
    "healing_potion": "glass potion bottle with red healing liquid",
    "thieves_tools": "set of lockpicks and small tools",
    "torch": "wooden torch with flame",
    "candle": "lit wax candle",
    "spellbook": "closed leather spellbook",
    "holy_water": "glass flask of holy water",
    "oil_flask": "clay flask of lamp oil with waxed cork stopper",
    "wooden_stake": (
        "sharpened stake carved from pale brown ash wood, pointed timber, "
        "no metal blade, vampire hunter wooden stake"
    ),
    "steel_mirror": "small polished steel hand mirror plate",
    "bullseye_lantern": "hooded brass bullseye lantern throwing a cone of light",
    "playing_cards": "deck of painted playing cards in a leather sleeve",
    "playing_card_set": "deck of painted playing cards in a leather sleeve",
    "dice_set": "handful of carved bone dice beside a small drawstring bag",
    "dragonchess_set": "three-tiered folding game board with lacquered dragon chess pieces",
    "three_dragon_ante_set": "fanned deck of dragon-themed playing cards with stacked ante tokens",
    "sprig_of_mistletoe": "sprig of green mistletoe with white berries tied with thread",
    "totem": "carved wooden druid totem hung with feathers and animal teeth",
    "wooden_staff": "plain gnarled wooden druid staff",
    "yew_wand": "slim yew wood wand with a curl of bark at the tip",
    "dancing_longsword": "magic longsword hovering upright in the air, faint glowing runes, motion swirls",
    "dancing_shortsword": "magic shortsword hovering in the air, faint glowing runes, motion swirls",
    "dancing_scimitar": "magic curved scimitar hovering in the air, faint glowing runes, motion swirls",
    "dancing_greatsword": "magic greatsword hovering upright in the air, faint glowing runes, motion swirls",
    "dancing_rapier": "magic rapier hovering in the air, faint glowing runes, motion swirls",
    "ioun_stone_of_absorption": "small pale lavender ellipsoid gemstone floating with a soft glow",
    "ioun_stone_of_agility": "small deep red sphere gemstone floating with a soft glow",
    "ioun_stone_of_awareness": "small dark blue rhomboid gemstone floating with a soft glow",
    "ioun_stone_of_fortitude": "small pink rhomboid gemstone floating with a soft glow",
    "ioun_stone_of_greater_absorption": "small marbled lavender and green ellipsoid gemstone floating with a soft glow",
    "ioun_stone_of_insight": "small incandescent blue sphere gemstone floating with a soft glow",
    "ioun_stone_of_intellect": "small marbled scarlet and blue sphere gemstone floating with a soft glow",
    "ioun_stone_of_leadership": "small marbled pink and green sphere gemstone floating with a soft glow",
    "ioun_stone_of_mastery": "small pale green prism gemstone floating with a soft glow",
    "ioun_stone_of_protection": "small dusty rose prism gemstone floating with a soft glow",
    "ioun_stone_of_regeneration": "small pearly white spindle gemstone floating with a soft glow",
    "ioun_stone_of_reserve": "small vibrant purple prism gemstone floating with a soft glow",
    "ioun_stone_of_strength": "small pale blue rhomboid gemstone floating with a soft glow",
    "ioun_stone_of_sustenance": "small clear spindle crystal floating with a soft glow",
    "tavern_skeleton_key": "worn iron master skeleton key with ornate clover bow",
    "tavern_room_key_1": "simple brass inn key with round wooden fob",
    "tavern_room_key_2": "brass inn key with square wooden fob",
    "tavern_room_key_3": "brass inn key with triangular wooden fob",
    "tavern_room_key_4": "brass inn key with oval wooden fob",
    "tavern_suite_key": "heavy ornate iron inn suite key with gold inlay",
    "tavern_safe_key": "heavy iron strongbox key",
    "amulet": "gold amulet pendant on a chain with a small engraved holy symbol",
    "wand_of_web": (
        "ornate wand tipped with a sticky spider web of silk threads, "
        "web spell motif"
    ),
    "sovereign_glue": (
        "open ceramic jar of thick golden adhesive with a dripping wooden "
        "dipper, strong glue"
    ),
}


def _weapon_visual_hint(label: str, name: str, item_type: str) -> str:
    text = f"{label} {name}".lower().replace("_", " ")
    if "crossbow" in text:
        if "hand" in text:
            return _ITEM_VISUAL_HINTS["hand_crossbow"]
        if "heavy" in text:
            return _ITEM_VISUAL_HINTS["heavy_crossbow"]
        if "light" in text:
            return _ITEM_VISUAL_HINTS["light_crossbow"]
        return "wooden crossbow weapon"
    if "longbow" in text:
        return _ITEM_VISUAL_HINTS["longbow"]
    if "shortbow" in text or text.endswith(" bow"):
        return _ITEM_VISUAL_HINTS["shortbow"]
    if "sword" in text or "rapier" in text or "scimitar" in text:
        return f"fantasy {text.strip()} blade with hilt"
    if "axe" in text:
        return f"fantasy {text.strip()} weapon"
    if item_type in {"ranged_attack", "ranged"}:
        return f"fantasy ranged weapon {text.strip()}"
    if item_type in {"melee_attack", "melee"}:
        return f"fantasy melee weapon {text.strip()}"
    return ""


def item_visual_hint(
    *,
    name: str,
    label: str,
    item_type: str = "",
    subtype: str = "",
) -> str:
    slug = (name or "").lower().replace(" ", "_")
    if slug in _ITEM_VISUAL_HINTS:
        return _ITEM_VISUAL_HINTS[slug]

    item_type_l = item_type.replace("_", " ").lower()
    subtype_l = subtype.replace("_", " ").lower()
    label_l = (label or name).strip()

    if slug.startswith("dragon_scale_mail_"):
        color = slug[len("dragon_scale_mail_"):].replace("_", " ")
        return (
            f"{_ARMOR_TORSO}, armor made of overlapping glossy {color} dragon scales, "
            f"{color} colored, not a shield or chest"
        )
    if item_type_l == "armor":
        if slug in _ITEM_VISUAL_HINTS:
            return _ITEM_VISUAL_HINTS[slug]
        armor_kind = subtype_l or "armor"
        return (
            f"{_ARMOR_TORSO}, fantasy {armor_kind} {label_l}, not a shield or chest"
        )
    if item_type_l == "potion":
        return f"glass potion bottle, {label_l}"
    if item_type_l == "ammunition":
        if "bolt" in slug or "bolt" in label_l.lower():
            return _ITEM_VISUAL_HINTS["bolts"]
        if "arrow" in slug or "arrow" in label_l.lower():
            return _ITEM_VISUAL_HINTS["arrows"]
        return f"bundle of {label_l}"
    if item_type_l in {"holy symbol", "holy_symbol"}:
        return _ITEM_VISUAL_HINTS["holy_symbol"]
    if item_type_l in {"arcane focus", "arcane_focus"}:
        return _ITEM_VISUAL_HINTS["arcane_focus"]
    if item_type_l == "tool":
        return f"fantasy adventuring tool kit, {label_l}"
    if item_type_l in {"scroll", "spell_scroll"}:
        return "rolled parchment spell scroll"

    weapon_hint = _weapon_visual_hint(label_l, name, item_type_l)
    if weapon_hint:
        return weapon_hint

    if item_type_l and item_type_l not in label_l.lower():
        return f"{label_l}, {item_type_l}"
    return label_l


_ITEM_NEGATIVE_HINTS: dict[str, str] = {
    "sling": "rifle, gun, pistol, firearm, barrel, scope, stock",
    "light_crossbow": "rifle, sniper, scope, long barrel, firearm, pistol",
    "heavy_crossbow": "rifle, sniper, scope, long barrel, firearm, pistol",
    "hand_crossbow": "rifle, sniper, scope, long barrel, firearm, pistol",
    "morningstar": "axe, double axe, battleaxe, scepter, polearm",
    "greatclub": "axe, battleaxe, blade, sword",
    "plate": _ARMOR_NEGATIVE,
    "splint": _ARMOR_NEGATIVE,
    "ring_mail": _ARMOR_NEGATIVE,
    "chain_mail": _ARMOR_NEGATIVE,
    "chain_shirt": _ARMOR_NEGATIVE,
    "breastplate": _ARMOR_NEGATIVE,
    "half_plate": _ARMOR_NEGATIVE,
    "scale_mail": _ARMOR_NEGATIVE,
    "leather_armor": _ARMOR_NEGATIVE,
    "padded": _ARMOR_NEGATIVE,
    "studded_leather": _ARMOR_NEGATIVE,
}


def item_icon_negative(*, name: str, label: str = "", item_type: str = "") -> str:
    slug = (name or "").lower().replace(" ", "_")
    extra = _ITEM_NEGATIVE_HINTS.get(slug, "")
    text = f"{label} {name}".lower().replace("_", " ")
    item_type_l = item_type.replace("_", " ").lower()
    if not extra and "crossbow" in text:
        extra = "rifle, sniper, scope, long barrel, firearm, pistol"
    if not extra and slug == "sling":
        extra = "rifle, gun, pistol, firearm, barrel"
    if not extra and (item_type_l == "armor" or slug in _ARMOR_ITEM_SLUGS):
        extra = _ARMOR_NEGATIVE
    if not extra:
        return ""
    return f"{ICON_NEGATIVE}, {extra}"


def item_icon_prompt(
    *,
    name: str,
    label: str,
    item_type: str = "",
    subtype: str = "",
    description: str = "",
    icon_style: str = DEFAULT_ICON_STYLE,
    theme: str = "",
) -> str:
    del description, theme
    visual = item_visual_hint(name=name, label=label, item_type=item_type, subtype=subtype)
    subject = f"Inventory icon of {visual}"
    style = clip_word_limit(icon_style or DEFAULT_ICON_STYLE, 20)
    return fit_clip_prompt(
        subject,
        style,
        ITEM_ICON_COMPOSITION,
        "square composition, no text, no border frame",
        max_words=CLIP_MAX_WORDS,
    )


def spell_visual_hint(slug: str, label: str = "") -> str:
    key = (slug or "").strip().lower()
    if key in _SPELL_VISUAL_HINTS:
        return _SPELL_VISUAL_HINTS[key]
    return clip_word_limit(
        f"abstract magical symbol for {label or key.replace('_', ' ')}",
        18,
    )


_STORM_SPELL_SLUGS = frozenset(
    {
        "wrath_of_the_storm",
        "call_lightning",
        "lightning_bolt",
        "chain_lightning",
        "thunderwave",
        "shocking_grasp",
        "lightning_lure",
    }
)


def spell_icon_negative(*, slug: str = "", spell_meta: dict | None = None) -> str:
    meta = spell_meta or {}
    damage = str(meta.get("damage_type") or "").lower()
    key = (slug or "").strip().lower()
    if damage == "fire" or key in _FIRE_SPELL_SLUGS:
        return ICON_NEGATIVE
    if damage in {"lightning", "thunder"} or key in _STORM_SPELL_SLUGS:
        return (
            f"{ICON_NEGATIVE}, flame, fire, torch, candle, brazier, lantern, "
            "bonfire, campfire"
        )
    return (
        f"{ICON_NEGATIVE}, flame, fire, torch, candle, brazier, lantern, "
        "bonfire, campfire, lightning bolt, storm cloud"
    )


def spell_icon_prompt(
    *,
    name: str,
    label: str,
    school: str = "",
    description: str = "",
    icon_style: str = DEFAULT_ICON_STYLE,
    theme: str = "",
) -> str:
    del description, theme  # bundled spell icons use label/school only
    visual = spell_visual_hint(name, label)
    school_bit = school.replace("_", " ").strip()
    subject = f"RPG spell icon: {visual}"
    if school_bit:
        subject = f"{subject}, {school_bit} school magic"
    style = clip_word_limit(icon_style or DEFAULT_ICON_STYLE, 20)
    return fit_clip_prompt(
        subject,
        style,
        SPELL_ICON_COMPOSITION,
        "square composition, no text, no border frame",
        max_words=CLIP_MAX_WORDS,
    )


def effect_icon_prompt(
    *,
    name: str,
    label: str,
    school: str = "",
    description: str = "",
    icon_style: str = DEFAULT_ICON_STYLE,
    theme: str = "",
) -> str:
    del description, theme
    visual = spell_visual_hint(name, label)
    school_bit = school.replace("_", " ").strip()
    subject = f"Status effect buff icon: {visual}"
    if school_bit:
        subject = f"{subject}, {school_bit} school"
    style = clip_word_limit(icon_style or DEFAULT_ICON_STYLE, 20)
    return fit_clip_prompt(
        subject,
        style,
        SPELL_ICON_COMPOSITION,
        "square composition, no text, no border frame",
        max_words=CLIP_MAX_WORDS,
    )


def action_visual_hint(slug: str, label: str = "") -> str:
    key = (slug or "").strip().lower()
    if key in _ACTION_VISUAL_HINTS:
        return _ACTION_VISUAL_HINTS[key]
    return clip_word_limit(
        f"abstract RPG ability symbol for {label or key.replace('_', ' ')}",
        18,
    )


def action_icon_negative(*, slug: str = "") -> str:
    del slug
    return (
        f"{ICON_NEGATIVE}, goblin, orc, elf, dwarf, humanoid, monster, "
        "full body, cape, armor suit, musketeer, blunderbuss, rifle, pistol"
    )


def action_icon_prompt(
    *,
    slug: str,
    label: str,
    description: str = "",
    icon_style: str = DEFAULT_ICON_STYLE,
    theme: str = "",
) -> str:
    del description, theme  # bundled action icons are global UI assets
    visual = action_visual_hint(slug, label)
    subject = f"Combat action icon: {visual}"
    style = clip_word_limit(icon_style or DEFAULT_ICON_STYLE, 14)
    return fit_clip_prompt(
        subject,
        style,
        ACTION_ICON_COMPOSITION,
        "ability button icon, square composition, no text",
        max_words=CLIP_MAX_WORDS,
    )


# ---------------------------------------------------------------------------
# Character class / race background prompts
# ---------------------------------------------------------------------------

CLASS_RACE_BACKGROUND_NEGATIVE = (
    "text, title text, watermark, logo, UI overlay, readable text, "
    "character portrait, face, person, humanoid, creature, monster, "
    "full body, multiple characters, busy action scene, combat, "
    "bright cheerful daylight, cartoon sticker sheet, speech bubble"
)


def class_background_prompt(
    *,
    character_class: str,
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    """Generate a background prompt for a character class selection.

    Produces a moody, atmospheric backdrop suitable for the character builder
    class selection panel and character sheet.
    """
    resolved = _resolve_profile(profile)
    class_bit = character_class.replace("_", " ")
    # Use scene_backdrop for the class visual hint
    hint = _CLASS_BACKGROUND_HINTS.get(character_class, "")
    scene_desc = resolved.scene_backdrop("laboratory") if hint else resolved.scene_backdrop("dungeon")
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    return fit_clip_prompt(
        f"Epic fantasy background for D&D {class_bit}",
        hint or f"Themed atmosphere for {class_bit} class",
        scene_desc,
        f"Mood: {mood_bit}" if mood_bit else "",
        "No readable text, no characters, no UI, painterly 16:9, cinematic lighting",
        max_words=70,
    )


def race_background_prompt(
    *,
    race: str,
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    """Generate a background prompt for a character race selection.

    Produces a moody, atmospheric backdrop suitable for the character builder
    race selection panel.
    """
    resolved = _resolve_profile(profile)
    race_bit = race.replace("_", " ")
    hint = _RACE_BACKGROUND_HINTS.get(race, "")
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    parts = [
        f"Epic fantasy background for D&D {race_bit} race",
        hint or f"Themed atmosphere representing {race_bit} heritage",
    ]
    if not hint:
        parts.append(resolved.scene_backdrop("dungeon"))
    if mood_bit:
        parts.append(f"Mood: {mood_bit}")
    return fit_clip_prompt(
        *parts,
        "No readable text, no characters, no UI, painterly 16:9, cinematic lighting",
        max_words=70,
    )


def class_race_background_prompt(
    *,
    character_class: str,
    race: str,
    theme: str = "",
    profile: CampaignPromptProfile | None = None,
) -> str:
    """Generate a background prompt for a specific class + race combination.

    Produces a moody, atmospheric backdrop that blends both the class and race
    themes.  Used for the character sheet overlay when both are selected.
    """
    resolved = _resolve_profile(profile)
    class_bit = character_class.replace("_", " ")
    race_bit = race.replace("_", " ")
    hint = _CLASS_BACKGROUND_HINTS.get(character_class, "")
    scene_desc = resolved.scene_backdrop("laboratory") if hint else resolved.scene_backdrop("dungeon")
    mood_bit = clip_word_limit(theme, 10) if theme else ""
    return fit_clip_prompt(
        f"Epic fantasy background combining {race_bit} and {class_bit}",
        f"Atmospheric backdrop for a {race_bit} {class_bit}" + (f" — {hint}" if hint else ""),
        scene_desc,
        f"Mood: {mood_bit}" if mood_bit else "",
        "No readable text, no characters, no UI, painterly 16:9, cinematic lighting",
        max_words=70,
    )


# Visual hints for specific classes (used in action icons, not backgrounds)
_CLASS_BACKGROUND_HINTS: dict[str, str] = {
    "fighter": "battle-worn armor stands, sword embedded in stone, war tent with tactical maps",
    "barbarian": "rugged wilderness campfire, fur banners, tribal totem poles at dusk",
    "bard": "ornate lute resting on velvet, moonlit balcony, enchanted theater stage",
    "cleric": "sunlit cathedral interior, golden holy symbol, stained glass light rays",
    "druid": "ancient grove with glowing mushrooms, druidic stone circle, misty forest",
    "monk": "serene mountain temple, meditation platform, flowing water courtyard",
    "paladin": "shining knight in radiant armor, holy sword glowing, fortress gate at dawn",
    "ranger": "woodland archer's blind, bow leaning against mossy oak, forest trail at dawn",
    "rogue": "shadowy alley with moonlight, lockpicks on velvet, rooftop cityscape at night",
    "sorcerer": "crackling arcane energy, storm clouds swirling, wizard's crystal orb",
    "warlock": "eldritch portal opening in darkness, pact sigil glowing, starry void",
    "wizard": "ancient library with floating tomes, arcane circle on stone floor, crystal staff",
}


def class_background_visual_hint(character_class: str) -> str:
    """Return a short visual hint for a specific class background."""
    return _CLASS_BACKGROUND_HINTS.get(character_class, "")


# Visual hints for race backdrops (character builder + sheet headers).
_RACE_BACKGROUND_HINTS: dict[str, str] = {
    "human": "well-worn crossroads waystone under a wide open sky, bannered hilltop village beyond",
    "elf": "moonlit ancient forest with silver-barked trees and delicate tree-top walkways",
    "dwarf": "torch-lit mountain hall with carved stone pillars and glowing forge forges",
    "halfling": "cozy round-doored hobbit-style burrow gardens with rolling green hills",
    "dragonborn": "great hall with draconic carved pillars and a distant smoking volcanic peak",
    "gnome": "whimsical tiny workshop nestled among oversized mushrooms and clockwork trinkets",
    "half_orc": "rough-hewn war camp banners against stark grey mountains at dusk",
    "tiefling": "crimson-lit cavern city with basalt arches and curling infernal sigils",
    "goliath": "wind-scoured high mountain plateau with stone shrine circles above the clouds",
    "tabaxi": "moonlit jungle rooftops and climbing ropes strung between ancient temple spires",
    "kender": "quirky wanderer's camp full of curious collected trinkets under friendly stars",
    "air_genasi": "swirling cloud vortices and dancing wind spirits above windswept highland peaks, floating motes and pale lightning",
    "earth_genasi": "living stone and crystal veins forming a looming earthen figure amid canyon mesas",
    "fire_genasi": "flame-haired silhouette of ember and magma glowing against an obsidian volcanic field",
    "custom_lineage": "artificer's creation chamber, glowing runic sigils etched into brass and stone around a crafted humanoid figure of clay and metal",
    "genasi": "elemental convergence circle where wind, ember, stone and wave spirits swirl together",
}
