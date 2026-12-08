"""Schema-driven structural and field validation for imported spawn objects."""

from dataclasses import dataclass
import math
from typing import Iterable, Literal

from .model import SpawnObject, objects_from_document
from .ltx import SpawnDocument, UNASSIGNED_OBJECT_ID

ValueKind = Literal["text", "integer", "number", "vector3"]


@dataclass(frozen=True)
class FieldRule:
    key: str
    required: bool = False
    non_empty: bool = False
    kind: ValueKind = "text"


@dataclass(frozen=True)
class ObjectSchema:
    """Rules supplied by a game adapter/profile, never guessed by the core."""

    fields: tuple[FieldRule, ...] = ()
    identity_field: str | None = None
    reference_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidationIssue:
    severity: Literal["error", "warning"]
    code: str
    message: str
    section: str
    line: int
    file_path: str | None = None


def _matches_kind(value: str, kind: ValueKind) -> bool:
    if kind == "text":
        return True
    if kind == "integer":
        try:
            int(value, 10)
            return True
        except ValueError:
            return False
    if kind == "number":
        try:
            return math.isfinite(float(value))
        except ValueError:
            return False
    if kind == "vector3":
        parts = [part.strip() for part in value.split(",")]
        if len(parts) != 3:
            return False
        try:
            return all(math.isfinite(float(part)) for part in parts)
        except ValueError:
            return False
    return False


def validate_document(document: SpawnDocument, schema: ObjectSchema | None = None) -> tuple[ValidationIssue, ...]:
    """Check generic structure and only the field rules explicitly supplied."""
    rules = schema or ObjectSchema()
    issues: list[ValidationIssue] = []
    identities: dict[str, SpawnObject] = {}

    for obj in objects_from_document(document):
        if not obj.section_name:
            issues.append(ValidationIssue("error", "empty-section", "Section name is empty.", obj.section_name, obj.source_line))

        by_key: dict[str, list] = {}
        for prop in obj.properties:
            by_key.setdefault(prop.key, []).append(prop)
        for key, props in by_key.items():
            if len(props) > 1:
                issues.append(ValidationIssue(
                    "warning", "duplicate-key", f"Field '{key}' appears {len(props)} times; its meaning may be ambiguous.", obj.section_name, props[1].line,
                ))

        for rule in rules.fields:
            values = by_key.get(rule.key, [])
            if not values:
                if rule.required:
                    issues.append(ValidationIssue("error", "missing-field", f"Required field '{rule.key}' is missing.", obj.section_name, obj.source_line))
                continue
            value = values[0].value
            if rule.non_empty and not value.strip():
                issues.append(ValidationIssue("error", "empty-field", f"Field '{rule.key}' must not be empty.", obj.section_name, values[0].line))
            elif not _matches_kind(value, rule.kind):
                issues.append(ValidationIssue("error", "invalid-field-value", f"Field '{rule.key}' is not a valid {rule.kind} value.", obj.section_name, values[0].line))

        if rules.identity_field:
            values = by_key.get(rules.identity_field, [])
            if values:
                identity = values[0].value
                if identity in identities:
                    first = identities[identity]
                    issues.append(ValidationIssue(
                        "error", "duplicate-identity", f"Identity '{identity}' is also used by section '{first.section_name}'.", obj.section_name, values[0].line,
                    ))
                else:
                    identities[identity] = obj

    return tuple(issues)


def validate_workspace_references(
    documents: Iterable[tuple[str, SpawnDocument]], schema: ObjectSchema,
) -> tuple[ValidationIssue, ...]:
    """Validate only explicitly configured scalar references to an identity field."""
    if not schema.identity_field or not schema.reference_fields:
        return ()
    materialized = tuple(documents)

    def scalar_value(value: str) -> str:
        return value.partition(";")[0].strip()

    identities = {
        scalar_value(prop.value)
        for _path, document in materialized
        for obj in objects_from_document(document)
        for prop in obj.properties
        if prop.key.casefold() == schema.identity_field.casefold() and scalar_value(prop.value)
    }
    issues: list[ValidationIssue] = []
    configured = {field.casefold() for field in schema.reference_fields}
    for path, document in materialized:
        for obj in objects_from_document(document):
            for prop in obj.properties:
                if prop.key.casefold() not in configured or not scalar_value(prop.value):
                    continue
                target = scalar_value(prop.value)
                if target not in identities:
                    issues.append(ValidationIssue(
                        "warning",
                        "missing-reference",
                        f"[{path}] field '{prop.key}' points to missing '{schema.identity_field}' value '{target}'.",
                        obj.section_name,
                        prop.line,
                        path,
                    ))
    return tuple(issues)


def validate_workspace_ids(
    documents: Iterable[tuple[str, SpawnDocument]],
) -> tuple[ValidationIssue, ...]:
    """Warn at every occurrence of a repeated object ID across documents."""
    occurrences: dict[str, list[tuple[str, str, int]]] = {}
    for path, document in documents:
        for obj in objects_from_document(document):
            section = next((item for item in document.sections if item.line == obj.source_line), None)
            if section is not None and section.numeric_id is not None:
                numeric_value = section.numeric_id
                line = obj.source_line
            else:
                identity = next((prop for prop in obj.properties if prop.key.casefold() == "id"), None)
                if identity is None:
                    continue
                value = identity.value.partition(";")[0].strip()
                if not value.isdecimal():
                    continue
                numeric_value = int(value, 10)
                line = identity.line
            if numeric_value != UNASSIGNED_OBJECT_ID:
                occurrences.setdefault(str(numeric_value), []).append((path, obj.section_name, line))

    issues: list[ValidationIssue] = []
    for object_id, locations in occurrences.items():
        if len(locations) < 2:
            continue
        for path, section, line in locations:
            issues.append(ValidationIssue(
                "warning",
                "duplicate-workspace-id",
                f"ID '{object_id}' is repeated at {len(locations)} locations.",
                section,
                line,
                path,
            ))
    return tuple(issues)
