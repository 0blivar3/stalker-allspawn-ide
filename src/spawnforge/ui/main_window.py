"""Minimal desktop shell for inspecting imported text/LTX documents."""

from pathlib import Path

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QLabel, QMainWindow, QSplitter, QTreeWidget, QTreeWidgetItem

from spawnforge.core.ltx import parse_ltx


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("SpawnForge")
        self.resize(1000, 680)
        self._path: Path | None = None
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Sections and fields"])
        self._details = QLabel("Open a textual LTX representation to inspect its sections and fields.")
        self._details.setWordWrap(True)
        splitter = QSplitter()
        splitter.addWidget(self._tree)
        splitter.addWidget(self._details)
        self.setCentralWidget(splitter)
        self.statusBar().showMessage("Binary all.spawn support requires an external backend and is not available yet.")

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
        self.statusBar().showMessage(f"Loaded {path}")
