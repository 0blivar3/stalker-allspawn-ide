"""Minimal desktop shell for inspecting imported text/LTX documents."""

from pathlib import Path

from PySide6.QtGui import QAction
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QLabel,
    QMainWindow,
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
        for adapter in BUILTIN_ADAPTERS:
            self._profile_selector.addItem(adapter.display_name, adapter.adapter_id)
        self._profile_selector.currentIndexChanged.connect(self._refresh_diagnostics)
        toolbar.addWidget(self._profile_selector)
        self.addToolBar(toolbar)

        open_action = QAction("Open text/LTX…", self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self.open_file)
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(open_action)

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
        adapter_id = self._profile_selector.currentData()
        profile = self._profiles.resolve(adapter_id)
        return self._adapters[profile.adapter_id].object_schema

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
