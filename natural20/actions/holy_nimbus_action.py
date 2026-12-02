"""Holy Nimbus (Oath of Devotion subclass feature, SRD 5.2.1 / PHB 2024).

As a Bonus Action you imbue your Aura of Protection with holy power for 10
minutes (no action required to sustain). Once used, it returns on a Long
Rest; you can also restore the use by expending a level 5 paladin spell
slot (``opts['consume_slot']`` on a later cast, no action).

While active:

* Holy Ward — advantage on saving throws forced by a Fiend or Undead
  (``save_advantage`` check in ``Entity._roll_save_throw`` via
  ``natural20/utils/holy_nimbus.py``).
* Radiant Damage — an enemy that starts its turn within your aura takes
  radiant damage equal to your Charisma modifier + proficiency bonus.

Mechanics and the aura zone live in ``natural20/utils/holy_nimbus.py``;
this module is the action-bar glue.
"""

from natural20.action import Action
from natural20.utils.class_feature_registry import register_class_feature
from natural20.utils.holy_nimbus import (
    HOLY_NIMBUS_POOL,
    HolyNimbusEffect,
    HolyNimbusZone,
    aura_range_ft,
    holy_nimbus_damage,
    register_holy_nimbus,
)

DURATION_SECONDS = 10 * 60


class HolyNimbusAction(Action):
    def __init__(self, session, source, action_type, opts=None):
        super().__init__(session, source, action_type, opts)
        self.as_bonus_action = True
        opts = opts or {}
        self.consume_slot = bool(opts.get('consume_slot'))

    @staticmethod
    def can(entity, battle):
        if not entity.class_feature('holy_nimbus'):
            return False
        if entity.has_effect('holy_nimbus'):
            return False
        has_use = entity.has_resource(HOLY_NIMBUS_POOL)
        can_pay_slot = _has_level5_slot(entity)
        if not has_use and not can_pay_slot:
            return False
        if battle is None:
            return True
        state = battle.entity_state_for(entity)
        return bool(state) and state.get('bonus_action', 0) > 0

    def label(self):
        uses = self.source.resource_value(HOLY_NIMBUS_POOL)
        if not uses and _has_level5_slot(self.source):
            return "Holy Nimbus (level 5 slot)"
        return f"Holy Nimbus ({uses})"

    def button_label(self):
        return self.label()

    def __str__(self):
        return "HolyNimbus"

    __repr__ = __str__

    def build_map(self):
        return self

    @staticmethod
    def build(session, source):
        return HolyNimbusAction(session, source, 'holy_nimbus').build_map()

    def resolve(self, session, battle_map=None, opts=None):
        battle = (opts or {}).get('battle')
        if battle is None:
            battle = getattr(session, 'current_battle', None) or getattr(
                self.source.session, 'current_battle', None)
        if battle_map is None and battle is not None:
            battle_map = battle.map_for(self.source)
        self.result = [{
            'type': 'holy_nimbus',
            'source': self.source,
            'target': self.source,
            'battle': battle,
            'map': battle_map,
            'consume_slot': self.consume_slot,
            '_consume_resources': True,
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'holy_nimbus':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        battle_map = item.get('map') or (battle.map_for(source) if battle else None)

        # Restore a spent use by spending a level 5 slot instead of the pool.
        if item.get('consume_slot'):
            try:
                source.consume_spell_slot(5, 'paladin')
            except Exception:
                pass
        elif item.get('_consume_resources'):
            source.consume_resource(HOLY_NIMBUS_POOL)
            if battle is not None:
                battle.consume(source, 'bonus_action')
        if source.get_resource(HOLY_NIMBUS_POOL) is None:
            source.register_resource(HOLY_NIMBUS_POOL, 1, restore_on='long_rest')

        zone = None
        if battle_map is not None:
            zone = HolyNimbusZone(source, battle, battle_map,
                                  holy_nimbus_damage(source),
                                  aura_range_ft(source))
            register_holy_nimbus(battle, zone)

        effect = HolyNimbusEffect(source, zone)
        source.register_effect('holy_nimbus', HolyNimbusEffect, effect=effect,
                               source=source, duration=DURATION_SECONDS)
        source.add_casted_effect({'target': source, 'effect': effect,
                                  'expiration': session.game_time + DURATION_SECONDS
                                  if session else None})

        session.event_manager.received_event({
            'event': 'holy_nimbus',
            'source': source,
            'target': source,
            'damage': holy_nimbus_damage(source),
            'radius': aura_range_ft(source),
            'slot': bool(item.get('consume_slot')),
        })
        return zone


def _has_level5_slot(entity) -> bool:
    try:
        return entity.spell_slots_count(5, 'paladin') > 0
    except Exception:
        return False


register_class_feature(
    feature_id='holy_nimbus',
    action_class=HolyNimbusAction,
)
