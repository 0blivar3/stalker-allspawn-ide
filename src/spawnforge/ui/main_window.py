"""Desktop shell for editing and validating text/LTX spawn representations."""

import codecs
from collections import Counter
from pathlib import Path
import re

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QSplitter,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
)

from spawnforge.adapters import BUILTIN_ADAPTERS
from spawnforge.core.ltx import parse_ltx
from spawnforge.core.profiles import built_in_profiles
from spawnforge.core.validation import ObjectSchema, validate_document


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.resize(1100, 760)
        self._path: Path | None = None
        self._document = None
        self._profiles = built_in_profiles()
        self._adapters = {adapter.adapter_id: adapter for adapter in BUILTIN_ADAPTERS}
        self._encoding = "utf-8"
        self._has_utf8_bom = False
        self._newline = "\n"
        self._original_text = ""
        self._dirty = False
        self._loading = False

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Sections and fields"])
        self._editor = QPlainTextEdit()
        self._editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._editor.textChanged.connect(self._on_text_changed)
        document_splitter = QSplitter(Qt.Orientation.Horizontal)
        document_splitter.addWidget(self._tree)
        document_splitter.addWidget(self._editor)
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
        self.statusBar().showMessage("Open or create a text/LTX document. Binary all.spawn support is not available yet.")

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

        profile_menu = self.menuBar().addMenu("Profiles")
        load_profile_action = QAction("Load profile JSON…", self)
        load_profile_action.triggered.connect(self.choose_profile_file)
        profile_menu.addAction(load_profile_action)
        save_profiles_action = QAction("Save profiles as JSON…", self)
        save_profiles_action.triggered.connect(self.choose_profiles_save_path)
        profile_menu.addAction(save_profiles_action)
        self._update_window_title()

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
        path = Path(filename)
        if self._path == path and self._dirty:
            return
        if self._dirty and not self._confirm_unsaved_changes():
            return
        try:
            self.load_file(path)
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(self, "Could not open document", str(error))

    def load_file(self, path: Path) -> None:
        raw = path.read_bytes()
        text, encoding, has_bom = self._decode_file(raw)
        self._path = path
        self._encoding = encoding
        self._has_utf8_bom = has_bom
        self._newline = self._detect_newline(text)
        self._loading = True
        self._editor.setPlainText(text)
        self._loading = False
        self._original_text = self._editor.toPlainText()
        self._dirty = False
        self._editor.document().setModified(False)
        self._document = parse_ltx(self._editor.toPlainText())
        self._refresh_document_tree()
        self._refresh_diagnostics()
        self._update_window_title()

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        current_text = self._editor.toPlainText()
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
        self._original_text = self._editor.toPlainText()
        self._dirty = False
        self._editor.document().setModified(False)
        self._update_window_title()
        self.statusBar().showMessage(f"Saved {path}")
        return True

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
        if not self._dirty or self._confirm_unsaved_changes():
            event.accept()
        else:
            event.ignore()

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
