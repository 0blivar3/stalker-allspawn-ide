from spawnforge.core.ltx import parse_ltx, serialize_ltx


def test_ltx_sections_entries_and_lossless_round_trip():
    source = "; sample\n[alife]\nname = stalker\nposition = 1, 2, 3\n"
    document = parse_ltx(source)
    assert len(document.sections) == 1
    assert document.sections[0].name == "alife"
    assert [entry.key for entry in document.sections[0].entries] == ["name", "position"]
    assert serialize_ltx(document) == source


def test_ltx_preserves_unknown_lines_and_duplicate_sections():
    source = "[object]\nunknown syntax\n[object]\nvalue = x\n"
    document = parse_ltx(source)
    assert [section.name for section in document.sections] == ["object", "object"]
    assert serialize_ltx(document) == source
