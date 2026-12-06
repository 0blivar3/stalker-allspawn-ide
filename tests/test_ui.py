import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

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
    assert window._editor_refresh_timer.isActive()
    window._refresh_editor_views()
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
    window.search_workspace()
    assert window._search_results.count() == 1
    result = window._search_results.item(0)
    window._open_search_result(result)
    assert window._tabs.currentWidget() is second_editor
    assert second_editor.textCursor().blockNumber() == 2

    window._confirm_unsaved_changes = lambda: True
    window.close()
    app.processEvents()


def test_compile_guard_offers_save_all_for_unsaved_workspace_tabs(tmp_path, monkeypatch):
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

    dialogs = []

    def cancel_dialog(box):
        dialogs.append(box)
        next(button for button in box.buttons() if button.text() == "Cancel").click()

    monkeypatch.setattr(QMessageBox, "exec", cancel_dialog)
    assert not window._confirm_workspace_changes(workspace)
    assert "1 changed file(s)" in dialogs[-1].text()
    assert str(first.resolve()) in dialogs[-1].detailedText()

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


def test_workspace_search_includes_closed_files_and_unsaved_tab_text(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    opened = workspace / "all.ltx"
    unopened = workspace / "alife_test.ltx"
    opened.write_text("[spawn]\nname = original\n", encoding="utf-8")
    unopened.write_text("[object]\ncaption = Needle here\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(opened)
    window._editor.setPlainText("[spawn]\ncustom = Needle in unsaved text\n")
    window._search_input.setText("needle")
    window.search_workspace()

    assert window._search_results.count() == 2
    labels = [window._search_results.item(i).text() for i in range(window._search_results.count())]
    assert any("all.ltx:2" in label for label in labels)
    assert any("alife_test.ltx:2" in label for label in labels)
    window._tab_states[window._editor].dirty = False
    window.close()
    app.processEvents()


def test_replace_all_opens_changed_files_and_save_all_writes_them(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    opened = workspace / "all.ltx"
    unopened = workspace / "alife_test.ltx"
    opened.write_text("[spawn]\nname = stalker\n", encoding="utf-8")
    unopened.write_text("[object]\ncaption = stalker\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(opened)
    window._search_input.setText("stalker")
    window._replace_input.setText("bandit")
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)

    window.replace_all_workspace()

    assert window._tabs.count() == 2
    assert all(state.dirty for state in window._tab_states.values())
    assert "stalker" in opened.read_text(encoding="utf-8")
    assert "stalker" in unopened.read_text(encoding="utf-8")
    assert window.save_all_files(workspace)
    assert "bandit" in opened.read_text(encoding="utf-8")
    assert "bandit" in unopened.read_text(encoding="utf-8")
    window.close()
    app.processEvents()


def test_ltx_highlighting_and_go_to_line_are_available(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "sample.ltx"
    path.write_text("[object]\nname = stalker\nposition = 0, 1, 2\n", encoding="utf-8")
    window = MainWindow()
    window.load_file(path)

    assert window._editor in window._highlighters
    monkeypatch.setattr(QInputDialog, "getInt", lambda *_args, **_kwargs: (3, True))
    window.go_to_line()
    assert window._editor.textCursor().blockNumber() == 2
    window.close()
    app.processEvents()


def test_id_summary_uses_closed_workspace_files_and_unsaved_edits(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    opened = workspace / "all.ltx"
    unopened = workspace / "alife_test.ltx"
    opened.write_text("[object]\nid = 120\n", encoding="utf-8")
    unopened.write_text("[object]\nid = 260\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(opened)
    assert window._id_summary.text() == "Max ID: 260 · next: 261"

    window._editor.setPlainText("[object]\nid = 300\n")
    assert window._editor_refresh_timer.isActive()
    window._refresh_editor_views()
    assert window._id_summary.text() == "Max ID: 300 · next: 301"
    window._tab_states[window._editor].dirty = False
    window.close()
    app.processEvents()


def test_objects_table_filters_and_opens_selected_section(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    entry = workspace / "all.ltx"
    nested = workspace / "alife_test.ltx"
    entry.write_text("[spawn]\nid = 20\nname = stalker\n", encoding="utf-8")
    nested.write_text("[object]\nid = 80\nname = bandit\nposition = 1, 2, 3\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(entry)
    assert window._objects_table.rowCount() == 2
    window._object_filter.setText("bandit")
    assert window._objects_table.rowCount() == 1
    window._open_object_row(0, 0)
    assert window._path == nested.resolve()
    assert window._editor.textCursor().blockNumber() == 0
    window._tab_states[window._editor].dirty = False
    window.close()
    app.processEvents()


def test_add_section_template_uses_workspace_next_id(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    current = workspace / "all.ltx"
    other = workspace / "other.ltx"
    current.write_text("[object]\nid = 10\n", encoding="utf-8")
    other.write_text("[object]\nid = 450\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(current)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("object", True))
    captured = []
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *args, **_kwargs: (captured.append(args[3]) or args[3], True))

    window.add_section_template()

    assert "id = 451" in captured[0]
    assert "[object]\nid = 451" in window._editor.toPlainText()
    window._tab_states[window._editor].dirty = False
    window.close()
    app.processEvents()


def test_workspace_change_review_lists_changed_sections(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    entry = workspace / "all.ltx"
    entry.write_text("[object]\nid = 10\nname = old\n", encoding="utf-8")
    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(entry)
    window._editor.setPlainText("[object]\nid = 10\nname = new\n[object]\nid = 11\n")

    dialogs = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: dialogs.append(box))
    window.review_workspace_changes()

    assert "1 added" in dialogs[0].text()
    assert "1 changed" in dialogs[0].text()
    assert "id 10" in dialogs[0].detailedText()
    window._tab_states[window._editor].dirty = False
    window.close()
    app.processEvents()


def test_bookmarks_and_navigation_history_move_between_files(tmp_path):
    app = QApplication.instance() or QApplication([])
    first = tmp_path / "first.ltx"
    second = tmp_path / "second.ltx"
    first.write_text("[one]\nline = 1\n", encoding="utf-8")
    second.write_text("[two]\nline = 2\n", encoding="utf-8")
    window = MainWindow()
    window.load_file(first)
    window._editor.setTextCursor(window._editor.textCursor())
    window.toggle_bookmark()
    window._navigate_to(second, 2)
    window.navigate_back()
    assert window._path == first.resolve()
    assert window._editor.textCursor().blockNumber() == 0
    window.next_bookmark()
    assert window._path == first.resolve()
    window.close()
    app.processEvents()


def test_project_paths_are_scoped_to_workspace(tmp_path):
    app = QApplication.instance() or QApplication([])
    first = tmp_path / "one"
    second = tmp_path / "two"
    first.mkdir()
    second.mkdir()
    window = MainWindow()
    window._project_profile_root = first
    first_key = window._project_setting_key("game_graph")
    window._project_profile_root = second
    second_key = window._project_setting_key("game_graph")
    assert first_key != second_key


def test_profile_reference_warning_can_jump_to_source_file(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    entry = workspace / "all.ltx"
    target = workspace / "alife_test.ltx"
    entry.write_text("[target]\nid = 10\n", encoding="utf-8")
    target.write_text("[object]\nid = 20\ntarget_id = 999\n", encoding="utf-8")
    profile = tmp_path / "profile.json"
    profile.write_text(
        '{"profiles":[{"profile_id":"refs","display_name":"References",'
        '"adapter_id":"custom-xray","schema":{"identity_field":"id",'
        '"reference_fields":["target_id"]}}]}',
        encoding="utf-8",
    )

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(entry)
    window.load_profile_file(profile)
    rows = [window._diagnostics.topLevelItem(i) for i in range(window._diagnostics.topLevelItemCount())]
    issue = next(item for item in rows if "missing 'id' value '999'" in item.text(2))
    window._select_diagnostic_section(issue, 0)
    assert window._path == target.resolve()
    assert window._editor.textCursor().blockNumber() == 2
    window.close()
    app.processEvents()


def test_duplicate_workspace_ids_warn_and_jump_to_other_file(tmp_path):
    app = QApplication.instance() or QApplication([])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    entry = workspace / "all.ltx"
    duplicate = workspace / "alife_test.ltx"
    entry.write_text("[target]\nid = 700\n", encoding="utf-8")
    duplicate.write_text("[object]\nid = 700\n", encoding="utf-8")

    window = MainWindow()
    window._workspace_dir = workspace
    window.load_file(entry)
    # The diagnostic model stores its navigation target as a path/section/line tuple.
    issues = [
        window._diagnostics.topLevelItem(i)
        for i in range(window._diagnostics.topLevelItemCount())
        if isinstance(window._diagnostics.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole), tuple)
        and window._diagnostics.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)[1] == str(duplicate.resolve())
    ]
    assert len(issues) == 1
    assert "700" in issues[0].text(2)

    window._select_diagnostic_section(issues[0], 0)
    assert window._path == duplicate.resolve()
    assert window._editor.textCursor().blockNumber() == 1
    window.close()
    app.processEvents()
