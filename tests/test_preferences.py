from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox, QPushButton

from crawl import local_model
from crawl.ui.main_window import MainWindow


def test_preferences_manage_optional_model_without_chat_install_buttons(monkeypatch, tmp_path):
    model = tmp_path / "test-model"
    monkeypatch.setattr(local_model, "MODEL", model)
    monkeypatch.setattr(local_model, "SUPPORTED", True)
    monkeypatch.setattr(local_model, "ready", model.is_file)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)

    def install(progress, cancelled):
        progress("Installing")
        model.write_bytes(b"test")

    monkeypatch.setattr(local_model, "install", install)
    window = MainWindow()
    try:
        action = next(a for a in window.findChildren(QAction) if a.text() == "Preferences…")
        assert action.shortcut().toString() == "Ctrl+,"
        action.trigger()
        prefs = window.preferences_dialog
        assert window.assistant_dialog is None
        window.show_assistant()
        chat = window.assistant_dialog
        assert not chat.submit.isEnabled()
        assert chat.attach.isEnabled()
        assert "Preferences" in chat.entry.placeholderText()
        assert not any(b.text() in ("Model…","Install…") for b in chat.findChildren(QPushButton))
        prefs.manage.click()
        loop = QEventLoop()
        prefs.job.finished.connect(loop.quit)
        prefs.close()
        QTimer.singleShot(3000,loop.quit)
        loop.exec()
        assert prefs.job is None and chat.submit.isEnabled()
        action.trigger()
        assert prefs.manage.text() == "Remove model…"
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
        prefs.manage.click()
        assert model.exists()
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
        prefs.manage.click()
        assert not model.exists() and not chat.submit.isEnabled()
    finally:
        window.close()


def test_assistant_tracker_round_trip(tmp_path):
    from crawl.assistant_tools import tracked_edits, stage
    from crawl.project import Project
    from PySide6.QtWidgets import QListWidget, QLineEdit
    p = Project(rows=[["Editor", "", "Alex"], ["Camera", "", "Jamie"]])
    window = MainWindow(p)
    try:
        window.show_assistant()
        chat = window.assistant_dialog
        assert chat.file.isHidden()
        assert chat.tracker.text() == "Change tracker"
        assert not any(b.text() in ("Review revision…","Differences") for b in chat.findChildren(QPushButton))
        desk = chat.capture()
        plan = stage(desk, [dict(action="replace",cell="D1",value="Rowan"),
                            dict(action="replace",cell="D2",value="Casey")])
        assert not list(tracked_edits(p))
        chat.commit(desk, plan)
        path = str(tmp_path / "sample.crawl.json")
        p.save(path)
        entries = list(tracked_edits(Project.load(path)))
        assert len(entries) == 2
        assert "Rowan" in entries[0]["edit"] and "Alex" in entries[0]["edit"]
        counts = []
        def inspect():
            from PySide6.QtWidgets import QApplication
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QLineEdit).setText("Rowan")
            items = dialog.findChild(QListWidget)
            counts.append(sum(not items.item(i).isHidden() for i in range(items.count())))
            dialog.reject()
        QTimer.singleShot(20, inspect)
        chat.show_tracker()
        assert counts == [1]
    finally:
        window._unsaved = False
        window.close()
