from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMessageBox, QPushButton

from crawl import local_model
from crawl.ui.main_window import MainWindow


def test_preferences_manage_optional_model_without_chat_install_buttons(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from crawl.ui import preferences
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    monkeypatch.setattr(preferences, "QSettings", lambda *a: settings)
    model = tmp_path / local_model.MODEL_NAME
    monkeypatch.setattr(local_model, "MODEL", model)
    monkeypatch.setattr(local_model, "SUPPORTED", True)
    monkeypatch.setattr(local_model, "ready", model.is_file)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)

    monkeypatch.setattr("crawl.ui.preferences.choose_folder", lambda parent: tmp_path)

    def install(progress, cancelled, folder):
        assert folder == tmp_path
        progress("Installing")
        model.write_bytes(b"test")
        return model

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
        assert settings.value(preferences.FOLDER) == str(tmp_path)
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
        assert not chat.chat.toPlainText()
        chat.say("Assistant", "Sample reply")
        chat.clear.click()
        assert not chat.chat.toPlainText()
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
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            QTest.mouseClick(items.viewport(), Qt.LeftButton, Qt.NoModifier,
                             items.visualItemRect(items.item(0)).center())
            dialog.reject()
        QTimer.singleShot(20, inspect)
        chat.show_tracker()
        assert counts == [1]
        assert chat.editor.table.currentRow() == 0
        assert chat.editor.table.currentColumn() == 2
    finally:
        window._unsaved = False
        window.close()


def test_drop_attaches_one_credit_file_without_importing(tmp_path):
    from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication
    from crawl.project import Project
    window = MainWindow(Project(rows=[["Editor", "", "Alex"]]))
    try:
        window.show_assistant()
        chat = window.assistant_dialog
        chat.entry.setText("What changed here?")
        file = tmp_path / "new credits.TXT"
        file.write_text("Editor Alex", encoding="utf8")
        mime = QMimeData()
        url = QUrl.fromLocalFile(str(file))
        args = (QPoint(20,80), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        for urls in ([url,url], [QUrl("https://example.org/test.pdf")],
                     [QUrl.fromLocalFile(str(tmp_path / "sample.crawl.json"))]):
            mime.setUrls(urls)
            event = QDragEnterEvent(*args)
            QApplication.sendEvent(chat,event)
            assert not event.isAccepted()
        mime.setUrls([url])
        for event in (QDragEnterEvent(*args), QDropEvent(*args)):
            QApplication.sendEvent(chat,event)
            assert event.isAccepted() and event.dropAction()==Qt.CopyAction
        assert chat.job.wait(5000)
        QApplication.processEvents()
        assert chat.path == url.toLocalFile() and chat.source
        assert chat.entry.text()=="What changed here?"
        assert window.sheet_editor.rows()==[["Editor", "", "Alex"]]
    finally:
        window.close()
