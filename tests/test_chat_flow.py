import json
import time
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget, QMessageBox

from crawl import chat_history, local_model, assistant_tools
from crawl.project import Project
from crawl.ui.assistant_dialog import AssistantDialog


def test_stream_only_previews_answer():
    text = 'D1 "Avery"\nJó 🐈'
    raw = json.dumps({"answer": text, "actions": [{"cell": "D2"}]})
    events = [b'data: ' + json.dumps({"choices": [{"delta": {"content": c}}]}).encode()
              for c in raw] + [b'data: [DONE]']
    seen = []
    assert local_model._stream(events, lambda: False, seen.append) == raw
    assert seen[-1] == text
    assert all(text.startswith(t) for t in seen)
    assert not local_model._answer_prefix('{"tool":"search","query":"Avery"}')


def test_chat_limits(tmp_path):
    path = tmp_path / 'history.json'
    chats = [dict(id=str(i), date='today', messages=[['You', 'a' * 1000]]) for i in range(30)]
    chat_history.write(path, chats)
    assert len(chat_history.read(path)) == 25
    chats[0]['messages'] *= 700
    chat_history.write(path, chats)
    assert path.stat().st_size <= chat_history.LIMIT
    assert chat_history.read(path)[0]['id'] == '0'


def wait_for(check):
    deadline = time.monotonic() + 4
    while not check():
        QTest.qWait(10)
        assert time.monotonic() < deadline


def test_redirect_stop_history_and_attachment(monkeypatch, tmp_path):
    monkeypatch.setattr(chat_history, 'ROOT', tmp_path)
    monkeypatch.setattr(local_model, 'ready', lambda: True)
    win = QWidget()
    win.project_path = str(tmp_path / 'a.crawl.json')
    win.project = Project(rows=[["Editor", "", "Avery"]])
    win.build = None
    win.sheet_editor = SimpleNamespace(rows=lambda: win.project.rows,
                                       table=SimpleNamespace(selectedIndexes=lambda: []))
    dlg = AssistantDialog(win)
    dlg.show()
    def ask(messages, cancelled, structured, preview):
        preview('Partial text')
        if messages[-1]['content'].endswith('follow up'):
            return '{"answer":"Result D1"}'
        while not cancelled():
            time.sleep(.005)
        return '{"answer":"Stale", "jump":"D1"}'
    monkeypatch.setattr(dlg.session, 'ask', ask)
    try:
        dlg.entry.setText('first')
        dlg.submit.click()
        wait_for(lambda: 'Partial text' in dlg.chat.toPlainText())
        assert dlg.entry.isEnabled()
        assert dlg.chat.document().firstBlock().blockFormat().alignment() & Qt.AlignRight
        assert dlg.chat.document().lastBlock().blockFormat().alignment() & Qt.AlignLeft
        assert dlg.chat.toPlainText() == 'first\nPartial text'
        dlg.entry.setText('follow up')
        QTest.keyClick(dlg.entry, Qt.Key_Return)
        wait_for(lambda: dlg.job is None)
        assert 'Result D1' in dlg.chat.toPlainText() and 'Stale' not in dlg.chat.toPlainText()
        assert 'Partial text' not in dlg.chat.toPlainText()
        dlg.entry.setText('third')
        dlg.send()
        wait_for(lambda: 'Partial text' in dlg.chat.toPlainText())
        dlg.entry.setText('draft')
        QTest.keyClick(dlg.entry, Qt.Key_Escape)
        wait_for(lambda: dlg.job is None)
        assert dlg.isVisible() and dlg.entry.text() == 'draft'
        source = tmp_path / 'test.txt'
        source.write_text('Sample Name')
        dlg.load_file(str(source))
        assert not dlg.job and not dlg.source and dlg.entry.text() == 'draft'
        assert 'test.txt' not in dlg.chat.toPlainText()
        dlg.chip.click()
        assert dlg.entry.text() == 'draft' and not dlg.draft_attachment
        dlg.load_file(str(source))
        dlg.entry.clear()
        dlg.submit.click()
        wait_for(lambda: dlg.job is None)
        assert 'test.txt' in dlg.chat.toPlainText() and not dlg.entry.text()
        assert 'Sample Name' not in dlg.history_path.read_text()
        dlg.reset()
        assert not dlg.source and not dlg.pending and 'Result D1' in dlg.chat.toPlainText()
        assert 'Assistant' not in dlg.chat.toPlainText() and 'You' not in dlg.chat.toPlainText()
        assert dlg.chat.document().firstBlock().blockFormat().alignment() & Qt.AlignRight
        assert dlg.chat.document().lastBlock().blockFormat().alignment() & Qt.AlignLeft
        assert dlg.chat.document().find('D1').charFormat().anchorHref() == 'cell:D1'
        win.project_path = str(tmp_path / 'b.crawl.json')
        dlg.reset()
        assert not dlg.chats and not dlg.history
        win.project_path = str(tmp_path / 'a.crawl.json')
        dlg.reset()
        monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.Yes)
        dlg.delete_chat()
        assert not dlg.history_path.exists()
    finally:
        dlg.shutdown()
        dlg.close()


def test_preload_and_instant_answers(monkeypatch, tmp_path):
    from threading import Event
    from crawl.ui.main_window import MainWindow
    from crawl.ui import preferences
    from PySide6.QtCore import QSettings
    settings = QSettings(str(tmp_path / "preferences.ini"), QSettings.IniFormat)
    monkeypatch.setattr(preferences, "QSettings", lambda *a: settings)
    monkeypatch.setattr(chat_history, "ROOT", tmp_path)
    monkeypatch.setattr(local_model, "ready", lambda: True)
    started, proceed = Event(), Event()
    def preload(self, cancelled):
        started.set()
        proceed.wait(3)
    monkeypatch.setattr(local_model.Session, "preload", preload)
    win = MainWindow(Project(rows=[["Editor", "", "Avery"]], credit_version=12))
    win.project_path = str(tmp_path / "example.crawl.json")
    try:
        win.show_assistant()
        dlg = win.assistant_dialog
        wait_for(started.is_set)
        assert dlg.entry.isEnabled() and dlg.warmup
        dlg.entry.setText("What version of the credits am I on?")
        dlg.send()
        assert "v12" in dlg.chat.toPlainText() and not dlg.job
        win.project.credit_version = 13
        dlg.send("What version am I on?")
        assert "v13" in dlg.chat.toPlainText()
        proceed.set()
        wait_for(lambda: dlg.warmup is None)
        win.show_preferences()
        win.preferences_dialog.minutes.setValue(27)
        assert dlg.idle.interval() == 27*60000
        assert settings.value("assistant/idleMinutes", type=int) == 27
        dlg.hide()
        assert dlg.idle.isActive()
    finally:
        proceed.set()
        win._unsaved = False
        win.close()


def test_compound_requests_go_to_model():
    p = Project(credit_version=3)
    assert assistant_tools.quick_fact("What's the frame rate?", p, None, "", False)
    for q in ("What version am I on and what changed?", "Change the frame rate", "What is the document version?"):
        assert assistant_tools.quick_fact(q, p, None, "", False) is None


def test_concurrent_start_serialized(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    session = local_model.Session()
    started, proceed = Event(), Event()
    def start(cancelled):
        started.set()
        proceed.wait(2)
    monkeypatch.setattr(session, "_start", start)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(session.start, lambda:False)
        assert started.wait(1)
        second = pool.submit(session.start, lambda:True)
        assert isinstance(second.exception(timeout=1), InterruptedError)
        proceed.set()
        first.result()


def test_multiline_image_paste_and_activity(monkeypatch, tmp_path):
    from PySide6.QtGui import QImage
    from PySide6.QtCore import QMimeData
    monkeypatch.setattr(chat_history, "ROOT", tmp_path)
    monkeypatch.setattr(local_model, "ready", lambda: True)
    monkeypatch.setattr(local_model, "vision_enabled", lambda: True)
    win = QWidget()
    win.project_path = str(tmp_path / "project.crawl.json")
    win.sheet_editor = None
    dlg = AssistantDialog(win)
    dlg.show()
    try:
        QTest.keyClicks(dlg.entry, "One")
        QTest.keyClick(dlg.entry, Qt.Key_Return, Qt.ShiftModifier)
        QTest.keyClicks(dlg.entry, "Two")
        assert dlg.entry.text() == "One\nTwo"
        data = QMimeData()
        image = QImage(30, 20, QImage.Format_RGB32)
        image.fill(Qt.white)
        data.setImageData(image)
        dlg.entry.insertFromMimeData(data)
        assert dlg.draft_attachment and not dlg.reference and not dlg.job
        dlg.entry.clear()
        dlg.submit.click()
        wait_for(lambda: dlg.job is None)
        assert dlg.reference["type"] == "image_url" and not dlg.source
        assert not dlg.history_path.exists()
        dlg.checks = ["current frame", "rows"]
        dlg.toggle_activity()
        assert "current frame" not in dlg.activity.text()
        dlg.toggle_activity("show")
        assert "current frame" in dlg.activity.text()
        dlg.file_link("detach")
        assert dlg.reference is None
        assert "Remove" in dlg.chat.toPlainText() and not dlg.attachment_id
        dlg.chat.clear()
        dlg.say("You", "Question")
        dlg.update_preview("First")
        dlg.update_preview("First and second")
        assert dlg.chat.toPlainText() == "Question\nFirst and second"
        dlg.update_preview("")
        assert dlg.chat.toPlainText() == "Question"
    finally:
        dlg.shutdown()
        dlg.close()


def test_snapshot_state_shared_but_live_edits_isolated():
    p = Project(rows=[["Editor","","Avery"]])
    p.create_snapshot("First")
    clone = assistant_tools.project_copy(p)
    assert clone.snapshots[0]["state"] is p.snapshots[0]["state"]
    clone.rows[0][2] = "New"
    clone.snapshots[0]["name"] = "Other"
    assert p.rows[0][2] == "Avery" and p.snapshots[0]["name"] == "First"
