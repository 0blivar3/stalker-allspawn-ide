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
