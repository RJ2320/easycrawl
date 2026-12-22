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
        assert not chat.attachment_id and chat.review_bar.isHidden()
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
        assert chat.job is None and not chat.source
        assert chat.chip.isVisible() and chat.entry.text()=="What changed here?"
        chat.entry.clear()
        chat.submit.click()
        assert chat.job.wait(5000)
        QApplication.processEvents()
        assert chat.path == url.toLocalFile() and chat.source
        assert chat.chip.isHidden()
        assert window.sheet_editor.rows()==[["Editor", "", "Alex"]]
    finally:
        window.close()


def test_inline_word_review_navigates_applies_and_skips(monkeypatch):
    from PySide6.QtCore import QUrl
    from crawl.project import Project
    from crawl import assistant_tools
    monkeypatch.setattr(local_model, "ready", lambda: True)
    window = MainWindow(Project(rows=[["Editor","","Avery"],["Camera","","Jay"],["Sound","","Lee"]]))
    try:
        window.show_assistant()
        chat = window.assistant_dialog
        from PySide6.QtWidgets import QApplication
        def wait_for_chat():
            for _ in range(3):
                if not chat.job:
                    return
                assert chat.job.wait(5000)
                QApplication.processEvents()
            assert not chat.job
        def explain(messages,*args,**kwargs):
            if "Sam" in messages[-1]["content"]:
                return '{"answer":"Sam now has the sound credit."}'
            return '{"answer":"The editor credit now goes to Alex."}'
        monkeypatch.setattr(chat.session, "ask", explain)
        chat.path = "sample.docx"
        chat.columns = {1:["Editor","Alex"], 2:["Camera","Jay"], 3:["Sound","Sam"]}
        chat.source = [(i," ".join(parts)) for i,parts in chat.columns.items()]
        chat.show_attachment()
        assert chat.attach.text() == "" and not chat.attach.icon().isNull()
        assert chat.attach.accessibleName() == "Attach file"
        href = chat.chat.document().find("Review one by one").charFormat().anchorHref()
        assert href.startswith("attachment:")
        chat.chat_link(QUrl(href))
        wait_for_chat()
        assert chat.review and chat.editor.table.currentColumn() == 2
        chat.end_review.click()
        from crawl import assistant
        source = chat.source
        columns = chat.columns
        chat.file_link("detach")
        def read(path, result):
            result.update(columns)
            return source
        monkeypatch.setattr(assistant, "source_lines", read)
        chat.load_file("new.docx")
        chat.entry.setText("Help me make changes based on this new document")
        assert not chat.source and not chat.job
        chat.submit.click()
        wait_for_chat()
        assert not chat.entry.text() and chat.chip.isHidden()
        assert chat.review and not chat.job
        assert "D1 · 1 of 2" in chat.chat.toPlainText()
        assert "The editor credit now goes to Alex." in chat.chat.toPlainText()
        if chat.ahead:
            assert chat.ahead.wait(5000)
            QApplication.processEvents()
        assert chat.prepared and "Sam now" not in chat.chat.toPlainText()
        chat.apply_next.click()
        wait_for_chat()
        assert chat.editor.rows()[0][2] == "Alex"
        assert chat.editor.table.currentRow() == 0
        assert chat.apply_next.text() == "Next"
        from types import SimpleNamespace
        chat.on_rebuilt(SimpleNamespace(crawl=SimpleNamespace(source_rows=[])))
        assert "Verified" not in chat.applied_status.text()
        chat.on_rebuilt(SimpleNamespace(crawl=SimpleNamespace(source_rows=chat.editor.rows())))
        assert "Verified" in chat.applied_status.text()
        chat.apply_next.click()
        assert chat.job is None and "Sam now" in chat.chat.toPlainText()
        assert chat.editor.table.currentRow() == 2
        assert chat.editor.table.currentColumn() == 2
        chat.skip_next.click()
        assert not chat.review and chat.editor.rows()[2][2] == "Lee"
        assert len(list(assistant_tools.tracked_edits(window.project))) == 1
        chat.file_link("detach")
        chat.chat_link(QUrl(href))
        assert not chat.review
    finally:
        window._unsaved = False
        window.close()


def test_follow_up_during_word_review_keeps_pending_until_approval(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from crawl.project import Project
    monkeypatch.setattr(local_model, "ready", lambda: True)
    rows = [["","MUSIC",""],["Mixer","","Alex"],["Music Editors","","Kay"],["","","Jay"]]
    window = MainWindow(Project(rows=rows))
    try:
        window.show_assistant()
        chat = window.assistant_dialog
        chat.path = "sample.docx"
        chat.source = [(1, "Additional Music Robin")]
        chat.columns = {1:["Additional Music","Robin"]}
        replies = iter(['{"answer":"This would replace the music section."}',
                        '{"answer":"Keep both.","keep":[3]}',
                        '{"answer":"Only Alex would lose a credit."}'])
        monkeypatch.setattr(chat.session, "ask", lambda *a, **kw: next(replies))
        def finish():
            assert chat.job.wait(5000)
            QApplication.processEvents()
            assert not chat.job
        chat.start_review(chat.capture())
        finish()
        chat.send("Keep the music editors but apply everything else")
        finish()
        assert chat.review and chat.editor.rows() == rows
        assert chat.review.retained(1) == [2,3]
        chat.send("Who would be removed now?")
        finish()
        assert "Only Alex" in chat.chat.toPlainText()
        assert chat.editor.rows() == rows
        chat.apply_next.click()
        assert chat.review and chat.apply_next.text() == "Done"
        assert chat.editor.table.currentRow() == 2
        chat.apply_next.click()
        assert not chat.review
        assert chat.editor.rows() == rows[2:] + [["Additional Music","","Robin"]]
    finally:
        window._unsaved = False
        window.close()

def test_review_promotes_running_explanation_and_interrupts_for_questions(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from crawl.project import Project
    import threading
    monkeypatch.setattr(local_model, "ready", lambda: True)
    window = MainWindow(Project(rows=[["Editor","","A"],["Camera","","B"],["Sound","","C"]]))
    started, release = threading.Event(), threading.Event()
    attempts = []
    def ask(messages, cancelled, **kw):
        if "Sound" in messages[-1]["content"]:
            attempts.append(True)
            started.set()
            release.wait(4)
            if cancelled():
                raise InterruptedError()
            return '{"answer":"The sound credit changes."}'
        return '{"answer":"The editor changes."}'
    def finish(worker):
        assert worker.wait(5000)
        QApplication.processEvents()
    try:
        window.show_assistant()
        chat = window.assistant_dialog
        monkeypatch.setattr(chat.session, "ask", ask)
        chat.columns = {1:["Editor","New"], 2:["Camera","B"], 3:["Sound","Other"]}
        chat.source = [(i," ".join(parts)) for i,parts in chat.columns.items()]
        chat.start_review(chat.capture())
        finish(chat.job)
        assert started.wait(2)
        running = chat.ahead
        chat.skip_next.click()
        assert chat.job is running and not chat.ahead
        release.set()
        finish(running)
        assert len(attempts) == 1 and "sound credit" in chat.chat.toPlainText()
        chat.skip_next.click()
        started.clear()
        release.clear()
        chat.start_review(chat.capture())
        finish(chat.job)
        assert started.wait(2)
        running = chat.ahead
        chat.send("Why does the editor change?")
        assert running.stopped
        release.set()
        finish(chat.job)
        assert chat.review.index == 0 and chat.editor.rows()[0][2] == "A"
    finally:
        release.set()
        window._unsaved = False
        window.close()
