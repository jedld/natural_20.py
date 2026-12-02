import natural20.controller as controller
from natural20.exceptions import GameLoopControl
from natural20.generic_controller import GenericController

class ManualControl(GameLoopControl):
    pass

class WebController(GenericController):
    def __init__(self, session, user, sid = None):
        super().__init__(session)
        self.users = set()
        self.sids = []
        self.users.add(user)

    def add_sid(self, sid):
        self.sids.append(sid)

    def add_user(self, user):
        self.users.add(user)

    def get_users(self):
        return self.users

    def roll_for(self, entity, die_type, number_of_times, description, advantage=False, disadvantage=False):
        pass

    def move_for(self, entity, battle):
        # raise exception to return back to the webapp
        raise ManualControl()
    
    def opportunity_attack_listener(self, battle, session, entity, map, event):
        self.reaction = event
        actions = [s for s in entity.available_actions(session, battle, opportunity_attack=True)]

        valid_actions = []
        for action in actions:
            valid_targets = battle.valid_targets_for(entity, action)
            for target in event.get('targets', [event['target']]):
                if target in valid_targets:
                    candidate = action.clone()
                    candidate.target = target
                    candidate.as_reaction = True
                    valid_actions.append(candidate)
        if len(valid_actions) == 0:
            return None
        yield battle, entity, valid_actions

    def legendary_action_listener(self, battle, session, entity, map, event):
        # A human picks legendary actions: open a phase in the UI instead.
        from natural20.utils.legendary_actions import has_legendary_choice
        if has_legendary_choice(entity, battle):
            battle.queue_legendary_phase(entity)
        return None

    def select_reaction(self, entity, battle, map, valid_actions, event):
        yield battle , entity, valid_actions

    def prompt_bardic_inspiration(self, entity, battle, context):
        use_die = yield entity, context
        return bool(use_die)
    
