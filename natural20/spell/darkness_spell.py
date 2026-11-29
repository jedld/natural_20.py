"""Darkness — 2nd-level evocation (SRD), concentration, 10 minutes.

A sphere of magical darkness (a fixed 15-foot radius in every 5e edition —
no "At Higher Levels" clause) spreads from a chosen point within 60 feet,
around corners. Darkvision cannot see through it and nonmagical light
cannot illuminate it. If the point is on an object the caster holds (or an
object that is not being worn or carried), the darkness emanates from the
object and moves with it — modelled here as a ``dark_override`` effect on
the caster so the sphere travels with them. Any area of light created by a
spell of 2nd level or lower that overlaps the sphere is dispelled.

Two casting modes (``select_choice`` first, mirroring Daylight):

* ``point`` — places a ``Darkness`` map object at the chosen square
  (read by the static light builder like any area source). The point may
  be an empty square OR a square holding an object/creature.
* ``held`` — the caster carries the darkness: a ``dark_override`` effect
  on the caster (see ``Entity.dark_properties``). Under the 2024 ruleset
  the second choice is instead ``object`` (RAW: an object that *isn't*
  being worn or carried); since an unattended object does not move, it
  resolves like ``point`` (the darkness stays at the object's square).
  The 2024 "15-foot emanation from the object" is approximated by the
  same-radius sphere pinned to that square.

The SRD's "completely covering the source with an opaque object blocks
the darkness" clause is not modelled yet (the engine has no generic
"source covered" state; the Light cantrip's identical clause is also
unmodelled).
"""
from natural20.spell.spell import Spell
from natural20.spell.objects.darkness import Darkness
from natural20.map import Map


def light_areas_dispelled_by(battle_map, center, radius_feet, max_level=2):
    """Spell-light sources on ``battle_map`` whose area overlaps the
    darkness sphere and that came from a spell of ``max_level`` or lower.

    Returns a list of ``(carrier, light_effect)`` pairs for ``light_override``
    effects on entities (Light cantrip, held Daylight) and bare
    ``DaylightSource``-style map objects. Each entry carries enough state
    for ``dispel_light_source`` to end the cast.
    """
    if battle_map is None or center is None:
        return []
    feet = battle_map.feet_per_grid or 5
    found = []
    try:
        from natural20.spell.objects.daylight import DaylightSource
    except Exception:
        DaylightSource = None
    for entity in list(battle_map.entities.keys()):
        pos = battle_map.entity_or_object_pos(entity)
        if pos is None:
            continue
        # Circle/circle overlap: straight-line center distance <= radius sum
        # (matches the spherical darkness footprint, not a square one).
        overlap_ft = ((pos[0] - center[0]) ** 2 + (pos[1] - center[1]) ** 2) ** 0.5 * feet
        # Daylight-style map objects (point-mode spell light).
        if DaylightSource is not None and isinstance(entity, DaylightSource):
            level = entity.spell_level if entity.spell_level is not None else 3
            if level > max_level:
                continue
            light_ft = int(entity.radius_feet) + int(getattr(entity, 'DIM_FEET', 0) or 0)
            if overlap_ft <= radius_feet + light_ft:
                found.append((None, entity))
            continue
        # light_override effects on creatures/objects (held Light cantrip,
        # held Daylight, Guiding Bolt marks...). Only effects that record a
        # spell level participate; Darkness dispels level 2 and lower.
        overrides = list((getattr(entity, 'effects', None) or {}).get('light_override', []))
        participating = [d for d in overrides
                         if getattr(d.get('effect'), 'spell_level', None) is not None
                         and getattr(d.get('effect'), 'spell_level') <= max_level]
        if not participating:
            continue
        light = entity.light_properties() or {}
        light_ft = float(light.get('bright', 0) or 0) + float(light.get('dim', 0) or 0)
        if overlap_ft <= radius_feet + light_ft:
            for descriptor in participating:
                found.append((entity, descriptor.get('effect')))
    return found


def dispel_light_source(battle_map, carrier, light_effect):
    """End one dispelled light cast (map object or ``light_override`` effect)."""
    if carrier is None:
        # DaylightSource-style map object: dismiss through its caster so the
        # bookkeeping (casted_effects entry) goes away with it.
        owner = getattr(light_effect, 'owner', None)
        for entry in list(getattr(owner, 'casted_effects', None) or []):
            if getattr(entry.get('effect'), 'light_object', None) is light_effect:
                owner.dismiss_effect(entry.get('effect'))
                break
        if light_effect in battle_map.entities:
            battle_map.remove(light_effect)
    else:
        # Strip the light_override registration from the carrier without
        # recursively dismissing unrelated effects (LightEffect.dismiss style).
        carrier.effects = {
            key: [f for f in value if f.get('effect') is not light_effect]
            for key, value in (getattr(carrier, 'effects', None) or {}).items()
        }
        caster = getattr(light_effect, 'source', None)
        if caster is not None:
            caster.casted_effects = [
                entry for entry in (getattr(caster, 'casted_effects', None) or [])
                if entry.get('effect') is not light_effect
            ]
    battle_map.invalidate_dynamic_lights()


class DarknessEffect:
    """Concentration effect: removes the placed Darkness object (point mode)
    or strips the caster's dark_override registration (held mode) on
    dismiss."""

    def __init__(self, source, darkness=None, battle_map=None,
                 carrier=None, radius_feet=15, spell_level=2):
        self.source = source
        self.darkness = darkness
        self.battle_map = battle_map
        self.carrier = carrier
        self.radius_feet = radius_feet
        # Slot level of the cast: Daylight dispels darkness of level 3 or lower.
        self.spell_level = spell_level

    @property
    def id(self):
        return 'darkness'

    def __str__(self):
        return 'darkness'

    def relink_maps(self, maps):
        """Save/load hook: restore the map handle dropped by serialization."""
        if self.darkness is None:
            return
        for battle_map in maps:
            if self.darkness in getattr(battle_map, 'entities', {}):
                self.battle_map = battle_map
                return

    def _invalidate(self, target=None):
        battle_map = None
        session = getattr(self.source, 'session', None)
        subject = target if target is not None else (self.darkness or self.carrier)
        if session is not None and subject is not None:
            try:
                battle_map = session.map_for(subject)
            except Exception:
                battle_map = None
        battle_map = battle_map or getattr(self, 'battle_map', None)
        if battle_map is not None:
            try:
                battle_map.invalidate_dynamic_lights()
            except Exception:
                pass

    def dismiss(self, entity, effect, opts=None):
        if self.darkness is not None:
            battle_map = getattr(self, 'battle_map', None)
            if battle_map is None:
                session = getattr(self.source, 'session', None)
                battle_map = session.map_for(self.darkness) if session is not None else None
            if battle_map is not None and self.darkness in battle_map.entities:
                battle_map.remove(self.darkness)
            self._invalidate()
        elif self.carrier is not None:
            carrier = self.carrier
            carrier.effects = {
                key: [f for f in value if f.get('effect') is not self]
                for key, value in (getattr(carrier, 'effects', None) or {}).items()
            }
            self._invalidate(carrier)


class DarknessSpell(Spell):
    """Fixed 15-foot radius: neither the SRD 5.1 (2014) text nor the 2024
    PHB text has an "At Higher Levels" clause for Darkness, so the sphere
    never scales with the slot used."""

    def _base_radius(self):
        return int(self.properties.get('radius', 15))

    def _radius_at(self, level=None):
        # Kept for call-site compatibility; Darkness has no upcast scaling.
        return self._base_radius()

    def _edition_is_2024(self):
        ruleset = getattr(self.session, 'ruleset', None)
        try:
            return str(getattr(ruleset, 'name', '')) == '5e-2024'
        except Exception:
            return False

    # ---- targeting -----------------------------------------------------
    def build_map(self, orig_action):
        def choose_mode(choice):
            if str(choice) == 'held':
                # 2014: cast on a held object; the darkness emanates from
                # the object and moves with the caster (modelled as a
                # dark_override effect on them).
                action = orig_action.clone()
                action.target = orig_action.source
                return action

            def set_point(target):
                action = orig_action.clone()
                action.target = target
                return action

            # 'point' (2014 and 2024) and 'object' (2024: an object that
            # isn't being worn or carried, so the emanation sits at the
            # object's square and stays put) both place a Darkness object.

            return {
                'param': [{
                    # RAW: "a point you choose within range" — the point may
                    # sit on an object or creature's square, so this is not
                    # restricted to empty space.
                    'type': 'select_square',
                    'num': 1,
                    'range': self.properties.get('range', 60),
                    # Preview the sphere's own footprint while targeting the
                    # point (round disc, matching
                    # StaticLightBuilder.magical_darkness_at) instead of the
                    # default 1x1 point cursor. Fixed 15 ft: no upcast.
                    'preview_radius': self._base_radius(),
                }],
                'next': set_point,
            }

        if self._edition_is_2024():
            object_choice = ["An object that isn't being worn or carried "
                             "(darkness radiates from it)", 'object']
        else:
            object_choice = ['An object you hold (darkness moves with you)',
                             'held']

        return {
            'param': [{
                'type': 'select_choice',
                'choices': [['A point within range', 'point'],
                            object_choice],
                'num': 1,
            }],
            'next': choose_mode,
        }

    def validate(self, battle_map: Map, target=None):
        super().validate(target)
        if target is None:
            target = self.target

        self.errors = []
        if target is None:
            self.errors.append("Invalid target")
            return False

        if isinstance(target, (list, tuple)) and len(target) == 2:
            # A point in the area — objects and creatures allowed
            # ("If the point you choose is on an object...").
            if battle_map and battle_map.distance_to_square(self.source, *target) \
                    * (battle_map.feet_per_grid or 5) > self.properties.get('range', 60):
                self.errors.append("Target is out of range")
        elif target is not self.source:
            self.errors.append("Darkness can only be carried by the caster")

        return len(self.errors) == 0

    # ---- resolution ----------------------------------------------------
    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if isinstance(target, (list, tuple)):
            center = [int(target[0]), int(target[1])]
            carrier = None
        else:
            carrier = target or entity
            center = battle_map.entity_or_object_pos(carrier) if battle_map is not None else None
        level = getattr(spell_action, 'at_level', None) or self.properties.get('level', 2)
        dispelled = light_areas_dispelled_by(battle_map, center, self._radius_at(level))
        return [{
            'type': 'darkness',
            'map': battle_map,
            'level': level,
            'target': carrier if carrier is not None else center,
            'position': center,
            'carrier': carrier,
            'source': spell_action.source,
            'effect': self,
            'spell': self.properties,
            'dispelled': dispelled,
        }]

    # ---- held-mode handler: Entity.eval_effect('dark_override') --------
    @staticmethod
    def dark_override(entity, opt=None):
        opt = opt or {}
        effect = opt.get('effect')
        radius = getattr(effect, 'radius_feet', None) or 15
        cur = opt.get('value') or {}
        try:
            cur_radius = float(cur.get('radius', 0) or 0)
        except (TypeError, ValueError):
            cur_radius = 0.0
        return {'radius': max(cur_radius, float(radius))}

    # ---- apply ----------------------------------------------------------
    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'darkness':
            return

        if battle and session is None:
            session = battle.session

        source = item['source']
        battle_map = item['map']
        base_radius = int(item['spell'].get('radius', 15))
        try:
            spell_level = int(item['spell'].get('level', 2))
        except (TypeError, ValueError):
            spell_level = 2
        # Darkness has no higher-level version in any 5e edition: the radius
        # is a fixed 15 ft, and the light/dark dispel interactions key off
        # the spell's own level (2) — never the slot it was cast with.
        radius_feet = base_radius
        duration = 10 * 60  # concentration, 10 minutes

        # End any previous Darkness this caster is concentrating on so the
        # caster can never have two concurrent magical darkness instances.
        source.remove_effect('darkness')

        carrier = item.get('carrier')
        if carrier is not None:
            # Held mode: the darkness emanates from the caster's object and
            # moves with them (dark_override -> Entity.dark_properties).
            effect = DarknessEffect(source, darkness=None, battle_map=battle_map,
                                    carrier=carrier, radius_feet=radius_feet,
                                    spell_level=spell_level)
            carrier.register_effect(
                'dark_override', DarknessSpell, effect=effect, source=source,
                duration=duration,
            )
            position = battle_map.entity_or_object_pos(carrier) if battle_map else None
        else:
            position = item['target']
            darkness = Darkness(session, source, radius_feet=radius_feet,
                                spell_level=spell_level)
            battle_map.place(position, darkness)
            effect = DarknessEffect(source, darkness=darkness, battle_map=battle_map,
                                    radius_feet=radius_feet, spell_level=spell_level)

        # Overlapping spell light of 2nd level or lower is dispelled.
        dispelled = 0
        for light_carrier, light_effect in (item.get('dispelled') or []):
            try:
                dispel_light_source(battle_map, light_carrier, light_effect)
                dispelled += 1
            except Exception:
                pass

        # Concentration tracking + dismissal hook on the caster.
        source.add_casted_effect({
            'target': position,
            'effect': effect,
            'expiration': session.game_time + duration,
        })
        source.register_effect(
            'darkness', DarknessSpell, effect=effect, source=source,
            duration=duration,
        )
        source.concentration_on(effect)

        if battle_map is not None:
            battle_map.invalidate_dynamic_lights()

        session.event_manager.received_event({
            'event': 'darkness',
            'spell': effect,
            'source': source,
            'target': position,
            'radius_ft': radius_feet,
            'dispelled': dispelled,
        })
