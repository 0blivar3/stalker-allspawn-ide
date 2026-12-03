import pytest

from spawnforge.core.profiles import ModProfile, ProfileRegistry, built_in_profiles
from spawnforge.core.validation import FieldRule, ObjectSchema


def test_child_profile_inherits_and_overrides_settings():
    registry = ProfileRegistry([ModProfile("base", "Base", "anomaly", settings={"format": "ltx", "version": "1"})])
    registry.add(ModProfile("mod", "Mod", "anomaly", parent_id="base", settings={"version": "2"}))
    assert registry.resolve("mod").settings == {"format": "ltx", "version": "2"}


def test_profile_cycles_are_reported():
    registry = ProfileRegistry([ModProfile("a", "A", "x", "b"), ModProfile("b", "B", "x", "a")])
    with pytest.raises(ValueError, match="cycle"):
        registry.resolve("a")


def test_json_profiles_inherit_rules_and_round_trip(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text(
        '{"profiles": ['
        '{"profile_id":"demo-base","display_name":"Demo Base","adapter_id":"custom-xray",'
        '"settings":{"format":"ltx"},"schema":{"fields":[{"key":"position","kind":"vector3"}]}},'
        '{"profile_id":"demo-mod","display_name":"Demo Mod","adapter_id":"custom-xray",'
        '"parent_id":"demo-base","settings":{"variant":"mod"},'
        '"schema":{"identity_field":"id","reference_fields":["target_id"],'
        '"fields":[{"key":"id","required":true,"kind":"integer"}]}}'
        ']}'
        , encoding="utf-8"
    )

    registry = built_in_profiles()
    assert registry.load_json(path) == ("demo-base", "demo-mod")
    resolved = registry.resolve("demo-mod")
    assert resolved.settings == {"format": "ltx", "variant": "mod"}
    assert resolved.schema.fields == (FieldRule("position", kind="vector3"), FieldRule("id", required=True, kind="integer"))
    assert resolved.schema.identity_field == "id"
    assert resolved.schema.reference_fields == ("target_id",)

    saved = tmp_path / "saved.json"
    registry.save_json(saved)
    restored = ProfileRegistry()
    assert restored.load_json(saved) == tuple(profile.profile_id for profile in registry.profiles)
    assert restored.resolve("demo-mod") == resolved


def test_invalid_profile_file_is_rejected_atomically(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(
        '{"profiles": [{"profile_id":"ok","display_name":"OK","adapter_id":"custom-xray"},'
        '{"profile_id":"broken","display_name":"Broken","adapter_id":"custom-xray",'
        '"parent_id":"missing"}]}',
        encoding="utf-8",
    )
    registry = ProfileRegistry()
    with pytest.raises(ValueError, match="Unknown parent"):
        registry.load_json(path)
    assert registry.profiles == ()
