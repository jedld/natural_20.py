from natural20.action import Action
from natural20.utils.target_validation import clear_validation, has_validation_failures
from natural20.actions.shove_action import (
    _is_2024_ruleset,
    _distance_ft,
    _shove_reach_ft,
    _can_spend_unarmed_slot,
    _consume_unarmed_attack_slot,
    _grapple_shove_resolution,
    _unarmed_save_dc,
    auto_fails_str_dex_save,
    choose_defender_save,
    has_free_hand,
)


class GrappleAction(Action):
    def __init__(self, session, source, action_type, opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None
        self.as_reaction = False

    @classmethod
    def can(cls, entity, battle, options=None):
        as_reaction = bool((options or {}).get('as_reaction') or (options or {}).get('opportunity_attack'))
        if not _can_spend_unarmed_slot(entity, battle, as_reaction=as_reaction):
            return False
        session = getattr(battle, 'session', None) or getattr(entity, 'session', None)
        return has_free_hand(entity) and (_is_2024_ruleset(session) or not entity.is_grappling())

    def __str__(self):
        return str(self.action_type).capitalize()

    def validate(self, battle_map, target=None, battle=None):
        clear_validation(self)
        target = self.target if target is None else target
        if target is None:
            self.add_validation_issue('validation.targeting.required')
            return False
        if target is self.source:
            self.add_validation_issue('validation.targeting.self')
        if target.size_identifier() - self.source.size_identifier() > 1:
            self.add_validation_issue('validation.shove.invalid_target_size')
        reach = _shove_reach_ft(self.source)
        distance = _distance_ft(battle_map, self.source, target)
        if distance > reach:
            self.add_validation_issue('validation.targeting.out_of_range',
                                      distance_ft=distance, range_ft=reach)
        if not has_free_hand(self.source):
            self.add_validation_issue('validation.grapple.no_free_hand')
        return not has_validation_failures(self)

    def clone(self):
        action = type(self)(self.session, self.source, self.action_type)
        action.target = self.target
        action.as_reaction = self.as_reaction
        return action

    def build_map(self):
        def set_target(target):
            action = self.clone()
            action.target = target
            return action
        return {
            'action': self,
            'param': [
                {
                    'type': 'select_target',
                    'range': _shove_reach_ft(self.source),
                    'exclude_self': True,
                    'target_types': ['enemies', 'allies'],
                    'num': 1
                }
            ],
            'next': set_target
        }

    @classmethod
    def build(cls, session, source):
        action = GrappleAction(session, source, 'grapple')
        return action.build_map()

    def resolve(self, session, map, opts=None):
        if not opts:
            opts = {}

        target = opts.get('target') or self.target
        battle = opts.get('battle')
        # Recheck at resolution, including scripted and reaction attacks.
        # A previous result must not survive a failed second resolution.
        self.result = []
        if not self.validate(map, target, battle):
            return self

        resolution = _grapple_shove_resolution(session)
        strength_roll = None
        contested_roll = None
        save_dc = None
        grapple_success = False

        if auto_fails_str_dex_save(target, session) or (
                resolution != 'target_saving_throw' and battle and not battle.opposing(self.source, target)):
            grapple_success = True
            if resolution == 'target_saving_throw':
                save_dc = _unarmed_save_dc(self.source)
        elif resolution == 'target_saving_throw':
            save_dc = _unarmed_save_dc(self.source)
            choice = choose_defender_save(
                target, self.source, battle, save_dc,
                kind='grapple',
                action=self,
            )
            if choice == 'fail':
                grapple_success = True
            else:
                contested_roll = target.save_throw(choice, battle)
                grapple_success = contested_roll.result() < save_dc
        else:
            strength_roll = self.source.athletics_check(battle)
            athletics_stats = (target.athletics_proficient() * target.proficiency_bonus()) + target.str_mod()
            acrobatics_stats = (target.acrobatics_proficient() * target.proficiency_bonus()) + target.dex_mod()
            contested_roll = (
                target.athletics_check(battle, description='die_roll.contest')
                if athletics_stats > acrobatics_stats
                else target.acrobatics_check(battle, description='die_roll.contest')
            )
            # A tied contest leaves the situation unchanged (SRD 5.1 p. 77).
            grapple_success = strength_roll.result() > contested_roll.result()

        self.result = [{
            'source': self.source,
            'target': target,
            'type': 'grapple',
            'success': grapple_success,
            'battle': battle,
            'source_roll': strength_roll,
            'target_roll': contested_roll,
            'save_dc': save_dc,
            'as_reaction': bool(self.as_reaction),
        }]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if not session:
            session = battle.session

        if item['type'] == 'grapple':
            if item['success']:
                if item['target'].immune_to_condition('grappled'):
                    session.event_manager.received_event({ "event" : 'grapple_immune',
                                                      "target" : item['target'],
                                                      "source" : item['source']})
                    return

                item['target'].do_grappled_by(item['source'])
                session.event_manager.received_event(  { "event" : 'grapple_success',
                                                      "target" : item['target'],
                                                      "source" : item['source'],
                                                      "source_roll" : item['source_roll'],
                                                      "target_roll" : item['target_roll'],
                                                      "save_dc" : item.get('save_dc') })
            else:
                session.event_manager.received_event(  { "event" : 'grapple_failure',
                                                        "target" : item['target'],
                                                        "source" : item['source'],
                                                        "source_roll" : item['source_roll'],
                                                        "target_roll" : item['target_roll'],
                                                        "save_dc" : item.get('save_dc') })
            if battle:
                _consume_unarmed_attack_slot(battle, item['source'], as_reaction=bool(item.get('as_reaction')))


class DropGrappleAction(Action):
    def __init__(self, session, source, action_type, opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None

    @classmethod
    def can(cls, entity, battle, options=None):
        return entity.is_grappling()

    def build_map(self):
        return self

    @classmethod
    def build(cls, session, source):
        action = DropGrappleAction(session, source, 'drop_grapple')
        return action.build_map()

    def resolve(self, session, map, opts=None):
        item = {
            'source': self.source,
            'type': 'drop_grapple'
        }
        if self.target is not None:
            item['target'] = self.target
        self.result = [item]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item['type'] == 'drop_grapple':
            from natural20.utils.grappling import release
            source = item['source']
            targets = [item['target']] if item.get('target') is not None else list(source.grappling_targets())
            for target in targets:
                release(source, target, battle, reason=item.get('reason'))
