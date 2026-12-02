"""Find Steed — 2nd-level conjuration (SRD 5.1 / SRD 5.2.1).

You summon an otherworldly being that appears as a loyal steed in an
unoccupied space within 30 feet (instantaneous, no concentration). It uses
the **Otherworldly Steed** stat block (``templates/npcs/otherworldly_steed.yml``):

* Large celestial / fey / fiend (choice), Neutral, mountable
* AC 10 + spell level; HP 5 + 10 per spell level
* Speed 60 ft (Fly 60 ft at a level 4+ slot)
* Otherworldly Slam: attack = your spell attack bonus, 1d8 + spell level
  of radiant (celestial) / psychic (fey) / necrotic (fiend)
* PB equals your proficiency bonus; it shares your initiative when the
  battle starts (joins like a familiar, same group, your controller)

Casting again replaces the previous steed (SRD "the steed is replaced by
the new one"); the steed disappears at 0 HP or when you die. The SRD's
one-per-long-rest steed bonus actions (Fell Glare / Fey Step / Healing
Touch) are not yet automated (documented simplification), and the Life
Bond (shared spell healing within 5 ft) is roleplayed rather than tracked.

Oath features that ride on this spell: the SRD 5.2.1 paladin **Faithful
Steed** level-5 feature grants it always-prepared plus one free cast per
long rest (class YAML ``free_casts`` / ``resource_pools``).
"""
from __future__ import annotations

from natural20.spell.find_familiar_spell import join_familiar_battle
from natural20.spell.spell import Spell

CREATURE_TYPES = ('celestial', 'fey', 'fiend')
TYPE_DAMAGE = {'celestial': 'radiant', 'fey': 'psychic', 'fiend': 'necrotic'}


class FindSteedEffect:
    """Tracks the caster's current steed; casting again replaces it."""

    def __init__(self, source, steed, battle_map):
        self.source = source
        self.steed = steed
        self.battle_map = battle_map
        self.action = None

    @property
    def id(self):
        return 'find_steed'

    def __str__(self):
        return 'find_steed'

    def dismiss(self, entity, effect, opts=None):
        # SRD: the steed disappears when the caster dies (or on re-cast,
        # handled by the replacement path in apply).
        self._remove()

    def _remove(self):
        steed = self.steed
        if steed is None:
            return
        try:
            battle = getattr(self.source.session, 'current_battle', None)
            if battle is not None and steed in battle.entities:
                battle.remove(steed)
        except Exception:
            pass
        try:
            if self.battle_map is not None and steed in self.battle_map.entities:
                self.battle_map.remove(steed)
        except Exception:
            pass
        self.steed = None


class FindSteedSpell(Spell):
    def __init__(self, session, source, spell_name, details):
        super().__init__(session, source, spell_name, details)
        self.steed_type = 'celestial'

    def clone(self):
        spell = super().clone()
        spell.steed_type = self.steed_type
        return spell

    def build_map(self, orig_action):
        def set_type(choice):
            action = orig_action.clone()
            if isinstance(choice, list):
                choice = choice[1] if len(choice) > 1 else choice[0]
            chosen = str(choice).lower()
            if chosen not in CREATURE_TYPES:
                chosen = 'celestial'
            action.spell_action.steed_type = chosen

            def set_target(target):
                action2 = action.clone()
                action2.target = target
                return action2

            return {
                'param': [{
                    'type': 'select_empty_space',
                    'num': 1,
                    'range': int(self.properties.get('range', 30) or 30),
                }],
                'next': set_target,
            }

        return {
            'param': [{
                'type': 'select_choice',
                'choices': [[t.title(), t] for t in CREATURE_TYPES],
                'num': 1,
            }],
            'next': set_type,
        }

    def validate(self, battle_map, target=None):
        super().validate(target)
        if target is None:
            target = self.target
        self.errors = []
        if not target or not isinstance(target, (list, tuple)) or len(target) != 2:
            self.errors.append('Invalid target type, should be a position')
            return False
        steed_npc = self.session.npc('otherworldly_steed')
        if steed_npc is None:
            self.errors.append('No otherworldly steed stat block')
            return False
        if not battle_map.placeable(steed_npc, *target):
            self.errors.append('Target must be an empty space')
        if battle_map.distance_to_square(self.source, *target) > int(self.properties.get('range', 30) or 30):
            self.errors.append('Target is out of range')
        if not battle_map.can_see_square(self.source, target):
            self.errors.append('Target is not visible')
        return len(self.errors) == 0

    def resolve(self, entity, battle, spell_action, battle_map):
        at_level = int(getattr(spell_action, 'at_level', None) or self.properties.get('level', 2) or 2)
        return [{
            'type': 'find_steed',
            'source': entity,
            'target': spell_action.target,
            'map': battle_map,
            'level': at_level,
            'steed_type': getattr(spell_action, 'steed_type', None) or 'celestial',
            'effect': self,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'find_steed':
            return
        if battle and session is None:
            session = battle.session
        source = item['source']
        battle_map = item.get('map')

        # SRD: an existing steed from this spell is replaced by the new one.
        for entry in list(source.casted_effects):
            if isinstance(entry.get('effect'), FindSteedEffect):
                entry.get('effect')._remove()
                source.casted_effects.remove(entry)
        source.remove_effect('find_steed')

        steed = session.npc('otherworldly_steed')
        if steed is None or battle_map is None or item.get('target') is None:
            return

        level = max(2, int(item.get('level', 2) or 2))
        steed_type = item.get('steed_type') or 'celestial'

        # Stat block scaling (Otherworldly Steed).
        steed.properties['default_ac'] = 10 + level
        steed._max_hp = 5 + 10 * level
        steed.set_hp(steed._max_hp, override_max=True)
        steed.properties['proficiency_bonus'] = source.proficiency_bonus()
        steed.properties['race'] = [steed_type]
        steed.properties['steed'] = True
        steed.properties['spell_level'] = level
        damage_type = TYPE_DAMAGE.get(steed_type, 'radiant')
        try:
            attack_bonus = source.spell_attack_modifier(getattr(source, 'primary_class', lambda: 'paladin')())
        except Exception:
            attack_bonus = None
        if attack_bonus is None:
            attack_bonus = source.proficiency_bonus() + (source.cha_mod() if hasattr(source, 'cha_mod') else 0)
        for action in (steed.npc_actions or []):
            action['attack'] = attack_bonus
            action['damage'] = 8 + level
            action['damage_die'] = f'1d8+{level}'
            action['damage_type'] = damage_type
        if level >= 4:
            steed.properties['speed_fly'] = 60

        steed.owner = source
        steed.group = source.group

        if not battle_map.placeable(steed, *item['target']):
            return
        battle_map.place(item['target'], steed)
        join_familiar_battle(battle, source, steed)

        source.add_casted_effect({
            'target': steed,
            'effect': FindSteedEffect(source, steed, battle_map),
        })

        session.event_manager.received_event({
            'event': 'find_steed',
            'source': source,
            'target': steed,
            'steed_type': steed_type,
            'spell': item.get('effect'),
        })
        return steed
