"""Channel Divinity: Turn Undead (Cleric, D&D 5e).

2014 SRD: Each undead within 30 ft of the cleric must make a Wisdom saving
throw. On failure, the creature is *turned* for 1 minute or until it takes
damage. While turned: it must spend its turns trying to move as far away
from the cleric as it can; it can't willingly move within 30 ft of the
cleric; it can't take reactions; for its action it can use only the Dash
action or try to escape a restraint. (We track the status; enforcement is
opportunistic: the status is applied and exposed to controllers/UI.)

5e-2024 (SRD 5.2.1, p. 37): Each undead of the cleric's choice within 30 ft
(the hostile ones) makes a Wisdom save. On a failed save it has the Frightened and
Incapacitated conditions for 1 minute; it tries to move as far from the
cleric as it can on its turns. The effect ends early if the creature takes
any damage, if the cleric has the Incapacitated condition, or if the cleric
dies. Implemented through the source-linked fear table
(``natural20/utils/fear.py``): Frightened + flee + ends-on-damage, plus the
turn riders ``blocks_action`` (no Dash/Action — Incapacitated; movement-only
flee) and ``blocks_reaction``, and ``end_if_source_incapacitated``. An
Undead immune to the Frightened condition is still Incapacitated and still
moves away: it gets the riders without the condition (``riders_if_immune``).
2024 has no Destroy Undead cap on this option (Sear Undead is a separate
feature).

Cost: one Channel Divinity use.
"""

from natural20.action import Action
from natural20.utils.class_feature_registry import register_class_feature


class TurnUndeadAction(Action):
    @staticmethod
    def can(entity, battle):
        if not getattr(entity, 'has_channel_divinity', None):
            return False
        if not entity.has_channel_divinity():
            return False
        if not entity.class_feature('channel_divinity_turn_undead'):
            return False
        if battle is None:
            return True
        state = battle.entity_state_for(entity)
        if not state:
            return False
        return state.get('action', 0) > 0

    def label(self):
        uses = getattr(self.source, 'channel_divinity_count', 0)
        return f"Channel Divinity: Turn Undead ({uses})"

    def __str__(self):
        return "TurnUndead"

    __repr__ = __str__

    def build_map(self):
        return self

    @staticmethod
    def build(session, source):
        return TurnUndeadAction(session, source, 'channel_divinity_turn_undead').build_map()

    def resolve(self, _session, battle_map, opts=None):
        battle = (opts or {}).get('battle')
        results = []
        if battle_map is None and battle is not None:
            try:
                battle_map = battle.map_for(self.source)
            except Exception:
                battle_map = None

        ruleset = getattr(getattr(self.source, 'session', None), 'ruleset', None)
        is_2024 = ruleset is not None and ruleset.name == '5e-2024'

        targets = []
        if battle_map is not None:
            for candidate in battle_map.entities_in_range(self.source, 30):
                if candidate is self.source:
                    continue
                if candidate.dead():
                    continue
                if not (hasattr(candidate, 'undead') and candidate.undead()):
                    continue
                # SRD 5.2.1 p. 37: "Each Undead of your choice within 30
                # feet": the cleric leaves its allies out.
                if is_2024 and battle is not None and not battle.opposing(self.source, candidate):
                    continue
                targets.append(candidate)

        dc = self.source.spell_save_dc('wisdom')
        if hasattr(self.source, 'cleric_level') and not is_2024:
            # SRD 5.1 Destroy Undead cap. SRD 5.2.1 has no destroy option on
            # Turn Undead (the Cleric gets the separate Sear Undead instead).
            destroy_cr_cap = self._destroy_undead_cap(self.source.cleric_level)
        else:
            destroy_cr_cap = None

        for target in targets:
            roll = target.save_throw('wisdom', battle, {'dc': dc})
            success = roll.result() >= dc
            destroyed = False
            if not success and destroy_cr_cap is not None:
                cr = self._target_cr(target)
                if cr is not None and cr <= destroy_cr_cap:
                    destroyed = True
            results.append({
                'type': 'turn_undead',
                'source': self.source,
                'target': target,
                'roll': roll,
                'dc': dc,
                'success': success,
                'destroyed': destroyed,
                'battle': battle,
            })

        if not results:
            results.append({
                'type': 'turn_undead_no_targets',
                'source': self.source,
                'battle': battle,
                '_consume_resources': True,
            })
        else:
            results[0]['_consume_resources'] = True

        self.result = results
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if session is None and battle is not None:
            session = battle.session

        item_type = item.get('type')
        if item_type not in ('turn_undead', 'turn_undead_no_targets'):
            return

        source = item['source']

        if item_type == 'turn_undead':
            target = item['target']
            if item.get('destroyed'):
                if hasattr(target, 'attributes'):
                    target.attributes['hp'] = 0
                statuses = getattr(target, 'statuses', None)
                if statuses is not None and 'dead' not in statuses:
                    statuses.append('dead')
            elif not item.get('success'):
                # Frightened + flee + ends-on-damage + no Reactions for both
                # editions (SRD 5.1 "The turned creature can't take
                # reactions"); 2024 additionally forbids the Dash
                # (Incapacitated: movement-only flee) and ends if the cleric
                # is Incapacitated. Implemented through the source-linked
                # fear table (natural20/utils/fear.py). Under 2024 an Undead
                # immune to the Frightened condition is still Incapacitated
                # and still moves away (SRD 5.2.1 p. 37): it keeps the turn
                # riders without the condition.
                ruleset = getattr(getattr(source, 'session', None), 'ruleset', None)
                is_2024 = ruleset is not None and ruleset.name == '5e-2024'
                from natural20.utils import fear
                fear.apply_fear(
                    target, source,
                    ends_on_damage=True,
                    must_flee=True,
                    spends_turn_fleeing=True,
                    no_dash=is_2024,
                    blocks_reaction=True,
                    end_if_source_incapacitated=is_2024,
                    riders_if_immune=is_2024,
                    duration=60,  # 1 minute, both editions
                    label='turn_undead',
                )

            if session is not None:
                session.event_manager.received_event({
                    'event': 'turn_undead',
                    'source': source,
                    'target': target,
                    'roll': item.get('roll'),
                    'dc': item.get('dc'),
                    'success': item.get('success'),
                    'destroyed': item.get('destroyed'),
                })
        elif item_type == 'turn_undead_no_targets' and session is not None:
            session.event_manager.received_event({
                'source': source,
                'event': 'turn_undead',
                'targets': [],
            })

        if item.get('_consume_resources'):
            if hasattr(source, 'channel_divinity'):
                source.channel_divinity()
            if battle is not None:
                try:
                    battle.consume(source, 'action')
                except Exception:
                    pass

    @staticmethod
    def describe(event):
        if event.get('event') != 'turn_undead':
            return ''
        source = event.get('source')
        target = event.get('target')
        src_name = source.name if source is not None else 'The cleric'
        if target is None:
            return f"{src_name} channels divine energy but no undead are within 30 ft"
        if event.get('destroyed'):
            return f"{src_name} destroys {target.name} with Turn Undead"
        if event.get('success'):
            return f"{target.name} resists {src_name}'s Turn Undead"
        return f"{target.name} is turned by {src_name}"

    @staticmethod
    def _destroy_undead_cap(cleric_level):
        """Returns max CR of undead destroyed outright; None below 5th."""
        if cleric_level >= 17:
            return 4
        if cleric_level >= 14:
            return 3
        if cleric_level >= 11:
            return 2
        if cleric_level >= 8:
            return 1
        if cleric_level >= 5:
            return 0.5
        return None

    @staticmethod
    def _target_cr(target):
        try:
            cr = target.properties.get('challenge', None)
            if cr is None:
                # NPC sheets may carry the rating as ``cr`` instead of the
                # stat-block ``challenge`` key.
                cr = target.properties.get('cr', None)
        except Exception:
            cr = None
        if cr is None:
            return None
        if isinstance(cr, str):
            if '/' in cr:
                num, den = cr.split('/', 1)
                try:
                    return float(num) / float(den)
                except Exception:
                    return None
            try:
                return float(cr)
            except Exception:
                return None
        try:
            return float(cr)
        except Exception:
            return None


# Register with the class-feature registry so PlayerCharacter.available_actions
# surfaces this action automatically when the cleric meets the prerequisites.
register_class_feature(
    feature_id='channel_divinity_turn_undead',
    action_class=TurnUndeadAction,
    provides=lambda entity: TurnUndeadAction.can(entity, None),
)
