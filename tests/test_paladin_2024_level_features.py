"""2024 Paladin overlay levels (SRD 5.2.1 Paladin Features table, p. 53).

* Level 5 is "Extra Attack, Faithful Steed" (p. 55). The overlay's
  progression.level_5 replaces the base level's list, so it must name Extra
  Attack itself.
* Divine Sense is the Channel Divinity option a Paladin starts with at
  level 3 (p. 54), not a level 1 feature.
* 5e-2014 is unchanged.
"""
from natural20.sidekick import extra_attack_count
from tests.test_paladin_2024_fixes import _paladin, _session


def test_2024_level5_paladin_has_extra_attack_and_faithful_steed(tmp_path):
    paladin = _paladin(_session(tmp_path, "5e-2024"), 5)
    assert paladin.class_feature("extra_attack")
    assert extra_attack_count(paladin) == 2
    assert paladin.class_feature("faithful_steed")


def test_2024_divine_sense_arrives_with_channel_divinity(tmp_path):
    session = _session(tmp_path, "5e-2024")
    for level in (1, 2):
        paladin = _paladin(session, level)
        assert not paladin.class_feature("divine_sense"), level
        assert not paladin.class_feature("channel_divinity"), level
    paladin = _paladin(session, 3)
    assert paladin.class_feature("divine_sense")
    assert paladin.class_feature("channel_divinity")


def test_2014_paladin_levels_unchanged(tmp_path):
    session = _session(tmp_path, "5e-2014")
    assert _paladin(session, 1).class_feature("divine_sense")
    paladin = _paladin(session, 5)
    assert paladin.class_feature("extra_attack")
    assert not paladin.class_feature("faithful_steed")
