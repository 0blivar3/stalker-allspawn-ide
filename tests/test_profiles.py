import pytest

from spawnforge.core.profiles import ModProfile, ProfileRegistry


def test_child_profile_inherits_and_overrides_settings():
    registry = ProfileRegistry([ModProfile("base", "Base", "anomaly", settings={"format": "ltx", "version": "1"})])
    registry.add(ModProfile("mod", "Mod", "anomaly", parent_id="base", settings={"version": "2"}))
    assert registry.resolve("mod").settings == {"format": "ltx", "version": "2"}


def test_profile_cycles_are_reported():
    registry = ProfileRegistry([ModProfile("a", "A", "x", "b"), ModProfile("b", "B", "x", "a")])
    with pytest.raises(ValueError, match="cycle"):
        registry.resolve("a")
