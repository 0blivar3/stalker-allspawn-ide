"""Desktop shell for editing and validating text/LTX spawn representations."""

import codecs
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from PySide6.QtCore import QObject, QRunnable, QSettings, QSignalBlocker, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QColor, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QHBoxLayout,
    QInputDialog,
    QWidget,
)

from spawnforge.adapters import BUILTIN_ADAPTERS
from spawnforge.backends.universal_acdc import BackendError, CompiledSpawn, SpawnWorkspace, UniversalACDCBackend
from spawnforge.core.ltx import max_numeric_id, parse_ltx
from spawnforge.core.project_tools import SectionRow, backup_workspace, compare_workspaces, section_rows
from spawnforge.core.profiles import built_in_profiles
from spawnforge.core.validation import ObjectSchema, validate_document, validate_workspace_ids, validate_workspace_references


class _BackendSignals(QObject):
    succeeded = Signal(object)
    failed = Signal(object)


class _BackendWorker(QRunnable):
    def __init__(self, operation: str, task, context: object) -> None:
        super().__init__()
        self.operation = operation
        self.task = task
        self.context = context
        self.signals = _BackendSignals()

    def run(self) -> None:
        try:
            self.signals.succeeded.emit((self.operation, self.task(), self.context))
        except Exception as error:  # surfaced in the UI thread
            self.signals.failed.emit((self.operation, error, self.context))


@dataclass
class _DocumentState:
    path: Path
    encoding: str
    has_utf8_bom: bool
    newline: str
    original_text: str
    dirty: bool = False


class _LtxHighlighter(QSyntaxHighlighter):
    """Lightweight visual hints for common LTX lines; does not parse semantics."""

    _section_pattern = re.compile(r"^\s*\[[^\]]+\]")
    _key_pattern = re.compile(r"^\s*[^;#\s][^=]*?(?=\s*=)")
    _directive_pattern = re.compile(r"^\s*#[^;]*")

    def __init__(self, document) -> None:
        super().__init__(document)
        self._section_format = QTextCharFormat()
        self._section_format.setForeground(QColor("#66b3ff"))
        self._section_format.setFontWeight(700)
        self._key_format = QTextCharFormat()
        self._key_format.setForeground(QColor("#d7ba7d"))
        self._directive_format = QTextCharFormat()
        self._directive_format.setForeground(QColor("#c586c0"))
        self._comment_format = QTextCharFormat()
        self._comment_format.setForeground(QColor("#6a9955"))

    def highlightBlock(self, text: str) -> None:
        for pattern, text_format in (
            (self._section_pattern, self._section_format),
            (self._key_pattern, self._key_format),
            (self._directive_pattern, self._directive_format),
        ):
            match = pattern.search(text)
            if match:
                self.setFormat(match.start(), match.end() - match.start(), text_format)
        comment_position = text.find(";")
        if comment_position >= 0:
            self.setFormat(comment_position, len(text) - comment_position, self._comment_format)


class MainWindow(QMainWindow):
    _MAX_OBJECT_TABLE_ROWS = 1000
    _MAX_DIAGNOSTIC_ROWS = 500

    def __init__(self) -> None:
        super().__init__()
        self.resize(1100, 760)
        self._path: Path | None = None
        self._workspace_dir: Path | None = None
        self._source_spawn: Path | None = None
        self._document = None
        self._profiles = built_in_profiles()
        self._adapters = {adapter.adapter_id: adapter for adapter in BUILTIN_ADAPTERS}
        self._encoding = "utf-8"
        self._has_utf8_bom = False
        self._newline = "\n"
        self._original_text = ""
        self._dirty = False
        self._loading = False
        self._tab_states: dict[QPlainTextEdit, _DocumentState] = {}
        self._highlighters: dict[QPlainTextEdit, _LtxHighlighter] = {}
        self._workspace_id_index_root: Path | None = None
        self._workspace_id_cache: dict[Path, int | None] = {}
        self._workspace_section_cache: dict[Path, tuple[SectionRow, ...]] = {}
        self._workspace_baseline: dict[Path, str] = {}
        self._workspace_disk_cache: dict[Path, str] = {}
        self._project_profile_root: Path | None = None
        self._navigation_back: list[tuple[Path, int]] = []
        self._navigation_forward: list[tuple[Path, int]] = []
        self._bookmarks: list[tuple[Path, int]] = []
        self._backend_settings = QSettings("SpawnForge", "SpawnForge")
        self._backend_worker: _BackendWorker | None = None
        self._editor_refresh_timer = QTimer(self)
        self._editor_refresh_timer.setSingleShot(True)
        self._editor_refresh_timer.setInterval(300)
        self._editor_refresh_timer.timeout.connect(self._refresh_editor_views)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Sections and fields"])
        self._workspace_tree = QTreeWidget()
        self._workspace_tree.setHeaderLabels(["LTX files"])
        self._workspace_tree.itemActivated.connect(self._open_workspace_item)
        self._workspace_dock = QDockWidget("ACDC Workspace", self)
        self._workspace_dock.setObjectName("workspaceDock")
        self._workspace_dock.setWidget(self._workspace_tree)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self._workspace_dock)
        self._workspace_dock.hide()
        self._objects_dock = QDockWidget("Objects and sections", self)
        self._objects_dock.setObjectName("objectsDock")
        objects_panel = QWidget()
        objects_layout = QVBoxLayout(objects_panel)
        self._object_filter = QLineEdit()
        self._object_filter.setPlaceholderText("Filter by ID, name, section or position")
        self._object_filter.textChanged.connect(self._refresh_object_table)
        objects_layout.addWidget(self._object_filter)
        self._objects_table = QTableWidget(0, 5)
        self._objects_table.setHorizontalHeaderLabels(["ID", "Section", "Name", "Position", "File"])
        self._objects_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._objects_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._objects_table.setAlternatingRowColors(True)
        self._objects_table.horizontalHeader().setStretchLastSection(True)
        self._objects_table.cellDoubleClicked.connect(self._open_object_row)
        objects_layout.addWidget(self._objects_table)
        self._objects_dock.setWidget(objects_panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._objects_dock)
        self._objects_dock.hide()
        self._bookmarks_dock = QDockWidget("Bookmarks", self)
        self._bookmarks_dock.setObjectName("bookmarksDock")
        self._bookmarks_list = QListWidget()
        self._bookmarks_list.itemActivated.connect(self._open_bookmark_item)
        self._bookmarks_dock.setWidget(self._bookmarks_list)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self._bookmarks_dock)
        self._bookmarks_dock.hide()
        self._tabs = QTabWidget()
        self._tabs.setTabsClosable(True)
        self._tabs.tabCloseRequested.connect(self._close_tab)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        document_splitter = QSplitter(Qt.Orientation.Horizontal)
        document_splitter.addWidget(self._tree)
        document_splitter.addWidget(self._tabs)
        document_splitter.setSizes([280, 820])

        self._diagnostics = QTreeWidget()
        self._diagnostics.setHeaderLabels(["Severity", "Location", "Diagnostic"])
        self._diagnostics.setRootIsDecorated(False)
        self._diagnostics.itemActivated.connect(self._select_diagnostic_section)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(document_splitter)
        splitter.addWidget(self._diagnostics)
        splitter.setSizes([560, 200])
        self.setCentralWidget(splitter)
        self._search_dock = QDockWidget("Find in workspace", self)
        self._search_dock.setObjectName("searchDock")
        search_panel = QWidget()
        search_layout = QVBoxLayout(search_panel)
        search_row = QHBoxLayout()
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Text to find in workspace LTX files")
        self._search_input.returnPressed.connect(self.search_workspace)
        search_button = QPushButton("Find")
        search_button.clicked.connect(self.search_workspace)
        search_row.addWidget(self._search_input)
        search_row.addWidget(search_button)
        search_layout.addLayout(search_row)
        replace_row = QHBoxLayout()
        self._replace_input = QLineEdit()
        self._replace_input.setPlaceholderText("Replace with")
        self._replace_button = QPushButton("Replace all…")
        self._replace_button.clicked.connect(self.replace_all_workspace)
        replace_row.addWidget(self._replace_input)
        replace_row.addWidget(self._replace_button)
        search_layout.addLayout(replace_row)
        self._search_results = QListWidget()
        self._search_results.itemActivated.connect(self._open_search_result)
        search_layout.addWidget(self._search_results)
        self._search_dock.setWidget(search_panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self._search_dock)
        self._search_dock.hide()
        self.statusBar().showMessage("Open a text/LTX file or configure Universal ACDC to unpack a binary spawn.")

        toolbar = QToolBar("Project profile", self)
        toolbar.setMovable(False)
        toolbar.addWidget(QLabel(" Game/profile: "))
        self._profile_selector = QComboBox()
        self._refresh_profile_selector()
        self._profile_selector.currentIndexChanged.connect(self._refresh_diagnostics)
        toolbar.addWidget(self._profile_selector)
        self._id_summary = QLabel("Max ID: —")
        self._id_summary.setToolTip(
            "Greatest decimal id = N found in the current LTX document or workspace. "
            "The suggested next ID is max + 1. Duplicate IDs appear in Diagnostics."
        )
        toolbar.addSeparator()
        toolbar.addWidget(self._id_summary)
        self.addToolBar(toolbar)

        file_menu = self.menuBar().addMenu("File")
        open_action = QAction("Open text/LTX…", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self.open_file)
        file_menu.addAction(open_action)
        save_action = QAction("Save", self)
        save_action.setShortcut("Ctrl+S")
        save_action.triggered.connect(self.save_file)
        file_menu.addAction(save_action)
        save_as_action = QAction("Save As…", self)
        save_as_action.setShortcut("Ctrl+Alt+S")
        save_as_action.triggered.connect(self.choose_save_as)
        file_menu.addAction(save_as_action)
        save_all_action = QAction("Save All", self)
        save_all_action.setShortcut("Ctrl+Shift+S")
        save_all_action.triggered.connect(self.save_all_files)
        file_menu.addAction(save_all_action)
        find_action = QAction("Find in workspace…", self)
        find_action.setShortcut("Ctrl+Shift+F")
        find_action.triggered.connect(self.show_search)
        file_menu.addAction(find_action)

        edit_menu = self.menuBar().addMenu("Edit")
        goto_action = QAction("Go to Line…", self)
        goto_action.setShortcut("Ctrl+G")
        goto_action.triggered.connect(self.go_to_line)
        edit_menu.addAction(goto_action)

        object_action = QAction("Add section/object…", self)
        object_action.triggered.connect(self.add_section_template)
        edit_menu.addAction(object_action)

        navigate_menu = self.menuBar().addMenu("Navigate")
        back_action = QAction("Back", self)
        back_action.setShortcut("Alt+Left")
        back_action.triggered.connect(self.navigate_back)
        navigate_menu.addAction(back_action)
        forward_action = QAction("Forward", self)
        forward_action.setShortcut("Alt+Right")
        forward_action.triggered.connect(self.navigate_forward)
        navigate_menu.addAction(forward_action)
        navigate_menu.addSeparator()
        bookmark_action = QAction("Toggle bookmark at line", self)
        bookmark_action.setShortcut("Ctrl+F2")
        bookmark_action.triggered.connect(self.toggle_bookmark)
        navigate_menu.addAction(bookmark_action)
        next_bookmark = QAction("Next bookmark", self)
        next_bookmark.setShortcut("F2")
        next_bookmark.triggered.connect(self.next_bookmark)
        navigate_menu.addAction(next_bookmark)
        navigate_menu.addAction("Show bookmarks", self._bookmarks_dock.show)

        project_menu = self.menuBar().addMenu("Project")
        project_menu.addAction("Configure project paths…", self.configure_project_paths)
        project_menu.addAction("Review workspace changes…", self.review_workspace_changes)
        project_menu.addAction("Show objects and sections", self._objects_dock.show)

        profile_menu = self.menuBar().addMenu("Profiles")
        load_profile_action = QAction("Load profile JSON…", self)
        load_profile_action.triggered.connect(self.choose_profile_file)
        profile_menu.addAction(load_profile_action)
        save_profiles_action = QAction("Save profiles as JSON…", self)
        save_profiles_action.triggered.connect(self.choose_profiles_save_path)
        profile_menu.addAction(save_profiles_action)

        backend_menu = self.menuBar().addMenu("Backend")
        configure_acdc_action = QAction("Configure Universal ACDC…", self)
        configure_acdc_action.triggered.connect(self.configure_acdc)
        backend_menu.addAction(configure_acdc_action)
        unpack_action = QAction("Decompile binary spawn…", self)
        unpack_action.triggered.connect(self.decompile_spawn)
        backend_menu.addAction(unpack_action)
        compile_action = QAction("Compile ACDC workspace…", self)
        compile_action.triggered.connect(self.compile_workspace)
        backend_menu.addAction(compile_action)
        self._update_window_title()

    @property
    def _editor(self) -> QPlainTextEdit | None:
        widget = self._tabs.currentWidget()
        return widget if isinstance(widget, QPlainTextEdit) else None

    def _decode_file(self, data: bytes) -> tuple[str, str, bool]:
        has_bom = data.startswith(codecs.BOM_UTF8)
        try:
            return data.decode("utf-8-sig"), "utf-8", has_bom
        except UnicodeDecodeError:
            # Legacy X-Ray text commonly uses a Windows Cyrillic code page.
            return data.decode("cp1251"), "cp1251", False

    @staticmethod
    def _detect_newline(text: str) -> str:
        line_endings = re.findall(r"\r\n|\r|\n", text)
        return Counter(line_endings).most_common(1)[0][0] if line_endings else "\n"

    def open_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Open spawn text", "", "Text/LTX files (*.ltx *.txt);;All files (*)")
        if not filename:
            return
        try:
            self.load_file(Path(filename))
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(self, "Could not open document", str(error))

    def load_file(self, path: Path, *, preserve_workspace: bool = False) -> None:
        path = path.expanduser().resolve()
        for editor, state in self._tab_states.items():
            if state.path.resolve() == path:
                self._tabs.setCurrentWidget(editor)
                return
        raw = path.read_bytes()
        text, encoding, has_bom = self._decode_file(raw)
        if (
            not preserve_workspace
            and self._workspace_dir is not None
            and not path.resolve().is_relative_to(self._workspace_dir.resolve())
        ):
            self._workspace_dir = None
            self._source_spawn = None
            self._refresh_workspace_browser()
        editor = QPlainTextEdit()
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        editor.textChanged.connect(self._on_text_changed)
        self._highlighters[editor] = _LtxHighlighter(editor.document())
        self._tab_states[editor] = _DocumentState(path, encoding, has_bom, self._detect_newline(text), text)
        self._loading = True
        editor.setPlainText(text)
        self._loading = False
        self._tabs.addTab(editor, path.name)
        self._tabs.setCurrentWidget(editor)
        self._path = path
        self._encoding = encoding
        self._has_utf8_bom = has_bom
        self._newline = self._detect_newline(text)
        self._original_text = text
        self._dirty = False
        editor.document().setModified(False)
        self._document = parse_ltx(text)
        self._refresh_document_tree()
        self._refresh_diagnostics()
        self._refresh_id_summary()
        self._update_window_title()

    def _on_tab_changed(self, index: int) -> None:
        self._editor_refresh_timer.stop()
        if index < 0:
            self._path = None
            self._document = None
            self._dirty = False
            self._tree.clear()
            self._diagnostics.clear()
            self._refresh_id_summary()
            self._update_window_title()
            return
        editor = self._editor
        state = self._tab_states.get(editor)
        if state is None or editor is None:
            return
        self._path = state.path
        self._encoding = state.encoding
        self._has_utf8_bom = state.has_utf8_bom
        self._newline = state.newline
        self._original_text = state.original_text
        self._dirty = state.dirty
        self._document = parse_ltx(editor.toPlainText())
        self._refresh_document_tree()
        self._refresh_diagnostics()
        self._refresh_id_summary()
        self._select_workspace_file()
        self._update_window_title()

    def _close_tab(self, index: int) -> None:
        editor = self._tabs.widget(index)
        state = self._tab_states.get(editor)
        if state and state.dirty:
            self._tabs.setCurrentIndex(index)
            if not self._confirm_unsaved_changes():
                return
        self._tab_states.pop(editor, None)
        self._highlighters.pop(editor, None)
        self._tabs.removeTab(index)
        self._search_results.clear()
        editor.deleteLater()

    def show_search(self) -> None:
        self._search_dock.show()
        self._search_input.setFocus()
        self._search_input.selectAll()

    def _search_paths(self) -> list[Path]:
        paths = {state.path.resolve(): state.path.resolve() for state in self._tab_states.values() if state.path.suffix.lower() == ".ltx"}
        if self._workspace_dir is not None and self._workspace_dir.is_dir():
            for path in self._workspace_dir.rglob("*"):
                if path.is_file() and path.suffix.lower() == ".ltx":
                    paths[path.resolve()] = path.resolve()
        return sorted(paths.values(), key=lambda path: str(path).casefold())

    def _workspace_label(self, path: Path) -> str:
        if self._workspace_dir is not None:
            try:
                return path.relative_to(self._workspace_dir.resolve()).as_posix()
            except ValueError:
                pass
        return path.name

    def search_workspace(self) -> None:
        needle = self._search_input.text()
        self._search_results.clear()
        if not needle:
            return
        open_editors = {state.path.resolve(): editor for editor, state in self._tab_states.items()}
        errors = 0
        for path in self._search_paths():
            editor = open_editors.get(path)
            try:
                text = editor.toPlainText() if editor is not None else self._decode_file(path.read_bytes())[0]
            except (OSError, UnicodeError):
                errors += 1
                continue
            for line_number, line in enumerate(text.splitlines(), start=1):
                if needle.casefold() in line.casefold():
                    result = QListWidgetItem(f"{self._workspace_label(path)}:{line_number}: {line.strip()}")
                    result.setData(Qt.ItemDataRole.UserRole, (str(path), line_number))
                    self._search_results.addItem(result)
        self._search_dock.show()
        suffix = f"; skipped {errors} unreadable file(s)" if errors else ""
        self.statusBar().showMessage(f"Found {self._search_results.count()} match(es) in LTX files{suffix}")

    def replace_all_workspace(self) -> None:
        needle = self._search_input.text()
        replacement = self._replace_input.text()
        if not needle:
            QMessageBox.information(self, "Find and replace", "Enter text to find first.")
            return
        open_editors = {state.path.resolve(): editor for editor, state in self._tab_states.items()}
        replacements: list[tuple[Path, str, int]] = []
        for path in self._search_paths():
            editor = open_editors.get(path)
            try:
                text = editor.toPlainText() if editor is not None else self._decode_file(path.read_bytes())[0]
            except (OSError, UnicodeError):
                continue
            updated, count = re.subn(re.escape(needle), lambda _match: replacement, text, flags=re.IGNORECASE)
            if count:
                replacements.append((path, updated, count))
        total = sum(count for _path, _updated, count in replacements)
        if not total:
            self.statusBar().showMessage("No matches to replace")
            return
        files = "\n".join(self._workspace_label(path) for path, _updated, _count in replacements[:12])
        if len(replacements) > 12:
            files += f"\n…and {len(replacements) - 12} more file(s)"
        answer = QMessageBox.question(
            self,
            "Replace in workspace?",
            f"Replace {total} occurrence(s) in {len(replacements)} file(s)?\n\n{files}\n\n"
            "Changed files will be opened and left unsaved; review them before compiling.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        for path, updated, _count in replacements:
            self.load_file(path, preserve_workspace=True)
            if self._editor is not None:
                self._editor.setPlainText(updated)
        self.search_workspace()
        self.statusBar().showMessage(f"Replaced {total} occurrence(s) in {len(replacements)} file(s); save before compiling")

    def _open_search_result(self, item: QListWidgetItem) -> None:
        filename, line_number = item.data(Qt.ItemDataRole.UserRole)
        self._navigate_to(Path(filename), line_number)

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        editor = self.sender()
        if not isinstance(editor, QPlainTextEdit):
            editor = self._editor
        if editor is None:
            return
        current_text = editor.toPlainText()
        state = self._tab_states.get(editor)
        if state is not None:
            state.dirty = current_text != state.original_text
            index = self._tabs.indexOf(editor)
            self._tabs.setTabText(index, f"{state.path.name}{' *' if state.dirty else ''}")
            if editor is not self._editor:
                return
            self._dirty = state.dirty
        else:
            self._dirty = current_text != self._original_text
        # Keep typing responsive: parsing, rebuilding the section tree, rescanning
        # workspace diagnostics and refreshing the object table happen after a
        # short pause rather than once for every keystroke.
        self._editor_refresh_timer.start()
        self._update_window_title()

    def _refresh_editor_views(self) -> None:
        self._editor_refresh_timer.stop()
        editor = self._editor
        if editor is None:
            return
        self._document = parse_ltx(editor.toPlainText())
        self._refresh_document_tree()
        self._refresh_diagnostics()
        self._refresh_id_summary()
        self._update_window_title()

    def _refresh_document_tree(self) -> None:
        self._tree.clear()
        if self._document is None:
            return
        for section in self._document.sections:
            section_item = QTreeWidgetItem([section.name])
            section_item.setToolTip(0, f"Line {section.line}")
            for entry in section.entries:
                child = QTreeWidgetItem([f"{entry.key} = {entry.value}"])
                child.setToolTip(0, f"Line {entry.line}")
                section_item.addChild(child)
            self._tree.addTopLevelItem(section_item)

    def save_file(self) -> bool:
        if self._path is None:
            return self.choose_save_as()
        return self.save_file_as(self._path)

    def save_all_files(self, root: Path | None = None) -> bool:
        saved = 0
        for editor, state in list(self._tab_states.items()):
            if not state.dirty:
                continue
            if root is not None and not state.path.resolve().is_relative_to(root.resolve()):
                continue
            self._tabs.setCurrentWidget(editor)
            if not self.save_file_as(state.path):
                return False
            saved += 1
        self.statusBar().showMessage(f"Saved {saved} changed file(s)")
        return True

    def go_to_line(self) -> None:
        editor = self._editor
        if editor is None:
            return
        line, accepted = QInputDialog.getInt(
            self,
            "Go to Line",
            "Line number:",
            editor.textCursor().blockNumber() + 1,
            1,
            editor.blockCount(),
        )
        if not accepted:
            return
        current = self._current_location()
        if current is not None and current != (self._path.resolve(), line):
            self._navigation_back.append(current)
            self._navigation_forward.clear()
        block = editor.document().findBlockByNumber(line - 1)
        cursor = editor.textCursor()
        cursor.setPosition(block.position())
        editor.setTextCursor(cursor)
        editor.centerCursor()
        editor.setFocus()

    def choose_save_as(self) -> bool:
        suggested = str(self._path) if self._path else "spawn.ltx"
        filename, _ = QFileDialog.getSaveFileName(self, "Save spawn text", suggested, "Text/LTX files (*.ltx *.txt);;All files (*)")
        if not filename:
            return False
        return self.save_file_as(Path(filename))

    def save_file_as(self, path: Path) -> bool:
        path = path.expanduser().resolve()
        text = self._editor.toPlainText()
        try:
            encoded_text = text.replace("\n", self._newline).encode(self._encoding)
            if self._has_utf8_bom:
                encoded_text = codecs.BOM_UTF8 + encoded_text
            path.write_bytes(encoded_text)
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(self, "Could not save document", str(error))
            return False
        self._path = path
        editor = self._editor
        state = self._tab_states.get(editor)
        if state is not None:
            state.path = path
            state.original_text = text
            state.dirty = False
            state.encoding = self._encoding
            state.has_utf8_bom = self._has_utf8_bom
            state.newline = self._newline
            self._tabs.setTabText(self._tabs.currentIndex(), path.name)
        if self._workspace_dir is not None and path.is_relative_to(self._workspace_dir.resolve()):
            self._workspace_id_cache[path] = max_numeric_id(parse_ltx(text))
            self._workspace_disk_cache[path] = text
            self._workspace_section_cache[path] = section_rows(path, parse_ltx(text))
        if self._workspace_dir is not None and not path.resolve().is_relative_to(self._workspace_dir.resolve()):
            self._workspace_dir = None
            self._source_spawn = None
            self._workspace_id_index_root = None
            self._workspace_id_cache.clear()
            self._refresh_workspace_browser()
        self._original_text = text
        self._dirty = False
        self._editor.document().setModified(False)
        self._update_window_title()
        self.statusBar().showMessage(f"Saved {path}")
        return True

    def _refresh_workspace_browser(self) -> None:
        self._workspace_tree.clear()
        if self._workspace_dir is None or not self._workspace_dir.is_dir():
            self._workspace_dock.hide()
            self._refresh_id_summary()
            return
        paths = sorted(
            (path for path in self._workspace_dir.rglob("*") if path.is_file() and path.suffix.lower() == ".ltx"),
            key=lambda path: path.relative_to(self._workspace_dir).as_posix().casefold(),
        )
        for path in paths:
            item = QTreeWidgetItem([path.relative_to(self._workspace_dir).as_posix()])
            item.setData(0, Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(0, str(path))
            self._workspace_tree.addTopLevelItem(item)
            if self._path and path.resolve() == self._path.resolve():
                self._workspace_tree.setCurrentItem(item)
        self._workspace_dock.setWindowTitle(f"ACDC Workspace — {len(paths)} LTX files")
        self._workspace_dock.show()
        self._objects_dock.show()
        self._refresh_id_summary()

    def _refresh_id_summary(self) -> None:
        root = self._workspace_dir.resolve() if self._workspace_dir is not None and self._workspace_dir.is_dir() else None
        if root != self._workspace_id_index_root:
            self._workspace_id_index_root = root
            if root is not None:
                self._project_profile_root = root
                self._load_project_bookmarks()
            self._workspace_id_cache.clear()
            self._workspace_section_cache.clear()
            self._workspace_baseline.clear()
            self._workspace_disk_cache.clear()
            if root is not None:
                for path in root.rglob("*"):
                    if not path.is_file() or path.suffix.lower() != ".ltx":
                        continue
                    resolved = path.resolve()
                    try:
                        text = self._decode_file(resolved.read_bytes())[0]
                    except (OSError, UnicodeError):
                        continue
                    document = parse_ltx(text)
                    self._workspace_id_cache[resolved] = max_numeric_id(document)
                    self._workspace_section_cache[resolved] = section_rows(resolved, document)
                    self._workspace_baseline[resolved] = text
                    self._workspace_disk_cache[resolved] = text

        values: list[int] = []
        if root is None:
            if self._editor is not None:
                value = max_numeric_id(parse_ltx(self._editor.toPlainText()))
                if value is not None:
                    values.append(value)
        else:
            open_editors = {
                state.path.resolve(): editor
                for editor, state in self._tab_states.items()
                if state.path.resolve().is_relative_to(root)
            }
            values.extend(
                value
                for path, value in self._workspace_id_cache.items()
                if path not in open_editors and value is not None
            )
            values.extend(
                value
                for editor in open_editors.values()
                if (value := max_numeric_id(parse_ltx(editor.toPlainText()))) is not None
            )
        maximum = max(values, default=None)
        self._id_summary.setText("Max ID: —" if maximum is None else f"Max ID: {maximum} · next: {maximum + 1}")
        self._refresh_object_table()

    def _refresh_object_table(self, *_args: object) -> None:
        root = self._workspace_dir.resolve() if self._workspace_dir is not None and self._workspace_dir.is_dir() else None
        rows: list[SectionRow] = []
        if root is None:
            if self._path is not None and self._document is not None:
                rows.extend(section_rows(self._path, self._document))
        else:
            open_editors = {
                state.path.resolve(): editor
                for editor, state in self._tab_states.items()
                if state.path.resolve().is_relative_to(root)
            }
            rows.extend(
                row
                for path, cached in self._workspace_section_cache.items()
                if path not in open_editors
                for row in cached
            )
            for path, editor in open_editors.items():
                rows.extend(section_rows(path, parse_ltx(editor.toPlainText())))

        query = self._object_filter.text().strip().casefold()
        total_rows = len(rows)
        if query:
            rows = [
                row for row in rows
                if query in " ".join((row.object_id, row.section, row.name, row.position, str(row.path))).casefold()
            ]
            total_rows = len(rows)
        rows = rows[: self._MAX_OBJECT_TABLE_ROWS]
        self._objects_table.setSortingEnabled(False)
        self._objects_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = (row.object_id, row.section, row.name, row.position, self._workspace_label(row.path))
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, (str(row.path), row.line))
                self._objects_table.setItem(row_index, column, item)
        self._objects_table.setSortingEnabled(True)
        shown = len(rows)
        count_label = str(total_rows) if shown == total_rows else f"{shown} of {total_rows}"
        self._objects_dock.setWindowTitle(f"Objects and sections — {count_label}")

    def _open_object_row(self, row: int, _column: int) -> None:
        item = self._objects_table.item(row, 0)
        if item is None:
            return
        location = item.data(Qt.ItemDataRole.UserRole)
        if location:
            self._navigate_to(Path(location[0]), location[1])

    def _current_location(self) -> tuple[Path, int] | None:
        editor = self._editor
        if self._path is None or editor is None:
            return None
        return self._path.resolve(), editor.textCursor().blockNumber() + 1

    def _navigate_to(self, path: Path, line: int, *, record_history: bool = True) -> None:
        path = path.resolve()
        current = self._current_location()
        target = (path, max(1, line))
        if record_history and current is not None and current != target:
            self._navigation_back.append(current)
            self._navigation_forward.clear()
        try:
            self.load_file(path, preserve_workspace=True)
        except (OSError, UnicodeError) as error:
            self.statusBar().showMessage(f"Could not open navigation target: {error}")
            return
        editor = self._editor
        if editor is None:
            return
        block = editor.document().findBlockByNumber(min(target[1] - 1, editor.blockCount() - 1))
        cursor = editor.textCursor()
        cursor.setPosition(block.position())
        editor.setTextCursor(cursor)
        editor.centerCursor()
        editor.setFocus()

    def navigate_back(self) -> None:
        if not self._navigation_back:
            return
        current = self._current_location()
        if current is not None:
            self._navigation_forward.append(current)
        path, line = self._navigation_back.pop()
        self._navigate_to(path, line, record_history=False)

    def navigate_forward(self) -> None:
        if not self._navigation_forward:
            return
        current = self._current_location()
        if current is not None:
            self._navigation_back.append(current)
        path, line = self._navigation_forward.pop()
        self._navigate_to(path, line, record_history=False)

    def toggle_bookmark(self) -> None:
        location = self._current_location()
        if location is None:
            return
        if location in self._bookmarks:
            self._bookmarks.remove(location)
        else:
            self._bookmarks.append(location)
        self._backend_settings.setValue(
            self._project_setting_key("bookmarks"),
            json.dumps([[str(path), line] for path, line in self._bookmarks]),
        )
        self._refresh_bookmarks()

    def _load_project_bookmarks(self) -> None:
        raw = self._backend_settings.value(self._project_setting_key("bookmarks"), "[]")
        try:
            values = json.loads(str(raw))
            self._bookmarks = [(Path(path).resolve(), int(line)) for path, line in values]
        except (TypeError, ValueError, json.JSONDecodeError):
            self._bookmarks = []
        self._refresh_bookmarks()

    def _refresh_bookmarks(self) -> None:
        self._bookmarks_list.clear()
        for path, line in self._bookmarks:
            item = QListWidgetItem(f"{self._workspace_label(path)}:{line}")
            item.setData(Qt.ItemDataRole.UserRole, (str(path), line))
            self._bookmarks_list.addItem(item)

    def _open_bookmark_item(self, item: QListWidgetItem) -> None:
        location = item.data(Qt.ItemDataRole.UserRole)
        if location:
            self._navigate_to(Path(location[0]), location[1])

    def next_bookmark(self) -> None:
        if not self._bookmarks:
            return
        current = self._current_location()
        try:
            index = self._bookmarks.index(current) if current is not None else -1
        except ValueError:
            index = -1
        path, line = self._bookmarks[(index + 1) % len(self._bookmarks)]
        self._navigate_to(path, line)

    def add_section_template(self) -> None:
        editor = self._editor
        if editor is None or self._path is None:
            QMessageBox.information(self, "Add section", "Open an LTX file first.")
            return
        section, accepted = QInputDialog.getText(self, "Add LTX section", "Section name:", text="object")
        if not accepted or not section.strip() or any(char in section for char in "[]\r\n"):
            return
        maximum_match = re.search(r"Max ID: (\d+)", self._id_summary.text())
        next_id = int(maximum_match.group(1)) + 1 if maximum_match else 1
        fields, accepted = QInputDialog.getMultiLineText(
            self,
            "New section template",
            "Edit these generic fields to match your game/mod. Remove fields you do not need:",
            f"id = {next_id}\nname = \nposition = 0, 0, 0",
        )
        if not accepted:
            return
        if any(not line.strip() or "=" not in line for line in fields.splitlines()):
            QMessageBox.warning(self, "Invalid fields", "Enter one key = value assignment per line.")
            return
        addition = f"[{section.strip()}]\n{fields.strip()}\n"
        current = editor.toPlainText()
        separator = "\n" if not current or current.endswith("\n") else "\n\n"
        editor.moveCursor(editor.textCursor().MoveOperation.End)
        editor.insertPlainText(f"{separator}{addition}")
        editor.setFocus()

    def _workspace_texts(self, root: Path, *, read_disk: bool = True) -> dict[Path, str]:
        root = root.resolve()
        texts: dict[Path, str] = {}
        if not read_disk and root == self._workspace_id_index_root:
            texts.update(self._workspace_disk_cache)
        else:
            for path in root.rglob("*"):
                if path.is_file() and path.suffix.casefold() == ".ltx":
                    resolved = path.resolve()
                    try:
                        texts[resolved] = self._decode_file(resolved.read_bytes())[0]
                    except (OSError, UnicodeError):
                        continue
        for editor, state in self._tab_states.items():
            resolved = state.path.resolve()
            if resolved.is_relative_to(root.resolve()):
                texts[resolved] = editor.toPlainText()
        return texts

    def review_workspace_changes(self) -> None:
        root = self._workspace_dir
        if root is None or not root.is_dir():
            QMessageBox.information(self, "Workspace changes", "Open or unpack a workspace first.")
            return
        changes = compare_workspaces(self._workspace_baseline, self._workspace_texts(root))
        if not changes:
            QMessageBox.information(self, "Workspace changes", "No section changes since this workspace was opened.")
            return
        counts = {kind: sum(change.kind == kind for change in changes) for kind in ("added", "removed", "changed")}
        details = "\n".join(
            f"{change.kind}: {self._workspace_label(change.path)} — {change.identity}"
            for change in changes[:200]
        )
        if len(changes) > 200:
            details += f"\n… and {len(changes) - 200} more section changes"
        box = QMessageBox(QMessageBox.Icon.Information, "Workspace changes", "", QMessageBox.StandardButton.Ok, self)
        box.setText(
            f"Sections since workspace opened: {counts['added']} added, "
            f"{counts['removed']} removed, {counts['changed']} changed."
        )
        box.setDetailedText(details)
        box.exec()

    def _project_scope(self) -> Path:
        return (self._project_profile_root or self._workspace_dir or (self._path.parent if self._path else Path.home())).resolve()

    def _project_setting_key(self, name: str) -> str:
        digest = hashlib.sha256(str(self._project_scope()).casefold().encode("utf-8")).hexdigest()[:20]
        return f"projects/{digest}/{name}"

    def _remember_project_path(self, name: str, path: Path | None) -> None:
        self._backend_settings.setValue(self._project_setting_key(name), str(path) if path else "")

    def configure_project_paths(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Project paths")
        form = QFormLayout(dialog)
        fields: dict[str, QLineEdit] = {}
        for key, label, is_file in (
            ("workspace", "ACDC workspace", False),
            ("source_spawn", "Original spawn", True),
            ("game_install", "Game install folder", False),
            ("acdc", "Universal ACDC", True),
            ("game_graph", "game.graph folder", False),
            ("mod_configs", "Mod config/configs folder", False),
        ):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit(str(self._backend_settings.value(self._project_setting_key(key), "")))
            browse = QPushButton("Browse…")
            def select_path(_checked=False, *, target=edit, file_path=is_file, field=key):
                if field == "acdc":
                    selected, _ = QFileDialog.getOpenFileName(dialog, "Select Universal ACDC", target.text(), "Universal ACDC (*.exe *.pl);;All files (*)")
                elif file_path:
                    selected, _ = QFileDialog.getOpenFileName(dialog, f"Select {field}", target.text(), "Spawn files (*.spawn);;All files (*)")
                else:
                    selected = QFileDialog.getExistingDirectory(dialog, f"Select {field}", target.text())
                if selected:
                    target.setText(selected)
            browse.clicked.connect(select_path)
            row_layout.addWidget(edit)
            row_layout.addWidget(browse)
            form.addRow(label, row)
            fields[key] = edit
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        workspace = fields["workspace"].text().strip()
        if workspace:
            self._project_profile_root = Path(workspace).expanduser().resolve()
        for key, edit in fields.items():
            self._backend_settings.setValue(self._project_setting_key(key), edit.text().strip())
        acdc = fields["acdc"].text().strip()
        if acdc:
            self._backend_settings.setValue("universal_acdc/executable", acdc)
        source_spawn = fields["source_spawn"].text().strip()
        self._source_spawn = Path(source_spawn).resolve() if source_spawn and Path(source_spawn).is_file() else None
        if workspace and Path(workspace).is_dir():
            new_root = Path(workspace).resolve()
            if self._workspace_dir is None or self._workspace_dir.resolve() != new_root:
                self._workspace_id_index_root = None
            self._workspace_dir = new_root
            self._project_profile_root = new_root
            self._refresh_workspace_browser()
        self.statusBar().showMessage("Project paths saved for this workspace")

    def _select_workspace_file(self) -> None:
        if self._path is None:
            return
        for index in range(self._workspace_tree.topLevelItemCount()):
            item = self._workspace_tree.topLevelItem(index)
            if Path(item.data(0, Qt.ItemDataRole.UserRole)).resolve() == self._path.resolve():
                self._workspace_tree.setCurrentItem(item)
                return

    def _open_workspace_item(self, item: QTreeWidgetItem, _column: int) -> None:
        filename = item.data(0, Qt.ItemDataRole.UserRole)
        if not filename:
            return
        self._navigate_to(Path(filename), 1)

    def _confirm_unsaved_changes(self) -> bool:
        choice = QMessageBox.warning(
            self,
            "Unsaved changes",
            "Save changes before continuing?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if choice == QMessageBox.StandardButton.Save:
            return self.save_file()
        return choice == QMessageBox.StandardButton.Discard

    def closeEvent(self, event) -> None:
        if self._backend_worker is not None:
            QMessageBox.information(self, "Universal ACDC is running", "Wait for the current conversion to finish before closing SpawnForge.")
            event.ignore()
        else:
            dirty_indices = [index for index in range(self._tabs.count()) if self._tab_states[self._tabs.widget(index)].dirty]
            for index in dirty_indices:
                self._tabs.setCurrentIndex(index)
                if not self._confirm_unsaved_changes():
                    event.ignore()
                    return
            event.accept()

    def _update_window_title(self) -> None:
        document_name = self._path.name if self._path else "Untitled"
        marker = " *" if self._dirty else ""
        self.setWindowTitle(f"SpawnForge — {document_name}{marker}")

    def _selected_schema(self) -> ObjectSchema:
        profile_id = self._profile_selector.currentData()
        profile = self._profiles.resolve(profile_id)
        if profile.schema.fields or profile.schema.identity_field or profile.schema.reference_fields:
            return profile.schema
        adapter = self._adapters.get(profile.adapter_id)
        return adapter.object_schema if adapter else ObjectSchema()

    def _refresh_profile_selector(self, select_profile_id: str | None = None) -> None:
        blocker = QSignalBlocker(self._profile_selector)
        self._profile_selector.clear()
        for profile in self._profiles.profiles:
            adapter = self._adapters.get(profile.adapter_id)
            display_name = adapter.display_name if adapter and profile.profile_id == profile.adapter_id else profile.display_name
            self._profile_selector.addItem(display_name, profile.profile_id)
        if select_profile_id is not None:
            index = self._profile_selector.findData(select_profile_id)
            if index >= 0:
                self._profile_selector.setCurrentIndex(index)
        del blocker

    def choose_profile_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Load SpawnForge profiles", "", "JSON files (*.json)")
        if not filename:
            return
        try:
            self.load_profile_file(Path(filename))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Could not load profiles", str(error))

    def load_profile_file(self, path: Path) -> tuple[str, ...]:
        profile_ids = self._profiles.load_json(path)
        self._refresh_profile_selector(profile_ids[-1] if profile_ids else None)
        self._refresh_diagnostics()
        self.statusBar().showMessage(f"Loaded {len(profile_ids)} profile(s) from {path}")
        return profile_ids

    def choose_profiles_save_path(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Save SpawnForge profiles", "spawnforge-profiles.json", "JSON files (*.json)")
        if not filename:
            return
        try:
            self._profiles.save_json(Path(filename))
            self.statusBar().showMessage(f"Saved profiles to {filename}")
        except OSError as error:
            QMessageBox.warning(self, "Could not save profiles", str(error))

    def _refresh_diagnostics(self, *_args: object) -> None:
        if self._document is None:
            return
        schema = self._selected_schema()
        issues = list(validate_document(self._document, schema))
        if self._workspace_dir is not None and self._workspace_dir.is_dir():
            reference_documents = [
                (str(path), parse_ltx(text))
                for path, text in self._workspace_texts(self._workspace_dir, read_disk=False).items()
            ]
        else:
            reference_documents = [(str(self._path) if self._path else "current file", self._document)]
        if schema.identity_field and schema.identity_field.casefold() == "id":
            issues = [issue for issue in issues if issue.code != "duplicate-identity"]
        issues.extend(validate_workspace_ids(reference_documents))
        if schema.identity_field and schema.reference_fields:
            issues.extend(validate_workspace_references(reference_documents, schema))
        self._diagnostics.clear()
        if not issues:
            self._diagnostics.addTopLevelItem(QTreeWidgetItem(["OK", "—", "No structural issues found for this profile."]))
        visible_issues = issues[: self._MAX_DIAGNOSTIC_ROWS]
        for issue in visible_issues:
            severity = "Error" if issue.severity == "error" else "Warning"
            file_prefix = f"{self._workspace_label(Path(issue.file_path))} · " if issue.file_path else ""
            location = f"{file_prefix}Line {issue.line} · [{issue.section}]" if issue.section else f"{file_prefix}Line {issue.line}"
            item = QTreeWidgetItem([severity, location, issue.message])
            item.setData(
                0,
                Qt.ItemDataRole.UserRole,
                (issue.section, issue.file_path, issue.line) if issue.file_path else issue.section,
            )
            self._diagnostics.addTopLevelItem(item)
        if len(issues) > len(visible_issues):
            remaining = len(issues) - len(visible_issues)
            self._diagnostics.addTopLevelItem(QTreeWidgetItem([
                "Info", "—", f"Showing first {len(visible_issues)} diagnostics; {remaining} more were omitted to keep the editor responsive. The status bar still shows the full warning and error totals."
            ]))
        errors = sum(issue.severity == "error" for issue in issues)
        warnings = len(issues) - errors
        profile_name = self._profile_selector.currentText()
        state = "Unsaved changes · " if self._dirty else ""
        self.statusBar().showMessage(f"{state}{self._path or 'Untitled'} · {profile_name} · {errors} errors, {warnings} warnings")

    def _select_diagnostic_section(self, item: QTreeWidgetItem, _column: int) -> None:
        location = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(location, tuple):
            section_name, file_path, line = location
            self._navigate_to(Path(file_path), line)
        else:
            section_name = location
        if not section_name:
            return
        for index in range(self._tree.topLevelItemCount()):
            section_item = self._tree.topLevelItem(index)
            if section_item.text(0) == section_name:
                section_item.setExpanded(True)
                self._tree.setCurrentItem(section_item)
                break

    def configure_acdc(self) -> None:
        current = str(self._backend_settings.value("universal_acdc/executable", ""))
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Select Universal ACDC",
            current,
            "Universal ACDC (*.exe *.pl);;All files (*)",
        )
        if not filename:
            return
        self._backend_settings.setValue("universal_acdc/executable", filename)
        self._remember_project_path("acdc", Path(filename))
        self.statusBar().showMessage(f"Universal ACDC configured: {filename}")

    def _acdc_backend(self) -> UniversalACDCBackend:
        configured = str(self._backend_settings.value(self._project_setting_key("acdc"), ""))
        executable = configured if configured and Path(configured).exists() else self._backend_settings.value("universal_acdc/executable", "")
        if not executable:
            raise BackendError("Configure the Universal ACDC executable first from Backend → Configure Universal ACDC…")
        return UniversalACDCBackend(Path(executable))

    def _ask_optional_directory(self, title: str, prompt: str, start: Path | None = None) -> Path | None | bool:
        answer = QMessageBox.question(
            self,
            title,
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.No:
            return None
        folder = QFileDialog.getExistingDirectory(self, title, str(start or ""))
        return Path(folder) if folder else False

    def decompile_spawn(self) -> None:
        if self._backend_worker is not None:
            return
        if self._dirty and not self._confirm_unsaved_changes():
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Select binary spawn", "", "Spawn files (*.spawn);;All files (*)")
        if not filename:
            return
        source = Path(filename).resolve()
        suggested = str(source.parent / f"{source.stem}_unpacked")
        output, _ = QFileDialog.getSaveFileName(self, "Choose a new workspace folder", suggested, "Folder name (*)")
        if not output:
            return

        self._project_profile_root = Path(output).resolve()
        self._remember_project_path("workspace", Path(output).resolve())
        self._remember_project_path("source_spawn", source)
        try:
            backend = self._acdc_backend()
        except BackendError as error:
            QMessageBox.warning(self, "Universal ACDC", str(error))
            return
        saved_graph = str(self._backend_settings.value(self._project_setting_key("game_graph"), ""))
        graph_dir = self._ask_optional_directory(
            "Game graph",
            "Does this spawn require an external game.graph directory? Choose Yes to locate it.",
            Path(saved_graph) if saved_graph else source.parent,
        )
        if graph_dir is False:
            return
        if isinstance(graph_dir, Path):
            self._remember_project_path("game_graph", graph_dir)
        saved_configs = str(self._backend_settings.value(self._project_setting_key("mod_configs"), ""))
        scan_dir = self._ask_optional_directory(
            "Mod configs",
            "Should ACDC scan this mod's config/configs folder for custom sections?",
            Path(saved_configs) if saved_configs else source.parent,
        )
        if scan_dir is False:
            return
        if isinstance(scan_dir, Path):
            self._remember_project_path("mod_configs", scan_dir)
        level_spawn = source.name.lower().startswith("level.")
        context = (Path(output).resolve(), source)
        self._start_backend_operation(
            "unpack",
            lambda: backend.unpack_binary(source, context[0], graph_dir=graph_dir, scan_dir=scan_dir, level_spawn=level_spawn),
            context,
        )

    def compile_workspace(self) -> None:
        if self._backend_worker is not None:
            return
        start = self._workspace_dir or (self._path.parent if self._path else Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Select unpacked ACDC workspace", str(start))
        if not folder:
            return
        source_dir = Path(folder).resolve()
        self._project_profile_root = source_dir
        self._remember_project_path("workspace", source_dir)
        current_root = self._workspace_dir.resolve() if self._workspace_dir is not None else None
        if current_root != source_dir:
            self._workspace_dir = source_dir
            self._workspace_id_index_root = None
        saved_source = str(self._backend_settings.value(self._project_setting_key("source_spawn"), ""))
        self._source_spawn = Path(saved_source).resolve() if saved_source and Path(saved_source).is_file() else None
        try:
            backend = self._acdc_backend()
        except BackendError as error:
            QMessageBox.warning(self, "Universal ACDC", str(error))
            return
        self._refresh_workspace_browser()
        level_spawn = (source_dir / "level_spawn.ltx").is_file() and not (source_dir / "all.ltx").exists()
        self.review_workspace_changes()
        if not self._confirm_workspace_changes(source_dir):
            return
        suggested = str(self._suggested_compile_output(source_dir, level_spawn))
        filename, _ = QFileDialog.getSaveFileName(self, "Choose compiled spawn output", suggested, "Spawn files (*.spawn);;All files (*)")
        if not filename:
            return
        output = Path(filename).resolve()
        if self._source_spawn and output == self._source_spawn.resolve():
            QMessageBox.warning(self, "Choose another output", "The compiled output cannot replace the original spawn file.")
            return
        if output.exists():
            answer = QMessageBox.question(
                self,
                "Replace existing file?",
                f"Replace {output.name} after compilation succeeds?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        saved_configs = str(self._backend_settings.value(self._project_setting_key("mod_configs"), ""))
        scan_dir = self._ask_optional_directory(
            "Mod configs",
            "Should ACDC scan a mod config/configs folder for custom sections while compiling?",
            Path(saved_configs) if saved_configs else source_dir,
        )
        if scan_dir is False:
            return
        if isinstance(scan_dir, Path):
            self._remember_project_path("mod_configs", scan_dir)
        try:
            backup = backup_workspace(source_dir, self._source_spawn, output)
        except OSError as error:
            QMessageBox.warning(self, "Backup failed", f"Compilation cancelled because the backup could not be created:\n{error}")
            return
        self.statusBar().showMessage(f"Workspace backup saved to {backup}")
        self._start_backend_operation(
            "compile",
            lambda: backend.compile_workspace(source_dir, output, scan_dir=scan_dir, level_spawn=level_spawn),
            {"output": output, "backup": backup, "workspace": source_dir},
        )

    def _start_backend_operation(self, operation: str, task, context: object) -> None:
        worker = _BackendWorker(operation, task, context)
        worker.signals.succeeded.connect(self._backend_operation_succeeded)
        worker.signals.failed.connect(self._backend_operation_failed)
        self._backend_worker = worker
        if self._editor is not None:
            self._editor.setReadOnly(True)
        self.statusBar().showMessage(f"Universal ACDC is running: {operation}…")
        QThreadPool.globalInstance().start(worker)

    def _confirm_workspace_changes(self, root: Path) -> bool:
        dirty = [
            state.path
            for state in self._tab_states.values()
            if state.dirty and state.path.resolve().is_relative_to(root.resolve())
        ]
        if not dirty:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Save workspace changes")
        box.setText(f"Save {len(dirty)} changed file(s) before compiling?")
        box.setInformativeText("Compilation uses the files on disk. Save the changed tabs first to include your edits.")
        box.setDetailedText("\n".join(str(path) for path in dirty))
        save_button = box.addButton("Save all", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is not save_button:
            return False
        return self.save_all_files(root)

    @staticmethod
    def _suggested_compile_output(source_dir: Path, level_spawn: bool) -> Path:
        filename = "level_roundtrip.spawn" if level_spawn else "all_roundtrip.spawn"
        return source_dir.parent / filename

    def _backend_operation_succeeded(self, payload: object) -> None:
        operation, result, context = payload
        self._backend_worker = None
        if self._editor is not None:
            self._editor.setReadOnly(False)
        if operation == "unpack" and isinstance(result, SpawnWorkspace):
            output_dir, source_spawn = context
            self._workspace_dir = result.root
            self._source_spawn = source_spawn
            self.load_file(result.entry_file)
            self._workspace_dir = result.root
            self._refresh_workspace_browser()
            self._show_backend_success("Spawn unpacked", f"Workspace created at:\n{result.root}", result.report)
        elif operation == "compile" and isinstance(result, CompiledSpawn):
            self.statusBar().showMessage(f"Compiled spawn saved to {result.path}")
            backup = context.get("backup") if isinstance(context, dict) else None
            message = f"Compiled spawn saved to:\n{result.path}"
            if backup is not None:
                message += f"\n\nBackup archive:\n{backup}"
            if isinstance(context, dict) and isinstance(context.get("workspace"), Path):
                root = context["workspace"]
                changes = compare_workspaces(self._workspace_baseline, self._workspace_texts(root))
                counts = {kind: sum(change.kind == kind for change in changes) for kind in ("added", "removed", "changed")}
                message += (
                    f"\n\nWorkspace changes compiled: {counts['added']} added, "
                    f"{counts['removed']} removed, {counts['changed']} changed sections."
                )
            self._show_backend_success("Spawn compiled", message, result.report)

    def _show_backend_success(self, title: str, message: str, report) -> None:
        details = []
        if report.stdout.strip():
            details.append(f"ACDC output:\n{report.stdout.strip()}")
        if report.stderr.strip():
            details.append(f"ACDC messages:\n{report.stderr.strip()}")
        box = QMessageBox(QMessageBox.Icon.Information, title, message, QMessageBox.StandardButton.Ok, self)
        if details:
            box.setDetailedText("\n\n".join(details))
        box.exec()

    def _backend_operation_failed(self, payload: object) -> None:
        operation, error, _context = payload
        self._backend_worker = None
        if self._editor is not None:
            self._editor.setReadOnly(False)
        self.statusBar().showMessage(f"Universal ACDC {operation} failed")
        QMessageBox.critical(self, "Universal ACDC failed", str(error))
