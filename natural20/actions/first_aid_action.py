from natural20.action import Action

class FirstAidAction(Action):
    def __init__(self, session, source, action_type='first_aid', opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None

    def clone(self):
        action = type(self)(self.session, self.source, self.action_type, self.opts)
        action.target = self.target
        return action

    @staticmethod
    def can(entity, battle, options=None):
        if battle and entity.total_actions(battle) == 0:
            return False

        unconscious_targets = FirstAidAction.unconscious_targets(entity, battle)
        return len(unconscious_targets) > 0

    @staticmethod
    def unconscious_targets(entity, battle):
        if battle is None or battle.maps is None:
            return []

        battle_map = battle.map_for(entity)
        if battle_map is None:
            return []

        adjacent_squares = entity.melee_squares(battle_map, adjacent_only=True)
        entities = []
        for pos in adjacent_squares:
            entity_pos = battle_map.entity_at(*pos)
            if entity_pos is None:
                continue
            if entity_pos == entity:
                continue
            if not battle_map.can_see(entity, entity_pos):
                continue
            # SRD 5.2.1 p. 18 (Stabilizing a Character): "You can take the
            # Help action to try to stabilize a creature with 0 Hit Points".
            # An Unconscious creature that still has Hit Points (asleep from
            # Sleep) is not dying: there is nothing to stabilize.
            if (entity_pos.unconscious() and entity_pos.hp() <= 0
                    and not entity_pos.stable() and not entity_pos.dead()):
                entities.append(entity_pos)
        return entities

    def build_map(self):
        def set_target(target):
            action = self.clone()
            action.target = target
            return action

        return {
            'param': [
                {
                    'type': 'select_target',
                    'num': 1,
                    'range': 5,
                    'target_types': ['unconscious_targets'],
                    'exclude_self': True
                }
            ],
            'next': set_target
        }

    @classmethod
    def build(cls, session, source):
        return cls(session, source).build_map()

    def resolve(self, session, map, opts=None):
        target = opts['target'] if opts and 'target' in opts else self.target
        battle = opts['battle'] if opts and 'battle' in opts else None
        if target is None:
            raise Exception('target is a required option for :first_aid')

        if 'healers_kit' in self.source.inventory:
            medicine_check = None
            success = True
        else:
            medicine_check = self.source.medicine_check(battle)
            success = medicine_check.result() >= 10

        if success:
            self.result = [{
                'source': self.source,
                'target': target,
                'type': 'first_aid',
                'success': True,
                'battle': battle,
                'roll': medicine_check,
                'healers_kit': medicine_check is None,
            }]
        else:
            self.result = [{
                'source': self.source,
                'target': target,
                'type': 'first_aid',
                'success': False,
                'battle': battle,
                'roll': medicine_check
            }]

    @staticmethod
    def apply(battle, item, session=None):
        if item['type'] == 'first_aid':
            if item['success']:
                if item.get('healers_kit'):
                    from natural20.concern.inventory import item_unit_uses
                    source = item['source']
                    kit = dict(source.inventory['healers_kit'])
                    uses = item_unit_uses(kit)
                    uses[0] -= 1
                    if uses[0] <= 0:
                        source.remove_item('healers_kit')
                    else:
                        kit['uses_remaining'] = uses
                        source.inventory['healers_kit'] = kit
                item['target'].make_stable()
                battle.event_manager.received_event({ "event" : 'first_aid',
                                                      "target": item['target'],
                                                      "source": item['source'],
                                                      "success": True,
                                                      "roll" : item['roll'] })
            else:
                battle.event_manager.received_event({ "event" : 'first_aid',
                                                      "target" : item['target'],
                                                      "source" : item['source'],
                                                      "success" : False,
                                                      "roll" : item['roll'] })

            battle.consume(item['source'], 'action')
