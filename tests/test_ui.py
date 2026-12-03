import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from spawnforge.ui.main_window import MainWindow


def test_opening_ltx_populates_diagnostics_and_profile_selector(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "sample.ltx"
    path.write_text("[object]\nname = stalker\nname = duplicate\n", encoding="utf-8")

    window = MainWindow()
    window.load_file(path)

    assert window._profile_selector.count() == 6
    assert window._diagnostics.topLevelItemCount() == 1
    assert window._diagnostics.topLevelItem(0).text(0) == "Warning"
    window.close()
    app.processEvents()


def test_loaded_json_profile_applies_its_validation_rules(tmp_path):
    app = QApplication.instance() or QApplication([])
    spawn_path = tmp_path / "sample.ltx"
    spawn_path.write_text("[object]\nname = stalker\n", encoding="utf-8")
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(
        '{"profiles": [{"profile_id":"strict-anomaly","display_name":"Strict Anomaly",'
        '"adapter_id":"anomaly","parent_id":"anomaly",'
        '"schema":{"fields":[{"key":"id","required":true,"kind":"integer"}]}}]}',
        encoding="utf-8",
    )

    window = MainWindow()
    window.load_file(spawn_path)
    assert window.load_profile_file(profile_path) == ("strict-anomaly",)

    assert window._profile_selector.currentData() == "strict-anomaly"
    severities = [window._diagnostics.topLevelItem(i).text(0) for i in range(window._diagnostics.topLevelItemCount())]
    assert "Error" in severities
    assert any("Required field 'id'" in window._diagnostics.topLevelItem(i).text(2) for i in range(window._diagnostics.topLevelItemCount()))
    window.close()
    app.processEvents()


def test_edit_and_save_preserves_unknown_lines_bom_and_crlf(tmp_path):
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "source.ltx"
    original = b"\xef\xbb\xbf[object]\r\nname = stalker\r\nfuture_field = keep this\r\n"
    source.write_bytes(original)

    window = MainWindow()
    window.load_file(source)
    assert window._editor.toPlainText() == "[object]\nname = stalker\nfuture_field = keep this\n"

    window._editor.setPlainText("[object]\nname = bandit\nfuture_field = keep this\n")
    assert window._dirty
    assert window._tree.topLevelItem(0).childCount() == 2
    assert window.save_file()

    assert source.read_bytes() == b"\xef\xbb\xbf[object]\r\nname = bandit\r\nfuture_field = keep this\r\n"
    assert not window._dirty
    window.close()
    app.processEvents()


def test_open_and_save_supports_legacy_cp1251_text(tmp_path):
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "legacy.ltx"
    source.write_bytes("[object]\ncaption = сталкер\n".encode("cp1251"))

    window = MainWindow()
    window.load_file(source)
    window._editor.setPlainText("[object]\ncaption = бандит\n")

    assert window.save_file()
    assert source.read_bytes() == "[object]\ncaption = бандит\n".encode("cp1251")
    window.close()
    app.processEvents()


def test_workspace_browser_opens_ltx_and_keeps_workspace_for_compilation(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    nested = workspace / "levels"
    nested.mkdir(parents=True)
    (workspace / "all.ltx").write_text("[spawn]\n", encoding="utf-8")
    level_file = nested / "alife_test.ltx"
    level_file.write_text("[object]\nname = test\n", encoding="utf-8")
    (workspace / "graph.bin").write_bytes(b"sidecar")

    window = MainWindow()
    window._workspace_dir = workspace
    window._refresh_workspace_browser()

    labels = [window._workspace_tree.topLevelItem(i).text(0) for i in range(window._workspace_tree.topLevelItemCount())]
    assert labels == ["all.ltx", "levels/alife_test.ltx"]
    item = window._workspace_tree.topLevelItem(1)
    window._open_workspace_item(item, 0)

    assert window._path == level_file
    assert window._editor.toPlainText() == "[object]\nname = test\n"
    assert window._workspace_dir == workspace
    window.close()
    app.processEvents()


def test_tabs_keep_unsaved_documents_separate_and_search_jumps_to_match(tmp_path):
    app = QApplication.instance() or QApplication([])
    first = tmp_path / "all.ltx"
    second = tmp_path / "alife_test.ltx"
    first.write_text("[spawn]\nname = original\n", encoding="utf-8")
    second.write_text("[object]\nname = stalker\nposition = 0, 1, 2\n", encoding="utf-8")

    window = MainWindow()
    window.load_file(first)
    first_editor = window._editor
    first_editor.setPlainText("[spawn]\nname = edited\n")
    window.load_file(second)
    second_editor = window._editor

    assert window._tabs.count() == 2
    assert window._tab_states[first_editor].dirty
    assert not window._tab_states[second_editor].dirty
    window._tabs.setCurrentWidget(first_editor)
    assert window._editor.toPlainText() == "[spawn]\nname = edited\n"

    window._search_input.setText("position = 0")
    window.search_open_files()
    assert window._search_results.count() == 1
    result = window._search_results.item(0)
    window._open_search_result(result)
    assert window._tabs.currentWidget() is second_editor
    assert second_editor.textCursor().blockNumber() == 2

    window._confirm_unsaved_changes = lambda: True
    window.close()
    app.processEvents()


def test_compile_guard_checks_unsaved_files_in_inactive_workspace_tabs(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    first = workspace / "all.ltx"
    second = workspace / "alife_test.ltx"
    first.write_text("[spawn]\n", encoding="utf-8")
    second.write_text("[object]\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(first)
    first_editor = window._editor
    first_editor.setPlainText("[spawn]\nname = edited\n")
    window.load_file(second)
    assert window._editor is not first_editor
    assert window._dirty is False

    prompts = []
    window._confirm_unsaved_changes = lambda: prompts.append(window._path) or False
    assert not window._confirm_workspace_changes(workspace)
    assert prompts == [first.resolve()]
    assert window._tabs.currentWidget() is first_editor

    window._tab_states[first_editor].dirty = False
    window.close()
    app.processEvents()


def test_compile_output_suggestion_is_next_to_not_inside_workspace(tmp_path):
    workspace = tmp_path / "all_unpacked"
    workspace.mkdir()

    suggested = MainWindow._suggested_compile_output(workspace, level_spawn=False)
    level_suggested = MainWindow._suggested_compile_output(workspace, level_spawn=True)

    assert suggested == tmp_path / "all_roundtrip.spawn"
    assert level_suggested == tmp_path / "level_roundtrip.spawn"
    assert suggested.parent != workspace
