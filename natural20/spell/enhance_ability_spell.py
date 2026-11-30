"""Enhance Ability — 2nd-level transmutation (SRD), concentration up to 1 hour.

Touch a willing creature and choose an animal aspect:

- **Bear's Endurance** — advantage on Constitution *saving throws*.
- **Bull's Strength** — advantage on Strength *ability checks*, and the
  creature can carry/push with a Strength score two steps higher (not
  modelled; check advantage only).
- **Cat's Grace** — advantage on Dexterity *saving throws*.
- **Fox's Cunning** — advantage on Intelligence *ability checks*.
- **Owl's Wisdom** — advantage on Wisdom *ability checks*.
- **Spider's Climb** — a climbing speed equal to the walking speed and no
  opportunity attacks while climbing (modelled as the climb speed only).

Engine model: one stacked ``save_advantage_modifier`` handler (for
Bear/Cat) or ``ability_check_advantage_modifier`` handler (for Bull/Fox/Owl)
per cast — the same hooks Silvery Barbs and Hex use. Spider's Climb
registers a ``speed_override``-adjacent ``speed_climb`` bonus
(``Entity.climb_speed()``). Documented simplification: Bear/Cat apply to
saving throws only and Bull/Fox/Owl to ability checks only, exactly as
written in the SRD, but the check advantage does not extend to attack rolls.
"""
from __future__ import annotations

import uuid

from natural20.spell.spell import Spell

# option key -> (label, kind, ability)
#   kind: 'save'  -> save_advantage_modifier on that save ability
#   kind: 'check' -> ability_check_advantage_modifier on that ability
#   kind: 'climb' -> climb speed bonus
OPTIONS = {
    'bear': ('Bear\'s Endurance', 'save', 'constitution'),
    'bull': ('Bull\'s Strength', 'check', 'strength'),
    'cat': ('Cat\'s Grace', 'save', 'dexterity'),
    'fox': ('Fox\'s Cunning', 'check', 'intelligence'),
    'owl': ('Owl\'s Wisdom', 'check', 'wisdom'),
    'spider': ('Spider\'s Climb', 'climb', None),
}


class EnhanceAbilityEffect:

    def __init__(self, source, option_key):
        self.source = source
        self.option = option_key
        label, kind, ability = OPTIONS.get(option_key, OPTIONS['bear'])
        self.kind = kind
        self.ability = ability
        self.label_text = label
        self.uid = f"enhance_ability:{uuid.uuid4().hex[:10]}"
        self.ended = False

    @property
    def id(self):
        return self.uid

    def __str__(self):
        # Tile/effect icon slug (assets/effect/enhance_ability.png).
        return 'enhance_ability'

    def label(self):
        return self.label_text

    # -- hooks -------------------------------------------------------------

    @staticmethod
    def _same_ability(candidate, want):
        c = str(candidate or '').lower()
        if not c:
            return True
        return want.startswith(c) or c.startswith(want[:3])

    def save_advantage_modifier(self, entity, opt=None):
        if self.kind != 'save':
            return [[], []]
        save_type = (opt or {}).get('ability') or (opt or {}).get('save_type')
        if not self._same_ability(save_type, self.ability):
            return [[], []]
        return [[self.uid], []]

    def ability_check_advantage_modifier(self, entity, opt=None):
        if self.kind != 'check':
            return [[], []]
        opt = opt or {}
        check_ability = opt.get('ability')
        skill = opt.get('skill')
        if check_ability is None and skill and hasattr(entity, 'SKILL_AND_ABILITY_MAP'):
            for ab, skills in entity.SKILL_AND_ABILITY_MAP.items():
                if skill in skills:
                    check_ability = ab
                    break
        if not self._same_ability(check_ability, self.ability):
            return [[], []]
        return [[self.uid], []]

    def climb_speed(self, entity, opt=None):
        if self.kind != 'climb':
            return None
        return int((opt or {}).get('value') or 0) + int(entity.speed() or 0)

    def dismiss(self, entity, descriptor=None, opts=None):
        if self.ended:
            return
        self.ended = True
        source = self.source
        if source is not None and getattr(source, 'concentration', None) is self:
            source.drop_concentration()
        entity.remove_effect(self.id)
        for effect_type in ('save_advantage_modifier',
                            'ability_check_advantage_modifier',
                            'climb_speed',
                            'enhance_ability'):
            entries = getattr(entity, 'effects', {}).get(effect_type)
            if not entries:
                continue
            remaining = [d for d in entries if d.get('effect') is not self]
            entity.effects[effect_type] = remaining


class EnhanceAbilitySpell(Spell):

    def build_map(self, orig_action):
        def ask_option(action):
            def set_option(option):
                clone = action.clone()
                clone.summon_variant = option
                return clone

            choices = [[label, key] for key, (label, _k, _a) in OPTIONS.items()]
            return {
                'param': [{'type': 'select_choice', 'choices': choices, 'num': 1}],
                'next': set_option,
            }

        def set_target(target):
            action = orig_action.clone()
            action.target = target
            return ask_option(action)

        return {
            'param': [{'type': 'select_target', 'num': 1,
                       'range': self.properties.get('range', 30),
                       'target_types': ['allies', 'self']}],
            'next': set_target,
        }

    def clone(self):
        clone = super().clone()
        clone.summon_variant = getattr(self, 'summon_variant', None)
        return clone

    def resolve(self, entity, battle, spell_action, battle_map):
        target = spell_action.target
        if target is None or isinstance(target, (list, tuple)):
            return [{'type': 'spell_miss', 'source': entity, 'target': entity,
                     'attack_name': 'Enhance Ability', 'message': 'no_target',
                     'spell': self.properties}]
        option = getattr(spell_action, 'summon_variant', None) or 'bear'
        return [{
            'type': 'enhance_ability', 'source': entity, 'target': target,
            'option': option, 'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'enhance_ability':
            return None
        target = item.get('target')
        source = item.get('source')
        if target is None or source is None or isinstance(target, (list, tuple)):
            return None
        if session is None and battle is not None:
            session = battle.session
        spell = item.get('spell') or {}
        duration = int(spell.get('duration_seconds', 3600) or 3600)
        option = item.get('option') or 'bear'

        # A new cast ends the caster's previous Enhance Ability (the
        # concentration auto-break dismisses it).
        effect = EnhanceAbilityEffect(source, option)
        effect.target = target
        target.register_effect('enhance_ability', EnhanceAbilityEffect,
                               effect=effect, source=source, duration=duration)
        if effect.kind == 'save':
            target.register_effect('save_advantage_modifier', effect,
                                   method_name='save_advantage_modifier',
                                   effect=effect, source=source, duration=duration)
        elif effect.kind == 'check':
            target.register_effect('ability_check_advantage_modifier', effect,
                                   method_name='ability_check_advantage_modifier',
                                   effect=effect, source=source, duration=duration)
        elif effect.kind == 'climb':
            target.register_effect('climb_speed', effect,
                                   method_name='climb_speed',
                                   effect=effect, source=source, duration=duration)
        source.add_casted_effect({'target': target, 'effect': effect,
                                  'expiration': (session.game_time if session else 0)
                                  + duration})
        if battle is not None and hasattr(battle, 'start_concentration'):
            battle.start_concentration(source, effect)
        else:
            source.concentration_on(effect)
        if session is not None:
            session.event_manager.received_event({
                'event': 'spell_buf', 'source': source, 'target': target,
                'spell': spell, 'effect_name': effect.label(),
            })
        return effect
