"""Drawing and stowing weapons as part of an attack.

SRD 5.2.1 p. 177 (Attack action): "Equipping and Unequipping Weapons. You
can either equip or unequip one weapon when you make an attack as part of
this action. You do so either before or after the attack. If you equip a
weapon before an attack, you don't need to use it for that attack.
Equipping a weapon includes drawing it from a sheath or picking it up.
Unequipping a weapon includes sheathing, stowing, or dropping it."
SRD 5.2.1 p. 90 (Thrown): "you can draw that weapon as part of the attack."

SRD 5.1 p. 91 (Other Activity on Your Turn): one object interaction per turn
is free, "you could draw your weapon as part of the same action you use to
attack."

Engine model, picked by ``Ruleset.attack_weapon_swap_model()``:

- ``per_attack`` (5e-2024): each attack made as part of the Attack action
  may draw the weapon it is made with, or stow one held weapon after it, not
  both. Drawing a Thrown weapon to throw it is part of that attack and does
  not count.
- ``object_interaction`` (5e-2014): the draw (Thrown weapons too) or the
  stow spends the turn's free object interaction (``free_object_interaction``,
  shared with doors and picking items up).

An ``AttackAction`` whose ``using`` weapon is carried (top level of the
inventory) but not held draws it: ``resolve`` equips it before the attack
roll. ``AttackAction.stow_after`` names a held weapon that goes back into the
inventory after the attack. The drawn weapon needs free hands
(``Entity.check_equip``). Stowing stands in for sheathing, stowing and
dropping alike. Only Attack-action attacks qualify: not opportunity attacks,
bonus-action or legendary attacks, or NPC stat-block attacks.
"""

from __future__ import annotations

PER_ATTACK = 'per_attack'
OBJECT_INTERACTION = 'object_interaction'


def swap_model(session) -> str:
    ruleset = getattr(session, 'ruleset', None)
    hook = getattr(ruleset, 'attack_weapon_swap_model', None)
    return hook() if callable(hook) else OBJECT_INTERACTION


def _attack_action_attack(action) -> bool:
    if getattr(action, 'npc_action', None) or not getattr(action, 'using', None):
        return False
    second_hand = getattr(action, 'second_hand', None)
    return not (
        getattr(action, 'as_reaction', False)
        or getattr(action, 'as_bonus_action', False)
        or getattr(action, 'legendary_action', False)
        or (callable(second_hand) and second_hand())
    )


def carried(entity, weapon) -> bool:
    """True when ``weapon`` sits at the top level of the inventory."""
    entry = (getattr(entity, 'inventory', None) or {}).get(weapon)
    if not isinstance(entry, dict):
        return False
    try:
        return int(entry.get('qty', 0) or 0) > 0
    except (TypeError, ValueError):
        return False


def held(entity, weapon) -> bool:
    return weapon in (entity.properties.get('equipped') or [])


def weapon_to_draw(action):
    """The weapon this attack draws first, or None."""
    if not _attack_action_attack(action):
        return None
    entity, weapon = action.source, action.using
    if held(entity, weapon) or not carried(entity, weapon):
        return None
    detail = entity.session.load_weapon(weapon)
    if not isinstance(detail, dict) or detail.get('subtype') != 'weapon':
        return None
    return weapon


def uses_object_interaction(action) -> bool:
    """Does this attack's draw or stow spend the turn's free interaction?"""
    if swap_model(action.session) != OBJECT_INTERACTION:
        return False
    return bool(weapon_to_draw(action) or getattr(action, 'stow_after', None))


def swap_issue(action, battle=None):
    """Validation key when the attack's draw or stow is not allowed, else None."""
    draw = weapon_to_draw(action)
    stow = getattr(action, 'stow_after', None)
    if not draw and not stow:
        return None
    entity = action.source
    if stow and (not _attack_action_attack(action) or not held(entity, stow)):
        return 'validation.attack.weapon_swap'
    if draw and stow:
        # One equip or unequip per attack. In 2024 the draw of a Thrown
        # weapon that is thrown belongs to the attack itself.
        if swap_model(action.session) == OBJECT_INTERACTION or not action.thrown:
            return 'validation.attack.one_weapon_swap'
    if draw and entity.check_equip(draw) != 'ok':
        return 'validation.attack.hands_full'
    if (battle is not None and uses_object_interaction(action)
            and not entity.free_object_interaction(battle)):
        return 'validation.attack.no_object_interaction'
    return None


def draw_weapon(action):
    """Equip the weapon this attack draws (before the attack roll).

    Returns the drawn weapon or None. Calling it again after the weapon is in
    hand returns None, so a re-run of ``resolve`` draws only once.
    """
    draw = weapon_to_draw(action)
    if draw:
        action.source.equip(draw)
    return draw


def swap_item(action, battle, drawn):
    """Result item for the draw/stow of this attack, or None."""
    stow = getattr(action, 'stow_after', None)
    if not drawn and not stow:
        return None
    object_interaction = (swap_model(action.session) == OBJECT_INTERACTION)
    return {
        'type': 'attack_weapon_swap',
        'source': action.source,
        'battle': battle,
        'drawn': drawn,
        'stowed': stow,
        'object_interaction': object_interaction,
    }


def apply_swap(battle, item, session):
    source = item['source']
    stow = item.get('stowed')
    if stow and held(source, stow):
        source.unequip(stow)
    if battle is not None and item.get('object_interaction'):
        battle.consume(source, 'free_object_interaction', 1)
    session.event_manager.received_event({
        'event': 'attack_weapon_swap',
        'source': source,
        'drawn': item.get('drawn'),
        'stowed': stow,
    })


def swap_attack_variants(entity, session, battle, weapon_attacks, valid_weapon_types):
    """Attack-action attacks that draw a carried weapon or stow a held one.

    * Draw: one attack (plus a throw for Thrown weapons) with each carried
      weapon that is not in hand, when the hands allow it.
    * Stow: attack with a held weapon, then put it away. Offer this when
      one or more such attacks can free the hands for a carried weapon.
    """
    from natural20.actions.attack_action import AttackAction

    variants = []
    blocked = []  # carried weapons the hands cannot take now
    for weapon, entry in list((getattr(entity, 'inventory', None) or {}).items()):
        if held(entity, weapon) or not carried(entity, weapon):
            continue
        detail = session.load_weapon(weapon)
        if not isinstance(detail, dict) or detail.get('subtype') != 'weapon':
            continue
        if detail.get('type') not in valid_weapon_types:
            continue
        if 'ammo' in detail and not entity.item_count(detail['ammo']) > 0:
            continue
        if entity.check_equip(weapon) != 'ok':
            blocked.append((weapon, detail))
            continue
        modes = [False]
        if 'thrown' in (detail.get('properties') or []):
            modes.append(True)
        for thrown in modes:
            action = AttackAction(session, entity, 'attack')
            action.using = weapon
            action.thrown = thrown or None
            if swap_issue(action, battle) is None:
                variants.append(action)

    if blocked:
        # With one weapon in each hand, switching to a two-handed
        # weapon takes two stows. Check whether a sequence of stows
        # could make room. Each attack still puts away only its own
        # weapon. A shield or a creature held in a hand stays put.
        stowable = {}
        for attack in weapon_attacks:
            if not attack.thrown and held(entity, attack.using):
                stowable.setdefault(attack.using, attack)
        # An empty bow occupies both hands but has no attack with
        # which to put it away. An Unarmed Strike (e.g. a kick) is
        # still an attack for the purpose of stowing a weapon.
        equipped = entity.equipped_items()
        for item in equipped:
            using = item['name']
            if item.get('subtype') != 'weapon' or using in stowable:
                continue
            ammo = (session.load_weapon(using) or {}).get('ammo')
            if ammo and entity.item_count(ammo) == 0:
                strike = AttackAction(session, entity, 'attack')
                strike.using = 'unarmed_attack'
                stowable[using] = strike
        freed = sum(entity.hand_slots_required(item) for item in equipped
                    if item['name'] in stowable and item.get('subtype') == 'weapon')
        remaining = entity.used_hand_slots() - freed
        if not any(remaining + entity.hand_slots_required(entity._to_item(w, d)) <= 2.0
                   for w, d in blocked):
            return variants
        for using, attack in stowable.items():
            action = attack.clone()
            action.stow_after = using
            if swap_issue(action, battle) is None:
                variants.append(action)
    return variants
