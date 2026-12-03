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
