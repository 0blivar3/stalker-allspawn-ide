from spawnforge.core.ltx import max_numeric_id, parse_ltx, serialize_ltx


def test_ltx_sections_entries_and_lossless_round_trip():
    source = "; sample\n[alife]\nname = stalker\nposition = 1, 2, 3\n"
    document = parse_ltx(source)
    assert len(document.sections) == 1
    assert document.sections[0].name == "alife"
    assert document.sections[0].numeric_id is None
    assert [entry.key for entry in document.sections[0].entries] == ["name", "position"]
    assert serialize_ltx(document) == source


def test_numeric_section_header_is_recognized_as_object_id():
    source = "[4621]\nsection_name = smart_terrain\nid = 65535\nname = pri_monolith\n"
    section = parse_ltx(source).sections[0]
    assert section.name == "4621"
    assert section.numeric_id == 4621


def test_ltx_preserves_unknown_lines_and_duplicate_sections():
    source = "[object]\nunknown syntax\n[object]\nvalue = x\n"
    document = parse_ltx(source)
    assert [section.name for section in document.sections] == ["object", "object"]
    assert serialize_ltx(document) == source


def test_max_numeric_id_prefers_numeric_section_headers_and_falls_back_to_id_field():
    document = parse_ltx(
        "[4621]\nid = 65535\n[object]\nID = 42 ; comment\nsecondary_id = 900\n"
        "[another]\nid = custom\nid = 105\n[6000]\nid = 99999\n"
    )
    assert max_numeric_id(document) == 6000
    assert max_numeric_id(parse_ltx("[object]\nid = custom\n")) is None
