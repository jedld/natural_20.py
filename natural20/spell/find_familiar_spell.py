from natural20.spell.spell import Spell
import pdb

class FindFamiliarEffect:
    def __init__(self, source, familiar, battle_map):
        self.source = source
        self.familiar = familiar
        self.battle_map = battle_map
        self.action = None

    @property
    def id(self):
        return 'familiar'

    def __str__(self):
        return 'find_familiar'

    def dismiss(self, entity, effect, opts=None):
        if opts is None:
            opts = {}
        if 'event' in opts:
            event = opts['event']
        else:
            event = 'death'

        if event == 'dismiss_familiar':
            self.battle_map.remove(self.familiar)


def join_familiar_battle(battle, source, familiar):
    if battle and getattr(battle, 'started', False) and source in battle.entities:
        state = battle.entity_state_for(source)
        battle.add(familiar, state['group'], controller=battle.controller_for(source),
                   add_to_initiative=True)

class FindFamiliarSpell(Spell):
    def __init__(self, session, source, spell_name, details):
        super().__init__(session, source, spell_name, details)
        self.familiar = None
        self.familiar_type = 'fey'

    def clone(self):
        spell = super().clone()
        spell.familiar = self.familiar
        spell.familiar_type = self.familiar_type
        return spell

    def build_map(self, orig_action):
        def set_familiar(familiar):
            action = orig_action.clone()
            if isinstance(familiar, list):
                familiar = familiar[1]
            form, separator, creature_type = str(familiar).partition(':')
            if separator and creature_type not in ('celestial', 'fey', 'fiend'):
                raise ValueError('Invalid familiar creature type')
            action.spell_action.familiar = form
            action.spell_action.familiar_type = creature_type if separator else 'fey'

            def set_target(target):
                action2 = action.clone()
                action2.target = target
                return action2

            return {
                'param': [
                    {
                        'type': 'select_empty_space',
                        'num': 1,
                        'range': 10
                    }
                ],
                'next': set_target
            }

        list_of_familiars = []
        for key, entry in self.session.npc_info(familiar=True).items():
            for creature_type in ('fey', 'celestial', 'fiend'):
                value = key if creature_type == 'fey' else f'{key}:{creature_type}'
                list_of_familiars.append([f"{entry['label']} ({creature_type.title()})", value])
        list_of_familiars.sort(key=lambda x: x[0])
        return {
            'param': [
                {
                    'type': 'select_choice',
                    'choices': list_of_familiars,
                    'num': 1
                }],
            'next': set_familiar
        }

    def validate(self, battle_map, target=None):
        super().validate(target)

        if target is None:
            target = self.target

        self.errors = []
        if not target:
            self.errors.append("Invalid target")

        if target and (not isinstance(target, tuple) and not isinstance(target, list)) or len(target) != 2:
            self.errors.append("Invalid target type, should be a position")
            return

        if not self.familiar:
            self.errors.append("No familiar selected")
            return

        familiar_npc = self.session.npc(self.familiar)
        # target must be empty space
        if target and not battle_map.placeable(familiar_npc, *target):
            self.errors.append("Target must be empty space")

        if target and battle_map.distance_to_square(self.source, *target) > 2:
            self.errors.append("Target is out of range")

        if target and not battle_map.can_see_square(self.source, target):
            self.errors.append("Target is not visible")
        
        return len(self.errors) == 0

    @staticmethod
    def apply(battle, item, session=None):
        if battle and session is None:
            session = battle.session

        if item['type'] == 'find_familiar':
            item['source'].remove_effect('find_familiar')

            familiar_npc = session.npc(item['familiar'])
            familiar_npc.owner = item['source']
            familiar_npc.group = item['source'].group
            familiar_npc.properties['race'] = [item.get('familiar_type', 'fey')]
            familiar_npc.properties['familiar'] = True

            battle_map = item['map']

            if not battle_map.placeable(familiar_npc, *item['target']):
                return

            battle_map.place(item['target'], familiar_npc)
            join_familiar_battle(battle, item['source'], familiar_npc)


            for effect in item['source'].casted_effects:
                if isinstance(effect.get('effect'), FindFamiliarEffect):
                    item['source'].remove_effect(effect['effect'])

            item['source'].add_casted_effect({
                'target': item['target'],
                'effect': FindFamiliarEffect(item['source'], familiar_npc, battle_map)
            })

            session.event_manager.received_event({"event" : 'find_familiar',
                                                  "familiar" : familiar_npc,
                                                  "spell" : item['effect'],
                                                  "source": item['source'],
                                                  "target" : item['target'] })




    def resolve(self, entity, battle, spell_action, battle_map):
        position = spell_action.target
        return [{
            'type': 'find_familiar',
            'map': battle_map,
            'level': spell_action.at_level,
            'target': position,
            'source': spell_action.source,
            'familiar': spell_action.spell_action.familiar,
            'familiar_type': spell_action.spell_action.familiar_type,
            'effect': self,
            'spell': self.properties
        }]
