from pathlib import Path
import zipfile

from spawnforge.core.project_tools import compare_workspaces, index_workspace


def test_workspace_index_includes_fields_and_nested_ltx(tmp_path):
    workspace = tmp_path / "workspace"
    nested = workspace / "levels"
    nested.mkdir(parents=True)
    (workspace / "all.ltx").write_text("[object]\nid = 12\nname = stalker\n", encoding="utf-8")
    (nested / "level.ltx").write_text("[other]\nposition = 1, 2, 3\n", encoding="utf-8")

    rows = index_workspace(workspace)
    assert [(row.section, row.object_id, row.name) for row in rows] == [("object", "12", "stalker"), ("other", "", "")]
    assert rows[1].path.name == "level.ltx"


def test_workspace_diff_reports_added_removed_and_changed_sections(tmp_path):
    path = tmp_path / "all.ltx"
    before = {path: "[object]\nid = 1\nname = old\n[object]\nid = 2\n"}
    after = {path: "[object]\nid = 1\nname = new\n[object]\nid = 3\n"}

    changes = compare_workspaces(before, after)
    assert {(change.kind, change.identity) for change in changes} == {
        ("changed", "id 1 #1"), ("removed", "id 2 #1"), ("added", "id 3 #1")
    }


def test_backup_contains_workspace_source_and_previous_output(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "all.ltx").write_text("[object]\nid = 1\n", encoding="utf-8")
    source = tmp_path / "original.spawn"
    source.write_bytes(b"original")
    output = tmp_path / "compiled.spawn"
    output.write_bytes(b"previous")

    from spawnforge.core.project_tools import backup_workspace
    archive = backup_workspace(workspace, source, output)

    with zipfile.ZipFile(archive) as bundle:
        assert bundle.read("workspace/all.ltx").startswith(b"[object]")
        assert bundle.read("source-spawn/original.spawn") == b"original"
        assert bundle.read("previous-output/compiled.spawn") == b"previous"
