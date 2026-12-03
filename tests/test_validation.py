from spawnforge.core.ltx import parse_ltx
from spawnforge.core.model import objects_from_document
from spawnforge.core.validation import FieldRule, ObjectSchema, validate_document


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
