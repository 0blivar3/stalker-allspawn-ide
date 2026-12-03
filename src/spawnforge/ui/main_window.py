"""Desktop shell for editing and validating text/LTX spawn representations."""

import codecs
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re

from PySide6.QtCore import QObject, QRunnable, QSettings, QSignalBlocker, QThreadPool, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QFileDialog,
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
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QHBoxLayout,
    QWidget,
)

from spawnforge.adapters import BUILTIN_ADAPTERS
from spawnforge.backends.universal_acdc import BackendError, CompiledSpawn, SpawnWorkspace, UniversalACDCBackend
from spawnforge.core.ltx import parse_ltx
from spawnforge.core.profiles import built_in_profiles
from spawnforge.core.validation import ObjectSchema, validate_document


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


class MainWindow(QMainWindow):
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
        self._backend_settings = QSettings("SpawnForge", "SpawnForge")
        self._backend_worker: _BackendWorker | None = None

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
        self._search_dock = QDockWidget("Find in open files", self)
        self._search_dock.setObjectName("searchDock")
        search_panel = QWidget()
        search_layout = QVBoxLayout(search_panel)
        search_row = QHBoxLayout()
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Text to find")
        self._search_input.returnPressed.connect(self.search_open_files)
        search_button = QPushButton("Find")
        search_button.clicked.connect(self.search_open_files)
        search_row.addWidget(self._search_input)
        search_row.addWidget(search_button)
        search_layout.addLayout(search_row)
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
        save_as_action.setShortcut("Ctrl+Shift+S")
        save_as_action.triggered.connect(self.choose_save_as)
        file_menu.addAction(save_as_action)
        find_action = QAction("Find in open files…", self)
        find_action.setShortcut("Ctrl+Shift+F")
        find_action.triggered.connect(self.show_search)
        file_menu.addAction(find_action)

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

    def load_file(self, path: Path) -> None:
        path = path.expanduser().resolve()
        for editor, state in self._tab_states.items():
            if state.path.resolve() == path:
                self._tabs.setCurrentWidget(editor)
                return
        raw = path.read_bytes()
        text, encoding, has_bom = self._decode_file(raw)
        if self._workspace_dir is not None and not path.resolve().is_relative_to(self._workspace_dir.resolve()):
            self._workspace_dir = None
            self._source_spawn = None
            self._refresh_workspace_browser()
        editor = QPlainTextEdit()
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        editor.textChanged.connect(self._on_text_changed)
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
        self._update_window_title()

    def _on_tab_changed(self, index: int) -> None:
        if index < 0:
            self._path = None
            self._document = None
            self._dirty = False
            self._tree.clear()
            self._diagnostics.clear()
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
        self._tabs.removeTab(index)
        self._search_results.clear()
        editor.deleteLater()

    def show_search(self) -> None:
        self._search_dock.show()
        self._search_input.setFocus()
        self._search_input.selectAll()

    def search_open_files(self) -> None:
        needle = self._search_input.text()
        self._search_results.clear()
        if not needle:
            return
        for index in range(self._tabs.count()):
            editor = self._tabs.widget(index)
            state = self._tab_states[editor]
            for line_number, line in enumerate(editor.toPlainText().splitlines(), start=1):
                if needle.casefold() in line.casefold():
                    result = QListWidgetItem(f"{state.path.name}:{line_number}: {line.strip()}")
                    result.setData(Qt.ItemDataRole.UserRole, (editor, line_number))
                    self._search_results.addItem(result)
        self._search_dock.show()
        self.statusBar().showMessage(f"Found {self._search_results.count()} match(es) in open files")

    def _open_search_result(self, item: QListWidgetItem) -> None:
        editor, line_number = item.data(Qt.ItemDataRole.UserRole)
        self._tabs.setCurrentWidget(editor)
        cursor = editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.Start)
        for _ in range(line_number - 1):
            cursor.movePosition(cursor.MoveOperation.Down)
        editor.setTextCursor(cursor)
        editor.setFocus()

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
        self._document = parse_ltx(current_text)
        self._refresh_document_tree()
        self._refresh_diagnostics()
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
        if self._workspace_dir is not None and not path.resolve().is_relative_to(self._workspace_dir.resolve()):
            self._workspace_dir = None
            self._source_spawn = None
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
        try:
            self.load_file(Path(filename))
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(self, "Could not open workspace file", str(error))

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
        if profile.schema.fields or profile.schema.identity_field:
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
        issues = validate_document(self._document, self._selected_schema())
        self._diagnostics.clear()
        if not issues:
            self._diagnostics.addTopLevelItem(QTreeWidgetItem(["OK", "—", "No structural issues found for this profile."]))
        for issue in issues:
            severity = "Error" if issue.severity == "error" else "Warning"
            location = f"Line {issue.line} · [{issue.section}]" if issue.section else f"Line {issue.line}"
            item = QTreeWidgetItem([severity, location, issue.message])
            item.setData(0, Qt.ItemDataRole.UserRole, issue.section)
            self._diagnostics.addTopLevelItem(item)
        errors = sum(issue.severity == "error" for issue in issues)
        warnings = len(issues) - errors
        profile_name = self._profile_selector.currentText()
        state = "Unsaved changes · " if self._dirty else ""
        self.statusBar().showMessage(f"{state}{self._path or 'Untitled'} · {profile_name} · {errors} errors, {warnings} warnings")

    def _select_diagnostic_section(self, item: QTreeWidgetItem, _column: int) -> None:
        section_name = item.data(0, Qt.ItemDataRole.UserRole)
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
        self.statusBar().showMessage(f"Universal ACDC configured: {filename}")

    def _acdc_backend(self) -> UniversalACDCBackend:
        executable = self._backend_settings.value("universal_acdc/executable", "")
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
        try:
            backend = self._acdc_backend()
        except BackendError as error:
            QMessageBox.warning(self, "Universal ACDC", str(error))
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Select binary spawn", "", "Spawn files (*.spawn);;All files (*)")
        if not filename:
            return
        source = Path(filename).resolve()
        suggested = str(source.parent / f"{source.stem}_unpacked")
        output, _ = QFileDialog.getSaveFileName(self, "Choose a new workspace folder", suggested, "Folder name (*)")
        if not output:
            return

        graph_dir = self._ask_optional_directory(
            "Game graph",
            "Does this spawn require an external game.graph directory? Choose Yes to locate it.",
            source.parent,
        )
        if graph_dir is False:
            return
        scan_dir = self._ask_optional_directory(
            "Mod configs",
            "Should ACDC scan this mod's config/configs folder for custom sections?",
            source.parent,
        )
        if scan_dir is False:
            return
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
        try:
            backend = self._acdc_backend()
        except BackendError as error:
            QMessageBox.warning(self, "Universal ACDC", str(error))
            return
        start = self._workspace_dir or (self._path.parent if self._path else Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Select unpacked ACDC workspace", str(start))
        if not folder:
            return
        source_dir = Path(folder).resolve()
        level_spawn = (source_dir / "level_spawn.ltx").is_file() and not (source_dir / "all.ltx").exists()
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
        scan_dir = self._ask_optional_directory(
            "Mod configs",
            "Should ACDC scan a mod config/configs folder for custom sections while compiling?",
            source_dir,
        )
        if scan_dir is False:
            return
        self._start_backend_operation(
            "compile",
            lambda: backend.compile_workspace(source_dir, output, scan_dir=scan_dir, level_spawn=level_spawn),
            output,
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
        for index in range(self._tabs.count()):
            editor = self._tabs.widget(index)
            state = self._tab_states[editor]
            if state.dirty and state.path.resolve().is_relative_to(root):
                self._tabs.setCurrentWidget(editor)
                if not self._confirm_unsaved_changes():
                    return False
        return True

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
            QMessageBox.information(self, "Spawn unpacked", f"Workspace created at:\n{result.root}")
        elif operation == "compile" and isinstance(result, CompiledSpawn):
            self.statusBar().showMessage(f"Compiled spawn saved to {result.path}")
            QMessageBox.information(self, "Spawn compiled", f"Compiled spawn saved to:\n{result.path}")

    def _backend_operation_failed(self, payload: object) -> None:
        operation, error, _context = payload
        self._backend_worker = None
        if self._editor is not None:
            self._editor.setReadOnly(False)
        self.statusBar().showMessage(f"Universal ACDC {operation} failed")
        QMessageBox.critical(self, "Universal ACDC failed", str(error))
