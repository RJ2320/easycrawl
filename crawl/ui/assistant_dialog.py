"""Floating project chat. Model output is data, never executable instructions."""
import copy
import hashlib
import html
import re
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSettings
from PySide6.QtGui import QTextCursor, QPixmap, QImage
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QTextBrowser, QPlainTextEdit,
)

from .. import assistant, ingest, local_model, assistant_tools as tools


class Job(QThread):
    status = Signal(str)

    def __init__(self, task):
        super().__init__()
        self.task = task
        self.error = ""
        self.result = None

    def run(self):
        try:
            self.result = self.task(self.status.emit, self.isInterruptionRequested)
        except Exception as exc:
            self.error = str(exc) or "Request stopped."


class AssistantDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.editor = window.sheet_editor
        self.session = local_model.Session()
        self.idle = QTimer(self, singleShot=True, interval=180000)
        self.idle.timeout.connect(self.session.stop)
        self.job = None
        self.setWindowTitle("EasyCrawl Assistant · Preview")
        self.resize(540, 630)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        layout.addLayout(header)
        self.state = QLabel()
        header.addWidget(self.state, 1)

        def button(bar, title, slot):
            b = QPushButton(title)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b

        self.clear = button(header, "New chat", self.reset)
        self.manage = button(header, "Model…", self.model)
        self.notes = button(header, "Memory…", self.memory_dialog)
        self.chat = QTextBrowser(openLinks=False, openExternalLinks=False)
        self.chat.anchorClicked.connect(lambda url: self.locate(url.path()))
        self.chat.setStyleSheet("QTextBrowser { padding: 8px; }")
        layout.addWidget(self.chat, 1)
        files = QHBoxLayout()
        layout.addLayout(files)
        self.attach = button(files, "Attach file…", self.choose)
        self.diff = button(files, "Differences", self.show_diff)
        self.review = button(files, "Review revision…", self.revise)
        self.file = QLabel()
        self.file.setTextFormat(Qt.PlainText)
        self.file.setWordWrap(True)
        layout.addWidget(self.file)
        self.action = button(layout, "Review proposed changes…", self.execute)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.entry = QLineEdit()
        self.entry.setMaxLength(2000)
        self.entry.setPlaceholderText("Ask about the credits or selected cells…")
        self.entry.returnPressed.connect(self.send)
        bar.addWidget(self.entry, 1)
        self.submit = button(bar, "Send", self.send)
        self.cancel = button(bar, "Stop", self.stop)
        self.reset()

    def say(self, who, text):
        self.chat.moveCursor(QTextCursor.End)
        content = html.escape(str(text)).replace("\n","<br>")
        def link(m):
            target = m[1].upper() if m[1] else "B"+m[2]
            return f'<a style="color:#68beff" href="cell:{target}">{m[0]}</a>'
        content = re.sub(r"\b([BCD][1-9]\d{0,5})\b|\brow\s+([1-9]\d{0,5})\b",
                         link, content, flags=re.I)
        self.chat.append(f'<p style="color:#90bde3"><b>{html.escape(who)}</b></p><p>{content}</p>')
        self.chat.moveCursor(QTextCursor.End)
        self.chat.ensureCursorVisible()

    def reset(self):
        self.stop()
        self.verify_pending = None
        self.history = []
        self.path = ""
        self.source = []
        self.columns = {}
        self.pending = None
        self.chat.clear()
        self.file.clear()
        self.action.hide()
        self.say("EasyCrawl  ·  Local chat",
                 "Ask about a section, select cells to adjust or attach a revision. "
                 "Click a cell reference to see it in the preview.\n\n"
                 "Try “Who is credited under Music?” or “Take me to Special Thanks.”\n\n"
                 "I use your current layout, timing and review choices automatically. Chat stays in this session.")
        self.controls()

    def controls(self):
        busy = self.job is not None
        for widget in (self.clear, self.manage, self.attach, self.entry, self.submit, self.action, self.notes):
            widget.setEnabled(not busy)
        for widget in (self.review, self.diff):
            widget.setEnabled(not busy and bool(self.path))
        self.cancel.setVisible(busy)
        if not busy:
            self.state.setText("Local  ·  Qwen3 8B" if local_model.ready() else "Optional model  ·  5.1 GB")
            self.submit.setText("Send" if local_model.ready() else "Install…")
            self.entry.setFocus()

    def model(self):
        if local_model.ready():
            if QMessageBox.question(self, "Local assistant",
                    "Remove the 5.03 GB Qwen3 model from this computer? Your projects will be kept.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.session.stop()
                try:
                    local_model.MODEL.unlink()
                except OSError as exc:
                    QMessageBox.warning(self, "Could not remove model", str(exc))
                self.controls()
        elif not local_model.SUPPORTED:
            QMessageBox.information(self, "Local chat", "This preview supports Windows x64. File comparison still works.")
        elif QMessageBox.question(self, "Optional local model",
                "Download Qwen3 8B from Hugging Face and llama.cpp from GitHub (about 5.1 GB)? "
                "These are stored separately from EasyCrawl. Credits stay on this computer.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.run_job(local_model.install, lambda _: self.say("Local model", "Ready to chat."))

    def run_job(self, task, callback):
        self.idle.stop()
        self.job = Job(task)
        self.callback = callback
        self.job.status.connect(self.state.setText)
        self.job.finished.connect(self.finish)
        self.controls()
        self.state.setText("Working locally…")
        self.job.start()

    def finish(self):
        job = self.sender()
        if job is not self.job:
            return
        self.job = None
        self.controls()
        if not job.isInterruptionRequested():
            if job.error:
                self.say("Couldn’t complete request", job.error)
                self.session.stop()
            else:
                try:
                    self.callback(job.result)
                except (ValueError, OSError, RuntimeError) as exc:
                    self.say("Couldn’t complete request",str(exc))
        job.deleteLater()
        if not self.job:
            self.idle.start()

    def stop(self):
        self.idle.stop()
        if self.job:
            self.job.requestInterruption()
        self.session.stop()

    def shutdown(self):
        self.stop()
        if self.job:
            self.job.wait()
        self.session.stop()

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def choose(self):
        folder = Path(self.window.project_path or ".").parent
        for candidate in (folder / "Documents", folder.parent / "Documents"):
            if candidate.is_dir():
                folder = candidate
                break
        path, _ = QFileDialog.getOpenFileName(self, "Compare with current credits",
                                               str(folder), ingest.SOURCE_FILTER)
        if path:
            self.load_file(path)

    def load_file(self, path):
        columns = {}

        def read(progress, cancelled):
            return assistant.source_lines(path, columns)

        def loaded(source):
            if not source:
                self.say("Empty file", "No readable text found.")
                return
            self.path, self.source, self.columns = path, source, columns
            self.history.append(("user", "New attachment. Disregard previous comparison results."))
            self.action.hide()
            self.file.setText(Path(path).name + "  ·  " + str(len(source)) + " nonblank lines")
            if columns:
                edits = assistant.word_changes(self.editor.rows(), source, columns)
                self.say("Word comparison", f"{len(edits)} proposed edits. Review revision shows exact names and rows. "
                         "Check Differences for skipped material, including logo references and production notes.")
            else:
                self.say("File attached", "Differences shows the full text comparison. Review revision opens the importer.")
            self.entry.setText("Compare this revision with the crawl. What changed?")
            self.controls()

        self.run_job(read, loaded)

    def show_diff(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Text differences · blank lines and whitespace ignored")
        dialog.resize(760, 550)
        box = QVBoxLayout(dialog)
        text = QTextEdit(readOnly=True)
        text.setPlainText(assistant.compare(self.editor.rows(), self.source))
        box.addWidget(text)
        dialog.exec()

    def revise(self):
        if Path(self.path).suffix.lower() != ".docx":
            self.window.update_from_sheet(self.path)
            return
        desk = self.capture()
        if not any(any(r) for r in desk.rows):
            self.say("Review", "Open a crawl first or use File → Import to create one.")
            return
        if not desk.revisions:
            self.say("Review", "No suggested text edits. Check Differences for notes and artwork.")
            return
        self.review_edits(desk, [{"action":"revision", "ids":"all"}], check=False)

    def capture(self):
        p = copy.deepcopy(self.window.project)
        p.rows = self.editor.rows()
        cells = sorted((i.row(),i.column()) for i in self.editor.table.selectedIndexes())
        desk = tools.Desk(p, cells, self.source, self.columns)
        if self.window.build is not None and self.window.build.crawl.source_rows == p.rows:
            desk.build = self.window.build
        return desk

    def current(self, desk):
        if self.capture().p.to_dict() != desk.p.to_dict() or self.source != desk.source:
            self.say("Project changed", "Please ask again to use the current credits and settings.")
            return False
        return True

    def locate(self, name):
        try:
            r,c = tools.cell(name, self.editor.rows())
        except ValueError:
            self.say("Navigation", "That cell is outside the current sheet.")
            return
        self.window._restore_panel_layout(restore_scroll=False)
        table = self.editor.table
        table.setRowHidden(r,False)
        table.clearSelection()
        if table.columnSpan(r,0)>1:
            c = 0
        self.editor._select_cell(r,c)
        table.scrollToItem(table.item(r,c),table.ScrollHint.PositionAtCenter)
        self.window.jump_to_finding(r+1)
        self.raise_()
        self.entry.setFocus()

    def memory_key(self):
        path = self.window.project_path
        if path:
            key = hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()
            return "assistant/preferences/" + key

    def memory(self):
        key = self.memory_key()
        return str(QSettings("easycrawl", "Crawl").value(key,"")) if key else ""

    def memory_dialog(self):
        key = self.memory_key()
        dialog = QDialog(self)
        dialog.resize(510,485)
        dialog.setWindowTitle("Project memory")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("From the current project · updates automatically"))
        facts = QPlainTextEdit()
        facts.setReadOnly(True)
        facts.setPlainText(tools.project_context(self.window.project))
        layout.addWidget(facts,2)
        info = QLabel("Optional preferences · saved locally for this project. Clear and save to forget."
                      if key else "Save the project first to keep additional preferences.")
        info.setWordWrap(True)
        layout.addWidget(info)
        field = QPlainTextEdit()
        field.setEnabled(bool(key))
        field.setPlaceholderText("You can also say “Remember that…” in chat.")
        field.setPlainText(self.memory())
        layout.addWidget(field)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        field.textChanged.connect(lambda: buttons.button(QDialogButtonBox.Save).setEnabled(
            len(field.toPlainText()) <= 1400))
        buttons.button(QDialogButtonBox.Save).setEnabled(len(field.toPlainText()) <= 1400)
        layout.addWidget(buttons)
        if dialog.exec() and key and key == self.memory_key():
            settings = QSettings("easycrawl", "Crawl")
            note = field.toPlainText().strip()
            if note:
                settings.setValue(key,note)
            else:
                settings.remove(key)
            self.say("Project memory", "Preferences saved locally." if note else "Preferences removed.")

    def send(self):
        if self.job:
            return
        if not local_model.ready():
            self.model()
            return
        question = self.entry.text().strip()
        if not question:
            return
        self.action.hide()
        self.entry.clear()
        self.say("You", question)
        preference = tools.explicit_preference(question)
        if preference:
            key = self.memory_key()
            prior = self.memory().splitlines()
            if preference.casefold() not in {line.casefold() for line in prior}:
                prior.append(preference)
            note = "\n".join(prior)
            if not key:
                self.history.append(("user", question))
                self.say("Memory","I’ll use that in this chat. Save the project to enable persistent preferences.")
            elif len(note) > 1400:
                self.say("Memory","No space left. Edit Memory to shorten the saved preferences.")
            else:
                QSettings("easycrawl", "Crawl").setValue(key,note)
                self.say("Memory","Saved for this project. You can edit or clear it in Memory.")
            return
        desk = self.capture()
        history, memory = list(self.history), self.memory()

        def answered(reply):
            if not self.current(desk):
                return
            navigation = f"\nGo to {reply.jump}" if reply.jump else ""
            self.say("Assistant · no edits applied", reply.text + navigation)
            if reply.calls:
                self.say("Checked", " · ".join(dict.fromkeys(reply.calls)))
            record = reply.text + navigation
            if reply.actions:
                record = "Proposed for review: "+tools.encode(reply.actions)+" "+record
            self.history.extend([("user",question), ("assistant",record)])
            self.history = self.history[-20:]
            if reply.jump:
                self.locate(reply.jump)
            if reply.actions:
                self.pending = desk, reply.actions
                self.action.setText("Review proposed changes…")
                self.action.show()
            elif desk.columns and desk.revisions:
                self.pending = desk, [{"action":"revision","ids":"all"}]
                self.action.setText(f"Review {len(desk.revisions)} proposed edits…")
                self.action.show()

        self.run_job(lambda status, cancelled: desk.converse(
            self.session, question, history, memory, status, cancelled), answered)

    def execute(self):
        desk, actions = self.pending
        if self.current(desk):
            self.review_edits(desk, actions)

    def review_edits(self, desk, actions, check=True):
        try:
            trial = tools.stage(desk, actions)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            self.say("Couldn’t stage changes", str(exc))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Review proposed changes")
        dialog.resize(690,460)
        box = QVBoxLayout(dialog)
        box.addWidget(QLabel("Click a change to locate it. Check the edits to preview together."))
        items = QListWidget()
        items.setWordWrap(True)
        box.addWidget(items)
        for label in trial.labels:
            item = QListWidgetItem(label)
            item.setCheckState(Qt.Checked if check else Qt.Unchecked)
            items.addItem(item)
        def reveal(item):
            target = trial.targets[items.row(item)]
            if target:
                self.locate(target)
                dialog.raise_()
        items.itemClicked.connect(reveal)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Check & preview")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        toggle = buttons.addButton("Select all", QDialogButtonBox.ActionRole)
        toggle.clicked.connect(lambda: [items.item(i).setCheckState(Qt.Checked) for i in range(items.count())])
        box.addWidget(buttons)
        if not dialog.exec() or not self.current(desk):
            return
        selected = [i for i in range(items.count()) if items.item(i).checkState()==Qt.Checked]
        if not selected:
            return
        if actions[0].get("action") == "revision":
            ids = actions[0]["ids"]
            ids = list(range(1,len(desk.revisions)+1)) if ids=="all" else sorted(set(ids))
            approved = [{"action":"revision","ids":[ids[i] for i in selected]}]
        else:
            approved = [actions[i] for i in selected]

        def check_plan(status, cancelled):
            status("Checking proposed layout…")
            plan = tools.stage(desk,approved)
            report = tools.verify(desk,plan.desk)
            return plan,report

        self.run_job(check_plan, lambda pair: self.preview_plan(desk,*pair))

    def preview_plan(self, desk, plan, report):
        if not self.current(desk):
            return
        from ..render import render_panel
        dialog = QDialog(self)
        dialog.setWindowTitle("Proposed crawl · no edits applied yet")
        box = QVBoxLayout(dialog)
        summary = QTextEdit(readOnly=True)
        summary.setPlainText(report + "\n\n" + "\n".join(plan.labels))
        summary.setMaximumHeight(150)
        box.addWidget(summary)
        picture = QLabel()
        picture.setAlignment(Qt.AlignCenter)
        box.addWidget(picture)
        candidate = plan.desk
        layout = candidate.build.layout
        look = candidate.p.look
        targets = [int(t[1:]) for t in plan.targets if t]
        if plan.marks:
            targets = [m["start"]+1 for m in plan.marks] or targets
        if not targets:
            targets = [desk.selected[0][0]+1 if desk.selected else 1]
        nav = QHBoxLayout()
        box.addLayout(nav)
        previous, following = QPushButton("Previous"), QPushButton("Next")
        position = QLabel()
        nav.addWidget(previous)
        nav.addWidget(position,1)
        nav.addWidget(following)
        index = 0

        def draw(step):
            nonlocal index
            index = (index+step)%len(targets)
            row = targets[index]
            y = layout.row_positions.get(row,0)
            top = max(0,y-look.height//2)
            img = render_panel(layout,look,top,top+look.height,
                               min(640/look.width,360/look.height)).convert("RGB")
            picture.setPixmap(QPixmap.fromImage(QImage(img.tobytes(),img.width,img.height,
                               3*img.width,QImage.Format_RGB888).copy()))
            position.setText(f"Proposed row {row}  ·  {index+1} of {len(targets)}")
        previous.clicked.connect(lambda: draw(-1))
        following.clicked.connect(lambda: draw(1))
        draw(0)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        if dialog.exec() and self.current(desk):
            self.commit(desk,plan)

    def commit(self, desk, plan):
        win = self.window
        p = win.project
        proposed = plan.desk.p
        p.create_snapshot("Before assistant changes",rows=desk.rows)
        win.tabs.setCurrentWidget(self.editor)
        self.verify_pending = desk, plan.desk
        for key in ("rows","overrides","arrangements","spacer_rows","cell_formats","base_rows",
                    "hidden_rows","base_hidden_rows","music_blocks","logo_settings","import_notes"):
            setattr(p,key,copy.deepcopy(getattr(proposed,key)))
        if plan.marks is not None:
            self.editor.table.change_marks[:] = plan.marks
        if p.look != proposed.look or p.timing != proposed.timing:
            p.look = copy.deepcopy(proposed.look)
            p.timing = copy.deepcopy(proposed.timing)
            win.look_panel.load()
            win.music_panel.load()
            win.timing_panel.load()
            win._panel_changed()
        if plan.marks is not None or p.rows != desk.rows:
            self.editor._fill(p.rows)
        self.editor._sync_changes_chip()
        self.editor._changed(history_scope="Credits")
        win._history_restored()
        self.action.hide()
        message = "Applied with a snapshot. Checking the rebuilt project…"
        self.say("EasyCrawl",message)
        self.history.append(("assistant","Applied after approval: "+ "; ".join(plan.labels)))
        if plan.targets and plan.targets[0]:
            win.seek_row(int(plan.targets[0][1:]))

    def on_rebuilt(self, build):
        if self.verify_pending is None:
            return
        before, proposed = self.verify_pending
        self.verify_pending = None
        actual = self.capture()
        actual.build = build
        fields = ("rows","look","timing","logo_settings","arrangements","overrides","cell_formats","spacer_rows")
        matches = all(getattr(actual.p,f)==getattr(proposed.p,f) for f in fields)
        message = ("Matches the reviewed edits." if matches else "The live project differs from the preview.")
        message += "\n" + tools.verify(before,actual)
        self.say("Recheck",message)
        self.history.append(("assistant",message))
