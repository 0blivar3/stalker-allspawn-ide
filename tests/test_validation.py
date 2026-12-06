from spawnforge.core.ltx import max_numeric_id, parse_ltx
from spawnforge.core.model import objects_from_document
from spawnforge.core.validation import (
    FieldRule,
    ObjectSchema,
    validate_document,
    validate_workspace_ids,
    validate_workspace_references,
)


def test_interchange_model_keeps_unknown_and_duplicate_properties():
    document = parse_ltx("[object]\ncustom = untouched\ncustom = second\n")
    obj = objects_from_document(document)[0]
    assert obj.values_for("custom") == ("untouched", "second")


def test_schema_reports_required_invalid_and_duplicate_identity_fields():
    document = parse_ltx(
        "[first]\nid = 7\nposition = 1, nope, 3\n"
        "[second]\nid = 7\n"
    )
    schema = ObjectSchema(
        fields=(FieldRule("id", required=True, kind="integer"), FieldRule("position", required=True, kind="vector3")),
        identity_field="id",
    )
    issues = validate_document(document, schema)
    assert [(issue.code, issue.section) for issue in issues] == [
        ("invalid-field-value", "first"),
        ("missing-field", "second"),
        ("duplicate-identity", "second"),
    ]


def test_unknown_fields_are_not_rejected_by_a_schema():
    document = parse_ltx("[object]\nfuture_engine_field = preserved\n")
    assert validate_document(document, ObjectSchema()) == ()


def test_workspace_reference_validation_uses_only_configured_fields():
    documents = [
        ("a.ltx", parse_ltx("[target]\nid = 10 ; existing object\n[target2]\nid = 11\n")),
        ("b.ltx", parse_ltx("[object]\nid = 20\ntarget_id = 10 ; a link\nother_id = 999\n")),
    ]
    schema = ObjectSchema(identity_field="id", reference_fields=("target_id",))
    assert validate_workspace_references(documents, schema) == ()

    missing = ("b.ltx", parse_ltx("[object]\nid = 20\ntarget_id = 999\n"))
    issues = validate_workspace_references([documents[0], missing], schema)
    assert len(issues) == 1
    assert issues[0].code == "missing-reference"
    assert "b.ltx" in issues[0].message


def test_workspace_id_validation_reports_each_duplicate_location():
    documents = [
        ("all.ltx", parse_ltx("[first]\nid = 007 ; comment\n")),
        ("level.ltx", parse_ltx("[second]\nid = 7\n[third]\nid = custom\n")),
    ]

    issues = validate_workspace_ids(documents)
    assert len(issues) == 2
    assert {issue.file_path for issue in issues} == {"all.ltx", "level.ltx"}
    assert all(issue.code == "duplicate-workspace-id" for issue in issues)
    assert {issue.line for issue in issues} == {2}
    assert all("is repeated at 2 locations" in issue.message for issue in issues)


def test_unassigned_all_spawn_id_is_ignored_for_duplicates_and_maximum():
    document = parse_ltx("[first]\nid = 65535\n[second]\nid = 65535\n[real]\nid = 42000\n")

    assert validate_workspace_ids([("all.ltx", document)]) == ()
    assert max_numeric_id(document) == 42000
