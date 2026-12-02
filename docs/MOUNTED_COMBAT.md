# Mounted Combat

Mounted combat is implemented in the engine and both VTT clients. The rules follow SRD 5.1 (2014) by default and SRD 5.2.1 (2024) when the campaign ruleset is `5e-2024`.

## Mount Eligibility

An authored creature can be mounted when its NPC YAML sets `mountable: true`. It must be willing (the default unless `mount_willing: false`) and at least one size larger than its rider. Set `mount_trained: true` when it is trained to accept a rider and can be controlled. The bundled Riding Horse and Warhorse are marked mountable and trained.

The rider uses **Mount** to choose Controlled or Independent and then select the creature. **Dismount** prompts for an unoccupied square within 5 feet. Each transition costs half the rider's Speed, rounded down, and requires that much remaining movement. In 2014, mounting or dismounting is limited to once during the rider's turn. The 2024 rules do not apply that once-per-move limit.

## Controlled Mounts

A controlled mount shares the rider's initiative slot. It receives its own movement, action, and bonus-action resources at the start of the rider's turn, and can move on that turn. Its only action choices are Dash, Disengage, and Dodge. **Command Mount** spends the mount's action, not the rider's action. Movement paths initiated from the rider are resolved using the mount's speed, footprint, and resources.

An independent mount remains in initiative order and can take its normal actions. It is not directly moved by the rider's VTT movement command.

## Rules Differences

- 2014: when a mount provokes an opportunity attack, its attacker can target the mount or rider. The VTT reaction prompt presents both legal targets.
- 2024: that additional rider target is not offered.
- 2014: when a mount is knocked prone, the rider can use a reaction to dismount and land standing; declining leaves the rider prone beside it.
- 2024: when either mount or rider is knocked prone, the rider makes a DC 10 Dexterity save or falls prone in an unoccupied space within 5 feet.
- Both editions: when forced movement moves the mount against its will, the rider makes a DC 10 Dexterity save or falls prone within 5 feet. Prone, unconscious, or dead riders are dismounted. Falling from an airborne mount also uses the normal falling rules.
- A mounted rider can use a lance one-handed. Its 5-foot disadvantage applies in 2014; it does not apply under the 2024 rules.

## VTT And Persistence

The rider and mount remain separate entities sharing map coordinates. Both stay targetable and serializable. Clicking their shared square in either VTT offers a creature picker. In 2D the rider token overlays the mount token; in 3D the rider is centered above it, including when the mount flies. Movement animations and movement-triggered effects follow both entities.

Mount links are stored as entity UIDs in serialized entity properties, so map/battle save-load and undo preserve the relationship. Removing, dismounting, or directly displacing either creature cleans up the links. MCP uses the same mount actions and supports moving a controlled mount via the rider UID.

Known scope boundary: a general mountability/anatomy or trained/willingness system is not inferred from creature type. Campaign authors mark eligible creatures explicitly. Saddles, carrying capacity, mounted travel, and broader vehicle rules are not modeled here.
