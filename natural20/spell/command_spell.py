"""Command — 1st-level enchantment (SRD 5.1 / SRD 5.2.1).

You speak a one-word command to a creature you can see within 60 feet. The
target makes a Wisdom saving throw or obeys the command on its next turn
(SRD 5.2.1 also restricts the base spell to Humanoids; the YAML
``target_creature_types`` gate mirrors that). Higher-level slots affect one
extra creature per slot above 1st.

Commands (``opts.choice``):

* ``approach`` — move toward you by the most direct route, stopping within
  5 feet (AI: the move planner closes in; the creature may still attack).
* ``drop`` — drop what it is holding, then end the turn.
* ``flee`` — spend the turn moving away from you by the fastest means
  (reuses ``natural20/utils/fear.py`` flee_choice: Dash, then away).
* ``grovel`` — fall prone, then end the turn.
* ``halt`` — no movement, action or bonus action on its turn.

AI enforcement: ``GenericController.select_action`` / ``move_for`` check
``get_effect('commanded')`` and obey. For manually controlled characters the
"commanded" status badge plus a combat-log line tell the player which order
they must follow; the DM adjudicates the exact play (documented
simplification). The command lasts until the end of the target's next turn
(same expiry hook pattern as ``TimedConditionEffect``).
"""
from __future__ import annotations

from natural20.spell.spell import Spell

COMMANDS = ('approach', 'drop', 'flee', 'grovel', 'halt')


class CommandedEffect:
    """A one-word command the bearer must obey on its next turn."""

    def __init__(self, source, target, command):
        self.source = source
        self.target = target
        self.command = str(command)
        self.id = f'commanded:{self.command}:{id(self)}'
        # Skip the turn that was already in progress when the spell hit:
        # the command takes hold on the target's *next* turn.
        self.skip_current_turn = False

    def __str__(self):
        return f'commanded:{self.command}'

    # --- lifecycle -----------------------------------------------------

    @staticmethod
    def end_of_turn(entity, opt=None):
        effect = (opt or {}).get('effect')
        if effect is None:
            return
        if effect.skip_current_turn:
            effect.skip_current_turn = False
            return
        effect.end()

    def end(self):
        target = self.target
        if target is None:
            return
        try:
            target.remove_effect(self)
        except Exception:
            pass
        statuses = getattr(target, 'statuses', None)
        if isinstance(statuses, list):
            while 'commanded' in statuses:
                statuses.remove('commanded')
        session = getattr(target, 'session', None)
        if session is not None:
            session.event_manager.received_event({
                'event': 'effect_ended', 'source': target, 'target': target,
                'effect_name': str(self),
            })

    @staticmethod
    def start_of_turn(entity, opt=None):
        effect = (opt or {}).get('effect')
        if effect is None or effect.skip_current_turn:
            return
        cmd = effect.command
        if cmd == 'grovel':
            # do_prone owns the whole prone transition: the condition
            # immunity check, mount/rider toppling (prone_mount_or_rider) and
            # the flying fall (incapacitated_fall). It is a no-op when the
            # creature is already prone. The battle comes from the
            # start_of_turn dispatch opts (entity.py passes {'battle': ...}).
            entity.do_prone((opt or {}).get('battle'))
        elif cmd == 'drop':
            for item in list(entity.equipped_items() or []):
                if item.get('type') == 'weapon' or item.get('subtype') == 'weapon' or item.get('type') == 'shield':
                    try:
                        entity.unequip(item['name'])
                    except Exception:
                        pass

    def restore_hooks(self):
        if self.target is not None:
            self.target.register_event_hook('start_of_turn', CommandedEffect,
                                            effect=self, source=self.source)
            self.target.register_event_hook('end_of_turn', CommandedEffect,
                                            effect=self, source=self.source)

    # --- controller helpers ---------------------------------------------

    @staticmethod
    def commanded(entity, opt=None):
        """Handler for the ``commanded`` effect key: returns the live command."""
        effect = (opt or {}).get('effect')
        if effect is None:
            return (opt or {}).get('value')
        return effect

    @classmethod
    def apply_to(cls, target, command, source=None, battle=None):
        if target is None or command not in COMMANDS:
            return None
        own_turn = False
        if battle is not None:
            try:
                own_turn = battle.current_turn() is target
            except Exception:
                own_turn = False
        effect = cls(source, target, command)
        effect.skip_current_turn = own_turn
        statuses = getattr(target, 'statuses', None)
        if isinstance(statuses, list) and 'commanded' not in statuses:
            statuses.append('commanded')
        target.register_effect('commanded', cls, method_name='commanded',
                               effect=effect, source=source)
        effect.restore_hooks()
        return effect


def commanded_effect(entity):
    """The live CommandedEffect on ``entity`` (or None)."""
    if entity is None or not entity.has_effect('commanded'):
        return None
    try:
        value = entity.eval_effect('commanded')
    except Exception:
        value = None
    if isinstance(value, CommandedEffect):
        return value
    return None


class CommandSpell(Spell):
    def __init__(self, session, source, spell_name, details):
        super().__init__(session, source, spell_name, details)
        self.command = None

    def clone(self):
        spell = super().clone()
        spell.command = self.command
        return spell

    def build_map(self, orig_action):
        def set_command(choice):
            action = orig_action.clone()
            if isinstance(choice, (list, tuple)):
                choice = choice[1] if len(choice) > 1 else choice[0]
            chosen = str(choice).lower()
            if chosen not in COMMANDS:
                chosen = 'halt'
            orig_action.spell_action.command = chosen
            action.spell_action.command = chosen

            def set_target(target):
                action2 = action.clone()
                action2.target = target
                return action2

            extra = max(0, int(getattr(action, 'at_level', 1) or 1) - 1)
            return {
                'param': [{
                    'type': 'select_target',
                    'num': 1 + extra,
                    'range': int(self.properties.get('range', 60) or 60),
                    'target_types': ['enemies'],
                }],
                'next': set_target,
            }

        return {
            'param': [{
                'type': 'select_choice',
                'choices': [[c.title(), c] for c in COMMANDS],
                'num': 1,
            }],
            'next': set_command,
        }

    def resolve(self, entity, battle, spell_action, battle_map):
        from natural20.spell.hold_person_spell import HoldPersonSpell
        targets = (spell_action.target if isinstance(spell_action.target, (list, tuple))
                   else [spell_action.target])
        command = (getattr(spell_action, 'command', None)
                   or getattr(getattr(spell_action, 'spell_action', None), 'command', None)) or 'halt'
        if command not in COMMANDS:
            command = 'halt'
        ability = HoldPersonSpell._caster_spell_ability(entity, spell_action)
        # spell_save_dc is ability-typed on Entity (and Npc overrides it to
        # honour an innate fixed DC via innate_save_dc), so the command's own
        # save ability drives the DC with no extra plumbing.
        dc = entity.spell_save_dc(ability)
        return [{
            'type': 'command',
            'source': entity,
            'target': list(targets),
            'command': command,
            'dc': dc,
            'effect': self,
            'spell': self.properties,
        }]

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') != 'command':
            return
        if session is None and battle is not None:
            session = battle.session
        source = item['source']
        dc = int(item.get('dc', 13) or 13)
        for target in item.get('target') or []:
            if target is None or target.dead():
                continue
            roll = target.save_throw('wisdom', battle=battle,
                                     opts={'dc': dc, 'source': source,
                                           'is_magical': True})
            saved = roll.result() >= dc
            session.event_manager.received_event({
                'event': 'command',
                'source': source,
                'target': target,
                'command': item.get('command'),
                'roll': roll,
                'dc': dc,
                'saved': saved,
                'spell': item.get('effect'),
            })
            if saved:
                continue
            CommandedEffect.apply_to(target, item.get('command'),
                                     source=source, battle=battle)
