"""Minimal desktop shell for inspecting imported text/LTX documents."""

from pathlib import Path

from PySide6.QtGui import QAction
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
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
        self.setWindowTitle("SpawnForge")
        self.resize(1000, 680)
        self._path: Path | None = None
        self._document = None
        self._profiles = built_in_profiles()
        self._adapters = {adapter.adapter_id: adapter for adapter in BUILTIN_ADAPTERS}
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Sections and fields"])
        self._details = QLabel("Open a textual LTX representation to inspect its sections and fields.")
        self._details.setWordWrap(True)
        document_splitter = QSplitter(Qt.Orientation.Horizontal)
        document_splitter.addWidget(self._tree)
        document_splitter.addWidget(self._details)

        self._diagnostics = QTreeWidget()
        self._diagnostics.setHeaderLabels(["Severity", "Location", "Diagnostic"])
        self._diagnostics.setRootIsDecorated(False)
        self._diagnostics.itemActivated.connect(self._select_diagnostic_section)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(document_splitter)
        splitter.addWidget(self._diagnostics)
        splitter.setSizes([470, 190])
        self.setCentralWidget(splitter)
        self.statusBar().showMessage("Binary all.spawn support requires an external backend and is not available yet.")

        toolbar = QToolBar("Project profile", self)
        toolbar.setMovable(False)
        toolbar.addWidget(QLabel(" Game/profile: "))
        self._profile_selector = QComboBox()
        self._refresh_profile_selector()
        self._profile_selector.currentIndexChanged.connect(self._refresh_diagnostics)
        toolbar.addWidget(self._profile_selector)
        self.addToolBar(toolbar)

        open_action = QAction("Open text/LTX…", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self.open_file)
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(open_action)

        profile_menu = self.menuBar().addMenu("Profiles")
        load_profile_action = QAction("Load profile JSON…", self)
        load_profile_action.triggered.connect(self.choose_profile_file)
        profile_menu.addAction(load_profile_action)
        save_profiles_action = QAction("Save profiles as JSON…", self)
        save_profiles_action.triggered.connect(self.choose_profiles_save_path)
        profile_menu.addAction(save_profiles_action)

    def open_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Open spawn text", "", "Text/LTX files (*.ltx *.txt);;All files (*)")
        if filename:
            self.load_file(Path(filename))

    def load_file(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8-sig")
        document = parse_ltx(text)
        self._path = path
        self._document = document
        self._tree.clear()
        for section in document.sections:
            section_item = QTreeWidgetItem([section.name])
            section_item.setToolTip(0, f"Line {section.line}")
            for entry in section.entries:
                child = QTreeWidgetItem([f"{entry.key} = {entry.value}"])
                child.setToolTip(0, f"Line {entry.line}")
                section_item.addChild(child)
            self._tree.addTopLevelItem(section_item)
        self._details.setText(f"{path.name}\n\n{len(document.sections)} sections\n{document.entry_count} key/value entries\n\nSource text is retained verbatim. This view does not yet validate game-specific semantics.")
        self._refresh_diagnostics()

    def _selected_schema(self) -> ObjectSchema:
        profile_id = self._profile_selector.currentData()
        profile = self._profiles.resolve(profile_id)
        if profile.schema.fields or profile.schema.identity_field:
            return profile.schema
        adapter = self._adapters.get(profile.adapter_id)
        return adapter.object_schema if adapter else ObjectSchema()

    def _refresh_profile_selector(self, select_profile_id: str | None = None) -> None:
        self._profile_selector.clear()
        for profile in self._profiles.profiles:
            adapter = self._adapters.get(profile.adapter_id)
            display_name = adapter.display_name if adapter and profile.profile_id == profile.adapter_id else profile.display_name
            self._profile_selector.addItem(display_name, profile.profile_id)
        if select_profile_id is not None:
            index = self._profile_selector.findData(select_profile_id)
            if index >= 0:
                self._profile_selector.setCurrentIndex(index)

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
        self.statusBar().showMessage(f"Loaded {self._path} · {profile_name} · {errors} errors, {warnings} warnings")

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
