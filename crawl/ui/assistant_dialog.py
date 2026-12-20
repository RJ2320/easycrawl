"""Floating project chat. Model output is data, never executable instructions."""
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTextEdit, QVBoxLayout,
)

from .. import assistant, ingest, local_model, changes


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
        self.chat = QTextEdit(readOnly=True)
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
        self.action = button(layout, "Review edit…", self.execute)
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
        self.chat.insertPlainText(f"{who}\n{text}\n\n")
        self.chat.ensureCursorVisible()

    def reset(self):
        self.stop()
        self.history = []
        self.path = ""
        self.source = []
        self.columns = {}
        self.pending = None
        self.chat.clear()
        self.file.clear()
        self.action.hide()
        self.say("EasyCrawl  ·  Local chat",
                 "Ask about your current credits, jump to a row or propose a text edit. "
                 "Attach a revised document to compare it with this sheet.\n\n"
                 "Try “Who is credited under Music?” or “Take me to Special Thanks.”\n\n"
                 "Check suggestions against Differences before applying. Chat stays in memory.")
        self.controls()

    def controls(self):
        busy = self.job is not None
        for widget in (self.clear, self.manage, self.attach, self.entry, self.submit, self.action):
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
                self.callback(job.result)
        job.deleteLater()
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
            self.history.clear()
            self.action.hide()
            self.file.setText(Path(path).name + "  ·  " + str(len(source)) + " nonblank lines")
            if columns:
                edits = assistant.word_changes(self.editor.rows(), source, columns)
                self.say("Word comparison", f"{len(edits)} proposed edits. Review revision shows exact names and rows. "
                         "Check Differences for skipped material, including logo references and production notes.")
            else:
                self.say("File attached", "Differences shows the full text comparison. Review revision opens the importer.")
            self.entry.setText("Compare the attachment with this crawl. Summarize the credit changes.")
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
        rows = self.editor.rows()
        if not any(any(r) for r in rows):
            self.say("Review", "Open an existing crawl first or use File → Import for a new document.")
            return
        if self.window.project.hidden_rows:
            self.say("Review", "Use the standard revision tool for projects with hidden rows.")
            return
        edits = assistant.word_changes(rows, self.source, self.columns)
        if not edits:
            self.say("Review", "No suggested text edits. Check Differences for artwork, notes and skipped sections.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Review Word revision")
        dialog.resize(720, 510)
        box = QVBoxLayout(dialog)
        note = QLabel("Select edits to apply. Artwork and likely instructions are skipped. "
                      "Check Differences for the full text. Double-click an edit to locate it.")
        note.setWordWrap(True)
        box.addWidget(note)
        items = QListWidget()
        items.setWordWrap(True)
        box.addWidget(items)
        for edit in edits:
            item = QListWidgetItem(edit.describe())
            item.setCheckState(Qt.Unchecked)
            items.addItem(item)
        items.itemDoubleClicked.connect(lambda item: self.window.jump_to_finding(
            min(len(rows), edits[items.row(item)].start+1)))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Apply selected")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        if not dialog.exec() or self.editor.rows() != rows:
            return
        for i, edit in enumerate(edits):
            edit.accepted = items.item(i).checkState() == Qt.Checked
        accepted = [e for e in edits if e.accepted]
        if accepted:
            project = self.window.project
            project.create_snapshot("Before Word revision", rows=rows)
            incoming, _, _ = changes.apply(rows, accepted)
            self.editor.apply_update(incoming, accepted)
            self.say("Applied", changes.summary(accepted) + ". Snapshot created. Save when ready.")
            self.action.hide()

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
        rows = self.editor.rows()
        cells = sorted((i.row(), i.column()) for i in self.editor.table.selectedIndexes())
        selected = ", ".join(f"{'BCD'[c]}{r+1}" for r, c in cells)
        report = assistant.compare(rows, self.source) if self.path else ""
        if self.columns and any(any(r) for r in rows):
            edits = assistant.word_changes(rows, self.source, self.columns)
            report = ("Word review: summarize only these proposed edits, one bullet per edit. Include ALL old and new names verbatim. "
                      "Logo blocks and instructions excluded. Do not infer artwork changes. "
                      "The full raw comparison is available under Differences.\n"
                      + changes.report(edits))
        project = self.window.project
        details = f"{project.timing} • {project.look.width}x{project.look.height}"
        if self.window.build:
            details += " Review: " + str([str(f) for f in self.window.build.findings])
        try:
            prompts = assistant.messages(rows, selected, details, self.history, question, report)
        except ValueError as exc:
            self.say("Local model", str(exc))
            return

        def answered(answer):
            body, action = assistant.proposal(answer, rows, cells)
            if "plain text. Do not output JSON" in prompts[0]["content"] and action:
                action = None
                body = "Please rephrase your question."
            self.history.extend([("user", question), ("assistant", answer)])
            self.history = self.history[-6:]
            self.say("Assistant", body or (action[2] if action else "Please try rephrasing."))
            if action:
                self.pending = rows, action
                self.action.setText(action[2] if action[0] == "jump" else "Review proposed edit…")
                self.action.show()

        self.run_job(lambda progress, cancelled: self.session.ask(prompts, cancelled), answered)

    def execute(self):
        rows, (kind, value, label) = self.pending
        self.action.hide()
        if self.editor.rows() != rows:
            self.say("Sheet changed", "Ask again to use the latest rows.")
            return
        if kind == "jump":
            self.editor.table.setCurrentCell(value-1, 0)
            self.window.jump_to_finding(value)
            return
        confirm = QMessageBox(QMessageBox.Question, "Apply to current credits?", label,
                              QMessageBox.Yes | QMessageBox.No, self)
        confirm.setTextFormat(Qt.PlainText)
        confirm.setDefaultButton(QMessageBox.No)
        if confirm.exec() != QMessageBox.Yes or self.editor.rows() != rows:
            return
        self.window.project.create_snapshot("Before assistant edit", rows=rows)
        self.window.tabs.setCurrentWidget(self.editor)
        if kind == "replace":
            self.editor._set_cells(value)
        elif kind == "format":
            opts, cells = value
            self.editor.apply_cell_format(opts, cells=cells)
        self.say("Applied", "Snapshot created. Use Credits undo to revert.")
