from natural20.action import Action
from natural20.utils.mounted_combat import controlled_mount, dismount, mount, validate_dismount, validate_mount


class MountAction(Action):
    def __init__(self, session, source, action_type='mount', opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None

    @staticmethod
    def can(entity, battle, options=None):
        return not entity.properties.get('mount_uid') and entity.available_movement(battle) >= entity.speed() // 2 and entity.speed() > 0

    def label(self):
        return 'Mount'

    def build_map(self):
        def select(target):
            self.target = target
            return self

        def select_mode(choice):
            self.opts['controlled'] = choice == 'controlled'
            return {'action': self, 'param': [{'type': 'select_target', 'range': 5,
                    'target_types': ['allies', 'enemies'], 'exclude_self': True, 'num': 1}], 'next': select}

        return {'action': self, 'param': [{'type': 'select_choice', 'num': 1,
                'choices': [['Controlled', 'controlled'], ['Independent', 'independent']]}],
                'next': select_mode}

    def validate(self, battle_map, target=None, battle=None):
        super().validate(battle_map, target, battle)
        try:
            validate_mount(battle_map, self.source, target if target is not None else self.target,
                           battle, self.opts.get('controlled'))
        except ValueError as exc:
            self.errors.append(str(exc))
        return not self.errors

    def resolve(self, session, battle_map, opts=None):
        battle = (opts or {}).get('battle')
        if self.validate(battle_map, battle=battle):
            self.result = [{'type': 'mount', 'source': self.source, 'target': self.target,
                            'map': battle_map, 'controlled': self.opts.get('controlled'),
                            'refresh_map': True}]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') == 'mount':
            mount(item['map'], item['source'], item['target'], battle, item.get('controlled'))


class DismountAction(Action):
    def __init__(self, session, source, action_type='dismount', opts=None):
        super().__init__(session, source, action_type, opts)
        self.target = None

    @staticmethod
    def can(entity, battle, options=None):
        return bool(entity.properties.get('mount_uid')) and entity.available_movement(battle) >= entity.speed() // 2 and entity.speed() > 0

    def label(self):
        return 'Dismount'

    def build_map(self):
        def select(target):
            self.target = target
            return self
        return {'action': self, 'param': [{'type': 'select_empty_space', 'range': 5, 'num': 1}], 'next': select}

    def validate(self, battle_map, target=None, battle=None):
        super().validate(battle_map, target, battle)
        try:
            validate_dismount(battle_map, self.source, target if target is not None else self.target, battle)
        except ValueError as exc:
            self.errors.append(str(exc))
        return not self.errors

    def resolve(self, session, battle_map, opts=None):
        battle = (opts or {}).get('battle')
        if self.validate(battle_map, battle=battle):
            self.result = [{'type': 'dismount', 'source': self.source, 'target': self.target,
                            'map': battle_map, 'refresh_map': True}]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') == 'dismount':
            dismount(item['map'], item['source'], item['target'], battle)


class MountCommandAction(Action):
    def __init__(self, session, source, action_type='mount_command', opts=None):
        super().__init__(session, source, action_type, opts)
        self.choice = None

    @staticmethod
    def can(entity, battle, options=None):
        mount_entity = controlled_mount(entity, battle)
        return bool(mount_entity and battle.current_turn() is entity
                    and mount_entity.total_actions(battle) > 0)

    def label(self):
        return 'Command Mount'

    def build_map(self):
        def select(choice):
            self.choice = choice
            return self
        return {'action': self, 'param': [{'type': 'select_choice', 'num': 1,
                'choices': [['Dash', 'dash'], ['Disengage', 'disengage'], ['Dodge', 'dodge']]}],
                'next': select}

    def validate(self, battle_map, target=None, battle=None):
        super().validate(battle_map, target, battle)
        if self.choice not in ('dash', 'disengage', 'dodge') or not self.can(self.source, battle):
            self.errors.append('The mount cannot use that command now')
        return not self.errors

    def resolve(self, session, battle_map, opts=None):
        battle = (opts or {}).get('battle')
        if self.validate(battle_map, battle=battle):
            self.result = [{'type': self.choice, 'source': controlled_mount(self.source, battle),
                            'battle': battle, 'as_bonus': False, 'as_bonus_action': False}]
        return self


class MountFallReactionAction(Action):
    def __init__(self, session, source):
        super().__init__(session, source, 'mount_fall_reaction')
        self.as_reaction = True

    def label(self):
        return 'Dismount and land standing'

    def __str__(self):
        return self.label()


class MountFallResolutionAction(Action):
    def __init__(self, session, source):
        super().__init__(session, source, 'mount_fall_resolution')
        self.as_reaction = True

    def resolve(self, session, battle_map, opts=None):
        replies = self.async_reactions.get('mount_fall', [])
        if replies:
            self.result = [{'type': 'mount_fall_resolution', 'source': self.source,
                            'use_reaction': bool(replies[-1][1])}]
        return self

    @staticmethod
    def apply(battle, item, session=None):
        if item.get('type') == 'mount_fall_resolution':
            from natural20.utils.mounted_combat import resolve_mount_fall
            resolve_mount_fall(item['source'], battle, item.get('use_reaction'))