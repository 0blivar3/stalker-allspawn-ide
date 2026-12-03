"""JSON-backed mod profiles with schema inheritance and strict validation."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

from .validation import FieldRule, ObjectSchema

_PROFILE_KEYS = {"profile_id", "display_name", "adapter_id", "parent_id", "settings", "schema"}
_SCHEMA_KEYS = {"fields", "identity_field", "reference_fields"}
_FIELD_KEYS = {"key", "required", "non_empty", "kind"}
_VALUE_KINDS = {"text", "integer", "number", "vector3"}


@dataclass(frozen=True)
class ModProfile:
    profile_id: str
    display_name: str
    adapter_id: str
    parent_id: str | None = None
    settings: dict[str, str] = field(default_factory=dict)
    schema: ObjectSchema = ObjectSchema()


def _keys(value: dict[str, Any], allowed: set[str], context: str) -> None:
    extras = set(value) - allowed
    if extras:
        raise ValueError(f"Unknown {context} key(s): {', '.join(sorted(extras))}")


def _required_string(value: dict[str, Any], key: str, context: str) -> str:
    result = value.get(key)
    if not isinstance(result, str) or not result.strip():
        raise ValueError(f"{context}.{key} must be a non-empty string")
    return result


def _profile_from_json(value: Any, index: int) -> ModProfile:
    context = f"profiles[{index}]"
    if not isinstance(value, dict):
        raise ValueError(f"{context} must be an object")
    _keys(value, _PROFILE_KEYS, context)
    profile_id = _required_string(value, "profile_id", context)
    display_name = _required_string(value, "display_name", context)
    adapter_id = _required_string(value, "adapter_id", context)

    parent_id = value.get("parent_id")
    if parent_id is not None and (not isinstance(parent_id, str) or not parent_id.strip()):
        raise ValueError(f"{context}.parent_id must be a non-empty string or null")

    settings = value.get("settings", {})
    if not isinstance(settings, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in settings.items()):
        raise ValueError(f"{context}.settings must map strings to strings")

    schema_data = value.get("schema", {})
    if not isinstance(schema_data, dict):
        raise ValueError(f"{context}.schema must be an object")
    _keys(schema_data, _SCHEMA_KEYS, f"{context}.schema")
    identity_field = schema_data.get("identity_field")
    if identity_field is not None and (not isinstance(identity_field, str) or not identity_field.strip()):
        raise ValueError(f"{context}.schema.identity_field must be a non-empty string or null")
    reference_fields = schema_data.get("reference_fields", [])
    if not isinstance(reference_fields, list) or any(not isinstance(item, str) or not item.strip() for item in reference_fields):
        raise ValueError(f"{context}.schema.reference_fields must be an array of non-empty strings")
    if len({item.casefold() for item in reference_fields}) != len(reference_fields):
        raise ValueError(f"{context}.schema.reference_fields must not contain duplicates")

    field_data = schema_data.get("fields", [])
    if not isinstance(field_data, list):
        raise ValueError(f"{context}.schema.fields must be an array")
    rules: list[FieldRule] = []
    field_names: set[str] = set()
    for field_index, field_value in enumerate(field_data):
        field_context = f"{context}.schema.fields[{field_index}]"
        if not isinstance(field_value, dict):
            raise ValueError(f"{field_context} must be an object")
        _keys(field_value, _FIELD_KEYS, field_context)
        key = _required_string(field_value, "key", field_context)
        if key in field_names:
            raise ValueError(f"{field_context}.key duplicates field '{key}'")
        field_names.add(key)
        required = field_value.get("required", False)
        non_empty = field_value.get("non_empty", False)
        if type(required) is not bool or type(non_empty) is not bool:
            raise ValueError(f"{field_context}.required and non_empty must be booleans")
        kind = field_value.get("kind", "text")
        if not isinstance(kind, str) or kind not in _VALUE_KINDS:
            raise ValueError(f"{field_context}.kind must be one of: {', '.join(sorted(_VALUE_KINDS))}")
        rules.append(FieldRule(key, required, non_empty, kind))

    return ModProfile(
        profile_id=profile_id,
        display_name=display_name,
        adapter_id=adapter_id,
        parent_id=parent_id,
        settings=dict(settings),
        schema=ObjectSchema(tuple(rules), identity_field, tuple(reference_fields)),
    )


def _profile_to_json(profile: ModProfile) -> dict[str, Any]:
    return {
        "profile_id": profile.profile_id,
        "display_name": profile.display_name,
        "adapter_id": profile.adapter_id,
        "parent_id": profile.parent_id,
        "settings": profile.settings,
        "schema": {
            "identity_field": profile.schema.identity_field,
            "reference_fields": list(profile.schema.reference_fields),
            "fields": [
                {"key": rule.key, "required": rule.required, "non_empty": rule.non_empty, "kind": rule.kind}
                for rule in profile.schema.fields
            ],
        },
    }


class ProfileRegistry:
    def __init__(self, profiles: list[ModProfile] | None = None) -> None:
        self._profiles = {profile.profile_id: profile for profile in profiles or []}
        if profiles and len(self._profiles) != len(profiles):
            raise ValueError("Duplicate profile IDs")

    @property
    def profiles(self) -> tuple[ModProfile, ...]:
        return tuple(self._profiles.values())

    def add(self, profile: ModProfile) -> None:
        if profile.profile_id in self._profiles:
            raise ValueError(f"Profile already exists: {profile.profile_id}")
        self._profiles[profile.profile_id] = profile

    def load_json(self, path: Path) -> tuple[str, ...]:
        """Validate a profile file and add it atomically to this registry."""
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON at line {error.lineno}, column {error.colno}: {error.msg}") from error
        if not isinstance(payload, dict):
            raise ValueError("Profile file root must be an object")
        _keys(payload, {"profiles"}, "root")
        entries = payload.get("profiles")
        if not isinstance(entries, list):
            raise ValueError("Root 'profiles' must be an array")
        parsed = [_profile_from_json(item, index) for index, item in enumerate(entries)]
        ids = [profile.profile_id for profile in parsed]
        if len(set(ids)) != len(ids):
            raise ValueError("Profile file contains duplicate profile IDs")
        overlap = set(ids) & self._profiles.keys()
        if overlap:
            raise ValueError(f"Profile already exists: {', '.join(sorted(overlap))}")

        candidate = ProfileRegistry([*self.profiles, *parsed])
        for profile_id in ids:
            candidate.resolve(profile_id)
        self._profiles.update({profile.profile_id: profile for profile in parsed})
        return tuple(ids)

    def to_json(self) -> str:
        return json.dumps({"profiles": [_profile_to_json(profile) for profile in self.profiles]}, indent=2, ensure_ascii=False) + "\n"

    def save_json(self, path: Path) -> None:
        path.write_text(self.to_json(), encoding="utf-8")

    def resolve(self, profile_id: str) -> ModProfile:
        """Merge inherited settings and schema rules from parent to child."""
        if profile_id not in self._profiles:
            raise KeyError(profile_id)
        chain: list[ModProfile] = []
        seen: set[str] = set()
        current: ModProfile | None = self._profiles[profile_id]
        while current is not None:
            if current.profile_id in seen:
                raise ValueError(f"Profile inheritance cycle at {current.profile_id}")
            seen.add(current.profile_id)
            chain.append(current)
            if current.parent_id and current.parent_id not in self._profiles:
                raise ValueError(f"Unknown parent profile '{current.parent_id}' for '{current.profile_id}'")
            current = self._profiles[current.parent_id] if current.parent_id else None

        merged_settings: dict[str, str] = {}
        merged_fields: dict[str, FieldRule] = {}
        identity_field: str | None = None
        reference_fields: list[str] = []
        for item in reversed(chain):
            merged_settings.update(item.settings)
            merged_fields.update((rule.key, rule) for rule in item.schema.fields)
            if item.schema.identity_field is not None:
                identity_field = item.schema.identity_field
            for key in item.schema.reference_fields:
                if key.casefold() not in {value.casefold() for value in reference_fields}:
                    reference_fields.append(key)
        leaf = chain[0]
        return ModProfile(
            leaf.profile_id,
            leaf.display_name,
            leaf.adapter_id,
            leaf.parent_id,
            merged_settings,
            ObjectSchema(tuple(merged_fields.values()), identity_field, tuple(reference_fields)),
        )


def built_in_profiles() -> ProfileRegistry:
    """Register adapter identities, without claiming game-specific field rules."""
    ids = ("soc", "clear-sky", "cop", "coc", "anomaly", "custom-xray")
    return ProfileRegistry([ModProfile(item, item.replace("-", " ").title(), item) for item in ids])
