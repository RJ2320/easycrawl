"""Floating project chat. Model output is data, never executable instructions."""
import copy
import uuid
import hashlib
import html
import re
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QSettings
from PySide6.QtGui import QColor, QIcon, QPen, QPainterPath, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor, QPixmap, QImage
from PySide6.QtWidgets import (
    QDialog, QMenu, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QTextBrowser, QPlainTextEdit,
)

from ..timing import frames_to_tc
from .. import vision, chat_history, assistant, ingest, local_model, assistant_tools as tools


def composer_icon(frame=False):
    image = QPixmap(48, 48)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(QColor("#deefff"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if frame:
        painter.drawRoundedRect(2, 4, 20, 14, 2, 2)
        painter.drawLine(9, 21, 15, 21)
        painter.drawLine(12, 18, 12, 21)
    else:
        clip = QPainterPath()
        clip.moveTo(20, 11)
        clip.lineTo(11, 20)
        clip.cubicTo(5, 26, -2, 18, 4, 12)
        clip.lineTo(13, 3)
        clip.cubicTo(17, -1, 23, 4, 19, 8)
        clip.lineTo(10, 17)
        clip.cubicTo(8, 19, 5, 16, 7, 14)
        clip.lineTo(15, 6)
        painter.drawPath(clip)
    painter.end()
    return QIcon(image)


class Composer(QPlainTextEdit):
    returnPressed = Signal()
    pasted = Signal(QImage)

    def __init__(self):
        super().__init__()
        self.setTabChangesFocus(True)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.setToolTip("Enter sends · Shift+Enter adds a line · Ctrl+V pastes text or an image")
        self.document().documentLayout().documentSizeChanged.connect(self.adjust_height)
        self.adjust_height()

    def adjust_height(self):
        lines = min(5, max(1, self.document().lineCount()))
        self.setFixedHeight(lines * self.fontMetrics().lineSpacing() + 20)

    def text(self):
        return self.toPlainText()

    def setText(self, value):
        self.setPlainText(value)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Enter, Qt.Key_Return):
            if event.modifiers() & Qt.ShiftModifier:
                self.insertPlainText("\n")
            else:
                self.returnPressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def canInsertFromMimeData(self, data):
        return data.hasImage() or super().canInsertFromMimeData(data)

    def insertFromMimeData(self, data):
        if data.hasImage():
            image = data.imageData()
            if isinstance(image, QPixmap):
                image = image.toImage()
            if isinstance(image, QImage) and not image.isNull():
                self.pasted.emit(image.copy())
                return
        super().insertFromMimeData(data)


class Transcript(QTextBrowser):
    """One selectable block per message, including during streaming."""
    cells = re.compile(r"\b([BCD][1-9]\d{0,5})\b|\brow\s+([1-9]\d{0,5})\b", re.I)

    def __init__(self):
        super().__init__(openLinks=False, openExternalLinks=False)
        self.document().setDocumentMargin(13)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def paintEvent(self, event):
        # Draw only the visible user bubbles, using Qt's actual wrapped line bounds.
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#203d5c"))
        scroll = self.verticalScrollBar().value()
        block = self.cursorForPosition(self.viewport().rect().topLeft()).block()
        if block.previous().isValid():
            block = block.previous()
        layout = self.document().documentLayout()
        while block.isValid():
            rect = layout.blockBoundingRect(block).translated(0, -scroll)
            if rect.top() > self.viewport().height() + 10:
                break
            if block.blockFormat().alignment() & Qt.AlignRight:
                lines = block.layout()
                if lines.lineCount():
                    bounds = lines.lineAt(0).naturalTextRect()
                    for i in range(1, lines.lineCount()):
                        bounds = bounds.united(lines.lineAt(i).naturalTextRect())
                    bubble = bounds.translated(rect.topLeft()).adjusted(-11, -7, 11, 7)
                    painter.drawRoundedRect(bubble, 12, 12)
            block = block.next()
        painter.end()
        super().paintEvent(event)

    def message(self, who, text, follow=True, links=()):
        user = who == "You"
        answer = who.startswith("Assistant")
        block = QTextBlockFormat()
        block.setAlignment(Qt.AlignRight if user else Qt.AlignLeft)
        block.setLeftMargin(68 if user else 0)
        block.setRightMargin(0 if user else 16)
        block.setTopMargin(9 if who == "Checked" else 24)
        block.setBottomMargin(8 if user else 2)
        style = QTextCharFormat()
        style.setForeground(QColor("#deefff" if user else "#e8e9ec" if answer else "#afb7c4"))
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        if self.document().isEmpty():
            cursor.setBlockFormat(block)
        else:
            cursor.insertBlock(block, style)
        if not user and not answer and who != "EasyCrawl":
            text = f"{who} · {text}"
        # A line separator keeps multiline messages together in a single bubble.
        text = str(text).replace("\r\n", "\n").replace("\n", "\u2028")
        start = 0
        for m in (() if links else self.cells.finditer(text)):
            cursor.insertText(text[start:m.start()], style)
            link = QTextCharFormat(style)
            link.setAnchor(True)
            link.setAnchorHref("cell:" + (m[1].upper() if m[1] else "B"+m[2]))
            link.setForeground(QColor("#95d4ff" if user else "#70c2ff"))
            link.setFontUnderline(True)
            cursor.insertText(m[0], link)
            start = m.end()
        cursor.insertText(text[start:], style)
        for i, (target, label) in enumerate(links):
            cursor.insertText("\u2028" if not i else "   ", style)
            link = QTextCharFormat(style)
            link.setAnchor(True)
            link.setAnchorHref(target)
            link.setForeground(QColor("#95d4ff"))
            link.setFontUnderline(True)
            cursor.insertText(label, link)
        if follow:
            bar = self.verticalScrollBar()
            self.document().size()
            bar.setValue(bar.maximum())


class Job(QThread):
    status = Signal(str)
    partial = Signal(str)

    def __init__(self, task, question=""):
        super().__init__()
        self.task = task
        self.question = question
        self.explanation = False
        self.stopped = False
        self.discard = False
        self.error = ""
        self.result = None

    def run(self):
        try:
            args = (self.partial.emit,) if self.question else ()
            self.result = self.task(self.status.emit, self.isInterruptionRequested, *args)
        except Exception as exc:
            self.error = str(exc) or "Request stopped."


class AssistantDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.editor = window.sheet_editor
        self.session = local_model.Session()
        self.warmup = None
        self.ahead = None
        self.prepared = None
        self.idle = QTimer(self, singleShot=True)
        self.set_idle_minutes(QSettings("easycrawl", "Crawl").value("assistant/idleMinutes", 15, type=int))
        self.idle.timeout.connect(self.release_model)
        self.job = None
        self.setWindowTitle("EasyCrawl Assistant")
        self.resize(540, 630)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        layout.addLayout(header)
        self.state = QLabel()
        header.addWidget(self.state, 1)
        self.pulse = QLabel()
        self.pulse.setStyleSheet("color: #90bde3")
        self.pulse.setFixedWidth(32)
        header.addWidget(self.pulse)
        self.animation = QTimer(self, interval=350)
        self.animation.timeout.connect(self.animate)
        self.animation_step = 0

        def button(bar, title, slot):
            b = QPushButton(title)
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            bar.addWidget(b)
            return b

        self.clear = button(header, "New chat", self.new_chat)
        self.archive = button(header, "History", self.history_menu)
        self.archive.setToolTip("Local to this project on this computer · up to 25 chats or 512 KB. Attachments expire when you switch chats.")
        self.tracker = button(header, "Change tracker", self.show_tracker)
        self.tracker.setToolTip("See assistant edits applied to this project")
        self.chat = Transcript()
        self.chat.setAcceptDrops(False)
        self.chat.viewport().setAcceptDrops(False)
        self.chat.anchorClicked.connect(self.chat_link)
        self.chat.setStyleSheet("QTextBrowser { padding: 4px; }")
        layout.addWidget(self.chat, 1)
        self.attachment_id = ""
        self.review = None
        self.review_bar = QDialogButtonBox()
        self.apply_next = self.review_bar.addButton("Apply", QDialogButtonBox.ActionRole)
        self.skip_next = self.review_bar.addButton("Skip", QDialogButtonBox.ActionRole)
        self.exact = self.review_bar.addButton("Exact changes", QDialogButtonBox.ActionRole)
        self.exact.clicked.connect(self.show_exact)
        self.end_review = self.review_bar.addButton("Stop review", QDialogButtonBox.ActionRole)
        for control in (self.apply_next, self.skip_next, self.exact, self.end_review):
            control.setAutoDefault(False)
        self.apply_next.clicked.connect(lambda: self.decide(True))
        self.skip_next.clicked.connect(lambda: self.decide(False))
        self.end_review.clicked.connect(self.stop_review)
        review_row = QHBoxLayout()
        self.applied_status = QLabel()
        self.applied_status.setWordWrap(True)
        review_row.addWidget(self.applied_status, 1)
        review_row.addWidget(self.review_bar)
        layout.addLayout(review_row)
        self.activity = QLabel()
        self.activity.setTextFormat(Qt.RichText)
        self.activity.setWordWrap(True)
        self.activity.linkActivated.connect(self.toggle_activity)
        layout.addWidget(self.activity)
        self.action = button(layout, "Review proposed changes…", self.execute)
        self.draft_attachment = None
        self.chip = button(layout, "", self.remove_draft)
        self.chip.setAccessibleName("Remove pending attachment")
        layout.setAlignment(self.chip, Qt.AlignLeft)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.attach = button(bar, "", self.choose)
        self.frame_button = button(bar, "", lambda: None)
        for control, label in ((self.attach, "Attach file"), (self.frame_button, "Include frame")):
            control.setIcon(composer_icon(control is self.frame_button))
            control.setAccessibleName(label)
            control.setFixedSize(36, 34)
            control.setStyleSheet("QPushButton { padding: 4px; } QPushButton:checked { background: #17699c; }")
        self.frame_button.setCheckable(True)
        self.frame_button.setToolTip("Include the current crawl frame with your next message. The assistant can also request it automatically.")
        self.entry = Composer()
        self.entry.pasted.connect(self.paste_image)
        self.entry.setPlaceholderText("Ask about the credits or selected cells…")
        self.entry.returnPressed.connect(self.send)
        bar.addWidget(self.entry, 1)
        self.submit = button(bar, "Send", self.submit_clicked)
        self.stream_start = None
        self.stream_text = ""
        self.redirect = ""
        self.reset()

    def animate(self):
        self.animation_step = self.animation_step % 3 + 1
        self.pulse.setText("· " * self.animation_step)

    def activity_state(self):
        if self.job or self.warmup:
            self.animation.start()
        else:
            self.animation.stop()
            self.pulse.clear()

    def toggle_activity(self, link=""):
        expanded = link == "show"
        href, arrow = ("hide", "▾") if expanded else ("show", "▸")
        more = "  " + html.escape(" · ".join(self.checks)) if expanded else ""
        self.activity.setText(f'<a href="{href}" style="color:#a2b3c5;text-decoration:none">{arrow} Activity ({len(self.checks)})</a>{more}')
        self.activity.show()

    def say(self, who, text):
        if self.stream_start is not None:
            self.update_preview("")
        self.chat.message(who, text)

    def reset(self):
        self.history_path = None
        try:
            path = self.window.project_path
            location = chat_history.location(path) if path else None
            self.chats = chat_history.read(location)
            self.history_path = location
        except (OSError, ValueError):
            self.chats = []
        self.new_chat(self.chats[0] if self.chats else None)
        if self.window.project_path and not self.history_path:
            self.say("History", "Unable to load local history. This chat is session only.")

    def project_saved(self):
        if not self.history_path:
            if self.window.project_path:
                try:
                    path = chat_history.location(self.window.project_path)
                    chats = chat_history.read(path)
                except (OSError, ValueError):
                    return
                self.history_path = path
                self.chats.extend(chats)
                self.save_chats()
        elif self.history_path != chat_history.location(self.window.project_path):
            self.reset()

    def save_chats(self):
        try:
            chat_history.write(self.history_path, self.chats)
        except (OSError, ValueError):
            self.say("History", "Couldn’t save local chat history.")

    def remember(self, who, text):
        self.thread["messages"].append([who, text])
        self.chats = [self.thread] + [c for c in self.chats if c != self.thread]
        self.save_chats()

    def history_menu(self):
        menu = QMenu(self)
        for chat in self.chats:
            title = chat["messages"][0][1][:46].replace("&", "&&")
            action = menu.addAction(chat["date"] + "  " + title)
            action.triggered.connect(lambda checked=False, c=chat: self.new_chat(c))
        if not self.chats:
            menu.addAction("No conversations yet").setEnabled(False)
        if self.thread in self.chats:
            menu.addSeparator()
            menu.addAction("Delete current chat…", self.delete_chat)
        menu.addSeparator()
        menu.addAction("Project memory…", self.memory_dialog)
        menu.exec(self.archive.mapToGlobal(self.archive.rect().bottomLeft()))

    def delete_chat(self):
        if QMessageBox.question(self, "Delete chat", "Delete this conversation from local history?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.chats.remove(self.thread)
            self.save_chats()
            self.new_chat()

    def new_chat(self, chat=None):
        if self.job:
            self.stop()
            self.job.discard = True
        self.entry.clear()
        self.draft_attachment = None
        self.chip.hide()
        self.thread = chat or {"id": uuid.uuid4().hex, "date": datetime.now().strftime("%b %d %H:%M"),
                               "messages": []}
        self.verify_pending = None
        self.history = []
        self.frame_button.setChecked(False)
        self.reference = None
        self.path = ""
        self.source = []
        self.columns = {}
        self.pending = None
        self.stream_start = None
        self.chat.clear()
        self.activity.hide()
        for who, text in self.thread["messages"]:
            self.say(who, text)
            self.history.append(("user" if who == "You" else "assistant", text))
        if self.history:
            self.history = self.history[-19:] + [("user", "Resuming history. No previous attachments or proposals are active. Check current project data again.")]
        self.attachment_id = ""
        self.stop_review()
        self.action.hide()
        self.controls()

    def controls(self):
        self.activity_state()
        busy = self.job is not None
        for widget in (self.clear, self.archive, self.attach, self.frame_button, self.action):
            widget.setEnabled(not busy)
        for control in (self.apply_next, self.skip_next, self.end_review):
            control.setEnabled(not busy)
        self.chip.setEnabled(not busy)
        self.submit.setText("■ Stop" if busy else "Send")
        self.submit.setEnabled(True)
        self.submit.setToolTip("Esc to stop. Type and press Enter to redirect." if busy else "Send (Enter)")
        if busy and self.job.question:
            self.entry.setPlaceholderText("Type and press Enter to redirect…")
        if not busy:
            self.refresh_model()

    def refresh_model(self):
        if self.job:
            return
        ready = local_model.ready()
        visual = ready and local_model.vision_enabled()
        self.frame_button.setVisible(visual)
        self.attach.setToolTip("Attach a credit file or a PNG, JPEG or WebP reference." if visual else
                               "Attach a credit file for comparison.")
        self.state.setText("Local  ·  " + local_model.model_label() if ready else "Local chat unavailable")
        if not visual:
            self.frame_button.setChecked(False)
            if self.reference:
                self.file_link("detach")
        self.submit.setEnabled(ready or bool(self.draft_attachment))
        self.entry.setEnabled(ready)
        self.entry.setPlaceholderText("Add a message or send the attachment…" if ready and self.draft_attachment else
                                      "Ask about the credits or selected cells…" if ready else
                                      "Enable local chat in Edit → Preferences…" if local_model.SUPPORTED else
                                      "Local chat requires Windows x64 or an Apple silicon Mac")
        if ready and self.isVisible():
            self.entry.setFocus()

    def set_idle_minutes(self, minutes):
        self.idle.setInterval(max(1, min(120, minutes)) * 60000)

    def preload(self):
        if self.job or self.warmup or not local_model.ready():
            return
        self.idle.stop()
        self.warmup = Job(lambda status, cancelled: self.session.preload(cancelled))
        self.warmup.finished.connect(self.preloaded)
        self.state.setText("Loading " + local_model.model_label() + "…")
        self.activity_state()
        self.warmup.start()

    def preloaded(self):
        worker = self.sender()
        if worker is not self.warmup:
            return
        self.warmup = None
        worker.deleteLater()
        self.activity_state()
        if not self.job:
            self.idle.start()
            self.state.setText("Local  ·  " + local_model.model_label() if not worker.error
                               else "Will retry on send")

    def release_model(self):
        self.idle.stop()
        self.cancel_ahead()
        if self.ahead:
            self.ahead.wait()
            self.ahead.deleteLater()
            self.ahead = None
        if self.warmup:
            self.warmup.requestInterruption()
            self.warmup.wait()
            self.warmup.deleteLater()
            self.warmup = None
        self.session.stop()
        self.activity_state()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_model()
        self.preload()

    def show_partial(self, text):
        if self.job and not self.job.stopped and self.sender() is self.job:
            self.update_preview(text)

    def update_preview(self, text):
        cursor = QTextCursor(self.chat.document())
        cursor.movePosition(QTextCursor.End)
        bar = self.chat.verticalScrollBar()
        follow = bar.maximum() - bar.value() < 8
        if self.stream_start is not None and text and text.startswith(self.stream_text):
            tail = text[len(self.stream_text):].replace("\n", "\u2028")
            style = QTextCharFormat()
            style.setForeground(QColor("#e8e9ec"))
            cursor.insertText(tail, style)
            self.stream_text = text
            if follow:
                self.chat.document().size()
                bar.setValue(bar.maximum())
            return
        self.stream_text = text
        if self.stream_start is not None:
            cursor.setPosition(self.stream_start, QTextCursor.KeepAnchor)
            cursor.removeSelectedText()
            self.stream_start = None
        if text:
            self.stream_start = cursor.position()
            self.chat.message("Assistant", text, follow)

    def run_job(self, task, callback, question=""):
        self.cancel_ahead()
        self.idle.stop()
        self.job = Job(task, question)
        self.job.partial.connect(self.show_partial)
        self.callback = callback
        self.job.status.connect(self.state.setText)
        self.job.finished.connect(self.finish)
        self.controls()
        self.state.setText("Working locally…")
        self.job.start()

    def finish(self):
        job = self.sender()
        if job is self.ahead:
            self.ahead = None
            if not job.stopped and not job.error and job.result:
                self.prepared = (job.review_key, job.result)
            job.deleteLater()
            return
        if job is not self.job:
            return
        self.update_preview("")
        self.job = None
        self.controls()
        if job.stopped and not job.discard and job.explanation and self.review:
            self.show_explanation(self.review.current_change()[1])
        if job.stopped and job.question and not job.discard:
            self.say("Assistant", "Stopped.")
            self.remember("Assistant", "Stopped.")
            self.history.extend([("user", job.question), ("assistant", "Stopped before completion. No changes applied.")])
        if not job.stopped:
            if job.error:
                self.say("Couldn’t complete request", job.error)
                if not self.warmup:
                    self.session.stop()
            else:
                try:
                    self.callback(job.result)
                except (ValueError, OSError, RuntimeError) as exc:
                    self.say("Couldn’t complete request",str(exc))
        job.deleteLater()
        if self.redirect:
            question, self.redirect = self.redirect, ""
            self.send(question)
        if not self.job and not self.warmup:
            self.idle.start()

    def submit_clicked(self):
        if self.job:
            self.stop()
        else:
            self.send()

    def reject(self):
        if self.job:
            self.stop()
        else:
            super().reject()

    def stop(self, redirect=""):
        self.redirect = redirect
        self.idle.stop()
        if self.job:
            self.job.stopped = True
            self.job.requestInterruption()
            self.session.interrupt()
            self.state.setText("Stopping…")
        else:
            self.release_model()

    def shutdown(self):
        if self.job:
            self.stop()
            self.job.wait()
        self.release_model()

    def hideEvent(self, event):
        self.cancel_ahead()
        if self.job:
            self.stop()
        super().hideEvent(event)

    def drop_path(self, event):
        urls = event.mimeData().urls()
        if self.job or len(urls) != 1 or not urls[0].isLocalFile():
            return None
        path = urls[0].toLocalFile()
        suffix = Path(path).suffix.lower()
        supported = suffix in ingest.SHEET_SUFFIXES or (local_model.vision_enabled() and suffix in vision.IMAGE_SUFFIXES)
        if supported and event.possibleActions() & Qt.CopyAction:
            return path
        return None

    def dragEnterEvent(self, event):
        if not self.drop_path(event):
            event.ignore()
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.state.setText("Drop to attach for comparison")

    def dragLeaveEvent(self, event):
        self.refresh_model()
        event.accept()

    def dropEvent(self, event):
        path = self.drop_path(event)
        self.refresh_model()
        if not path:
            event.ignore()
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.load_file(path)

    def choose(self):
        folder = Path(self.window.project_path or ".").parent
        for candidate in (folder / "Documents", folder.parent / "Documents"):
            if candidate.is_dir():
                folder = candidate
                break
        filters = ingest.SOURCE_FILTER
        if local_model.vision_enabled():
            filters = "Credits and images (" + " ".join("*"+s for s in sorted(set(ingest.SHEET_SUFFIXES) | vision.IMAGE_SUFFIXES)) + ");;" + filters + ";;Images (*.png *.jpg *.jpeg *.webp)"
        path, _ = QFileDialog.getOpenFileName(self, "Attach file", str(folder), filters)
        if path:
            self.load_file(path)

    def attach_image(self, path, part):
        self.path, self.reference = path, part
        self.source, self.columns, self.pending = [], {}, None
        self.action.hide()
        self.show_attachment()
        self.history.append(("user", "New reference image. Ignore earlier attachments."))

    def paste_image(self, image):
        if self.job:
            self.say("Attachment", "Finish or stop this reply before pasting a screenshot.")
            return
        if not local_model.vision_enabled():
            self.say("Attachment", "Enable visual review in Preferences to paste an image.")
            return
        if image.width() * image.height() > 40000000:
            self.say("Attachment", "Use an image under 40 megapixels.")
            return
        self.queue_attachment("Pasted screenshot", image.copy())

    def queue_attachment(self, path, image=None):
        self.draft_attachment = (path, image)
        name = Path(path).name
        label = self.chip.fontMetrics().elidedText(name, Qt.ElideMiddle, max(120, self.width()-110))
        self.chip.setText(label.replace("&", "&&") + "    ×")
        self.chip.setToolTip(f"{name}\nRemove before sending")
        self.chip.show()
        self.refresh_model()

    def remove_draft(self):
        self.draft_attachment = None
        self.chip.hide()
        self.refresh_model()

    def load_file(self, path):
        if Path(path).suffix.lower() in vision.IMAGE_SUFFIXES and not local_model.vision_enabled():
            self.say("Attachment", "Image references require a vision model. Install the assistant in Preferences.")
            return
        self.queue_attachment(path)

    def send_attachment(self, question):
        path, image = self.draft_attachment
        columns = {}
        is_image = image is not None or Path(path).suffix.lower() in vision.IMAGE_SUFFIXES

        def read(progress, cancelled):
            if not is_image:
                return assistant.source_lines(path, columns)
            if image is None:
                return vision.reference(path)
            from PIL import Image
            rgba = image.convertToFormat(QImage.Format_RGBA8888)
            pil = Image.frombytes("RGBA", (rgba.width(), rgba.height()), bytes(rgba.constBits()))
            return vision.image_part(pil)

        def loaded(source):
            if not source:
                self.say("Empty file", "No readable text found.")
                return
            self.remove_draft()
            if question and self.entry.text().strip() == question:
                self.entry.clear()
            if is_image:
                self.attach_image(path, source)
                if question:
                    self.send(question)
                return
            self.reference = None
            self.path, self.source, self.columns = path, source, columns
            self.history.append(("user", "New attachment. Disregard previous comparison results."))
            self.action.hide()
            self.show_attachment()
            if question:
                self.send(question)
                return
            if columns:
                edits = assistant.word_changes(self.editor.rows(), source, columns)
                self.say("Assistant", f"I found {len(edits)} proposed edit{'s' if len(edits)!=1 else ''}. "
                         "Choose Review one by one to see each change in the crawl. "
                         "Differences includes skipped notes and artwork references.")
            else:
                self.say("File attached", "Differences shows the full text comparison. Review edits opens the importer.")
            self.controls()

        self.run_job(read, loaded)

    def show_attachment(self):
        self.stop_review()
        self.pending = None
        self.attachment_id = uuid.uuid4().hex
        commands = []
        if self.columns:
            commands.extend([("step", "Review one by one"), ("review", "Review all")])
            if local_model.ready():
                commands.append(("inspect", "Ask Gemma" if local_model.gemma_installed() else "Ask AI"))
        elif self.source:
            commands.append(("review", "Review edits"))
        if self.source:
            commands.append(("diff", "Differences"))
        commands.append(("detach", "Remove"))
        self.chat.message("You", Path(self.path).name,
                          links=[(f"attachment:{self.attachment_id}/{key}", title) for key,title in commands])

    def chat_link(self, url):
        if url.scheme() == "cell":
            self.locate(url.path())
        elif url.scheme() == "attachment":
            token, _, command = url.path().partition("/")
            if token == self.attachment_id and token:
                self.file_link(command)
            else:
                self.say("Attachment", "This attachment is no longer active. Attach it again to review it.")

    def file_link(self, link):
        if self.job or not self.path:
            return
        if link == "inspect":
            self.send("Which changes or skipped Word paragraphs need a closer look? Check for moved credits, "
                      "possible production notes and missing names. Explain briefly without proposing edits.", read_only=True)
        elif link == "step":
            self.start_review(self.capture())
        elif link == "diff":
            self.show_diff()
        elif link == "review":
            self.stop_review()
            self.revise()
        elif link == "detach":
            self.attachment_id = ""
            self.stop_review()
            self.say("Attachment", "Removed " + Path(self.path).name)
            self.reference = None
            self.path, self.source, self.columns = "", [], {}
            self.pending = None
            self.action.hide()
            self.history.append(("user", "Attachment removed. Ignore earlier file comparisons."))

    def show_tracker(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Change tracker")
        dialog.resize(650,480)
        layout = QVBoxLayout(dialog)
        info = QLabel("Click a change to select the current cell and center it in the crawl preview.")
        info.setWordWrap(True)
        layout.addWidget(info)
        search = QLineEdit()
        search.setPlaceholderText("Filter by name, row or setting…")
        layout.addWidget(search)
        items = QListWidget()
        items.setWordWrap(True)
        items.setSpacing(4)
        layout.addWidget(items)
        for entry in tools.tracked_edits(self.window.project, self.editor.rows()):
            stamp = datetime.fromisoformat(entry["time"]).astimezone().strftime("%b %d, %Y · %I:%M %p")
            target = entry["cell"]
            item = QListWidgetItem((target or "No matching cell") + "  ·  " + stamp + "\n" + entry["edit"])
            item.setData(Qt.UserRole, target)
            if not target:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip("Project-wide change, removed credit or no unique match.")
            items.addItem(item)
        if not items.count():
            items.addItem("No assistant edits recorded yet. Suggestions appear here only after you apply them.")
            search.hide()
        def navigate(item):
            target = item.data(Qt.UserRole)
            if target:
                self.locate(target)
                dialog.raise_()
                items.setFocus()
        items.itemClicked.connect(navigate)
        items.itemActivated.connect(navigate)
        def filter_items(value):
            for i in range(items.count()):
                item = items.item(i)
                item.setHidden(value.casefold() not in item.text().casefold())
        search.textChanged.connect(filter_items)
        note = QLabel("Saved with the project’s version snapshots. Deleting a snapshot removes its entries.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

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
            p = self.window.project
            previous = len(p.snapshots)
            found = self.window.update_from_sheet(self.path)
            if found and len(p.snapshots) > previous:
                accepted = [e for e in found if e.accepted]
                p.snapshots[-1]["assistant_edits"] = [e.describe() for e in accepted]
                p.snapshots[-1]["assistant_targets"] = tools.revision_targets(accepted, self.editor.rows())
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
        p = tools.project_copy(self.window.project, self.editor.rows())
        cells = sorted((i.row(),i.column()) for i in self.editor.table.selectedIndexes())
        win = self.window
        path = str(win.project_path or "")
        live = dict(project_name=Path(path).name if path else "Untitled", project_path=path or None,
                    unsaved_changes=getattr(win, "_unsaved", None),
                    attachment=Path(self.path).name if self.path else None)
        desk = tools.Desk(p, cells, self.source, self.columns, live=live)
        if win.build is not None and win.build.crawl.source_rows == p.rows:
            desk.build = win.build
        if hasattr(win, "preview"):
            panel = win.preview
            view = panel.view
            frame = panel.slider.value()
            preview = dict(frame=frame, timecode=frames_to_tc(frame, panel.fps),
                           playing=panel.play.isChecked(), selected_logos=sorted(
                               set(view.selection) | ({view.selected} if view.selected else set())),
                           guides=dict(action_safe=view.show_safe, title_safe=view.show_title_safe,
                                       ratios=list(view.ratio_guides)),
                           available=win.build is not None and not view.busy)
            if preview["available"]:
                top = (frame - view.head) * view.speed - view.height_px
                preview["visible"] = [
                    dict(row=r.row, label=r.label, target=r.target,
                         frame_bounds_px=[r.box[0],r.box[1]-top,r.box[2],r.box[3]-top])
                    for r in view.hit_regions if r.box[3] > top and r.box[1] < top + view.height_px
                    and r.box[2] > 0 and r.box[0] < view.width_px]
            live["active_tab"] = win.tabs.tabText(win.tabs.currentIndex())
            if win.preview_stack.currentIndex() == 1:
                canvas = win.logo_workspace.view
                preview = dict(mode="Arrange logos", selected_logos=sorted(canvas.selection),
                               block_logos=[lg.label for lg in canvas.logos])
            live["preview"] = preview
        return desk

    def current(self, desk):
        current = self.window.project.to_dict()
        current["rows"] = self.editor.rows()
        if current != desk.p.to_dict() or self.source != desk.source:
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

    def send(self, question="", *, read_only=False):
        if self.job:
            draft = self.entry.text().strip()
            if (self.job.question or self.job.explanation) and 0 < len(draft) <= 4000 and not self.redirect:
                self.entry.clear()
                self.stop(draft)
            return
        draft = not question
        question = question or self.entry.text().strip()
        if len(question) > 4000:
            self.state.setText("Please shorten to 4,000 characters")
            return
        if draft and self.draft_attachment:
            self.send_attachment(question if local_model.ready() else "")
            return
        if not local_model.ready():
            self.refresh_model()
            return
        if not question:
            return
        self.activity.hide()
        self.action.hide()
        if draft:
            self.entry.clear()
        if not self.warmup:
            self.idle.start()
        self.say("You", question)
        self.remember("You", question)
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
                self.say("Memory","No space left. Use History → Project memory to shorten the saved preferences.")
            else:
                QSettings("easycrawl", "Crawl").setValue(key,note)
                self.say("Memory","Saved for this project. You can edit or clear it in History → Project memory.")
            return
        if not self.frame_button.isChecked() and not self.reference:
            fact = tools.quick_fact(question, self.window.project, self.window.build,
                                    self.window.project_path, getattr(self.window, "_unsaved", None))
            if fact:
                self.say("Assistant", fact)
                self.remember("Assistant", fact)
                self.history = (self.history + [("user", question), ("assistant", fact)])[-20:]
                return
        if self.review and not self.applied and not read_only and not self.frame_button.isChecked():
            self.ask_review(question)
            return
        self.general_question(question, read_only)

    def general_question(self, question, read_only=False):
        desk = self.capture()
        if self.applied:
            desk.live["just_applied"] = self.applied["details"]
            read_only = True
        else:
            self.stop_review()
        if not read_only and desk.columns and tools.requests_word_review(question):
            self.history.append(("user", question))
            self.start_review(desk)
            return
        if local_model.vision_enabled():
            desk.vision = True
            desk.reference = self.reference
            desk.include_frame = self.frame_button.isChecked()
            self.frame_button.setChecked(False)
        history, memory = list(self.history), self.memory()

        def answered(reply):
            if not self.current(desk):
                return
            if read_only:
                reply.actions = []
                reply.jump = ""
            self.prepare_next()
            navigation = f"\nGo to {reply.jump}" if reply.jump else ""
            word_review = len(reply.actions) == 1 and reply.actions[0].get("action") == "revision"
            if word_review:
                self.history.append(("user", question))
                self.start_review(desk, reply.actions[0].get("ids"))
                return
            self.say("Assistant · proposed edits" if reply.actions else "Assistant", reply.text + navigation)
            if reply.calls:
                self.checks = list(dict.fromkeys(reply.calls))
                self.toggle_activity()
            self.remember("Assistant", reply.text + navigation)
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


        self.run_job(lambda status, cancelled, preview: desk.converse(
            self.session, question, history, memory, status, cancelled, preview), answered, question)

    def cancel_ahead(self):
        self.prepared = None
        if self.ahead and not self.ahead.stopped:
            self.ahead.stopped = True
            self.ahead.requestInterruption()
            self.session.interrupt()

    def prepare_next(self):
        review = self.review
        if (not review or review.index+1 >= len(review.ids) or self.job or self.ahead
                or self.prepared or not local_model.ready() or not self.isVisible()):
            return
        # Compute only the next prompt, never stage or apply a speculative edit.
        following = copy.copy(review)
        following.index += 1
        facts = following.review_facts()
        self.ahead = Job(self.explanation_task(facts))
        self.ahead.review_key = (review, following.index, facts)
        self.ahead.finished.connect(self.finish)
        self.ahead.start()

    def explanation_task(self, facts):
        def explain(status, cancelled):
            try:
                return tools.WordReview.ask_about(facts, self.session, "", [], cancelled)[0]
            except (ValueError, OSError, RuntimeError, TypeError):
                return facts["exact_summary"]
        return explain

    def stop_review(self):
        self.cancel_ahead()
        self.applied = None
        self.applied_status.hide()
        self.review = None
        self.review_bar.hide()

    def start_review(self, desk, ids="all"):
        self.stop_review()
        self.action.hide()
        if not desk.revisions:
            self.say("Assistant", "No proposed text edits remain. Check Differences for notes and artwork.")
            return
        try:
            self.review = tools.WordReview(desk, ids)
        except ValueError as exc:
            self.say("Review", str(exc))
            return
        self.show_change()

    def show_change(self):
        review = self.review
        if review.finished:
            count = len(review.accepted)
            message = f"Review complete. {count} applied, {review.index-count} skipped."
            if count:
                message += " Save the project to keep these changes."
            self.stop_review()
            self.say("Assistant", message)
            self.remember("Assistant", message)
            return
        target, fallback = review.current_change()
        self.applied = None
        self.applied_status.hide()
        self.skip_next.show()
        self.apply_next.setText("Apply")
        self.review_bar.show()
        self.locate(target)
        if not local_model.ready():
            self.show_explanation(fallback)
            return

        facts = review.review_facts()
        key = (review, review.index, facts)
        if self.prepared and self.prepared[0] == key:
            _, explanation = self.prepared
            self.prepared = None
            self.show_explanation(explanation)
            return
        if self.ahead and not self.ahead.stopped and self.ahead.review_key == key:
            # Promote an in-flight request without reissuing it.
            self.idle.stop()
            self.job, self.ahead = self.ahead, None
            self.callback = self.show_explanation
            self.controls()
        else:
            self.run_job(self.explanation_task(facts), self.show_explanation)
        self.job.explanation = True
        self.state.setText("Reading the change…")

    def show_explanation(self, explanation):
        review = self.review
        if not review:
            return
        if not self.current(review.live):
            self.stop_review()
            return
        target, _ = review.current_change()
        message = f"{explanation}\n\n{target} · {review.index+1} of {len(review.ids)}"
        self.say("Assistant", message)
        self.remember("Assistant", message)
        self.history.append(("assistant", "Pending review: " + message))
        self.prepare_next()

    def show_exact(self):
        if self.review:
            box = QMessageBox(self)
            box.setWindowTitle("Exact changes")
            box.setTextFormat(Qt.PlainText)
            box.setText(self.applied["details"] if self.applied else self.review.details())
            box.exec()

    def ask_review(self, question):
        review = self.review
        if not self.current(review.live):
            self.stop_review()
            return
        history = list(self.history)

        def answer(result):
            if self.review is not review or not self.current(review.live):
                self.stop_review()
                return
            text, keep = result
            if text is None:
                self.general_question(question)
                return
            if keep is not None:
                retained = review.customize(keep)
                if retained:
                    text = "I’ll keep " + " · ".join(retained) + "."
                else:
                    text = "I’ve restored the original proposal."
                text += "\n" + review.current_change()[1]
            self.say("Assistant", text)
            self.remember("Assistant", text)
            self.history.extend([("user",question), ("assistant",text)])
            self.prepare_next()

        self.run_job(lambda status, cancelled, preview: review.assist(
            self.session, question, history, cancelled), answer, question)

    def decide(self, apply):
        review = self.review
        if self.job or not review:
            return
        if not self.current(review.live):
            self.stop_review()
            return
        if self.applied:
            if not apply:
                return
            review.accepted.append(review.number)
        elif apply:
            plan = review.proposal()
            details = review.details()
            rows = plan.desk.rows
            link = plan.revision_links[-1]
            # Moves and insertions are checked at their destination. A removal
            # leaves the nearest surviving row as the visual reference.
            target = link["cell"] if link else (
                tools.address(min(review.current_edit().start, len(rows)-1), 0) if rows else "")
            self.commit(review.live, plan, reviewing=True)
            review.live = self.capture()
            self.applied = dict(target=target, rows=rows, details=details)
            self.skip_next.hide()
            self.apply_next.setText("Done" if review.index+1 == len(review.ids) else "Next")
            self.applied_status.setText("Checking preview…")
            self.applied_status.show()
            if target:
                self.locate(target)
            message = "Applied." if not link else f"Applied at {target}."
            if not link and target:
                message = f"Removed. Showing the remaining credits near {target}."
            self.say("EasyCrawl", message)
            self.remember("EasyCrawl", message)
            if self.window.build and self.window.build.crawl.source_rows == rows:
                self.check_applied(self.window.build)
            return
        else:
            decision = "Skipped. I left this one as it was."
            self.say("EasyCrawl", decision)
            self.remember("EasyCrawl", decision)
            self.history.append(("assistant", "The user skipped this change."))
        review.index += 1
        self.show_change()

    def check_applied(self, build):
        expected = self.applied["rows"]
        if self.editor.rows() != expected or build.crawl.source_rows != expected:
            self.applied_status.setText("Check changes")
            self.applied_status.setToolTip("The spreadsheet or rebuilt crawl differs from the approved rows.")
            return
        self.applied_status.setText("✓ Verified")
        self.applied_status.setToolTip("The spreadsheet and rebuilt crawl use the approved credit rows.")
        if self.applied["target"]:
            self.window.seek_row(int(self.applied["target"][1:]))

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
        preview = buttons.button(QDialogButtonBox.Ok)
        def update_count():
            count = sum(items.item(i).checkState()==Qt.Checked for i in range(items.count()))
            preview.setEnabled(count>0)
            preview.setText(f"Preview selected ({count})")
        items.itemChanged.connect(update_count)
        update_count()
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
        buttons.button(QDialogButtonBox.Apply).setText("Apply to open project")
        buttons.button(QDialogButtonBox.Apply).clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        if dialog.exec() and self.current(desk):
            self.commit(desk,plan)

    def commit(self, desk, plan, reviewing=False):
        win = self.window
        p = win.project
        proposed = plan.desk.p
        if proposed.to_dict() == desk.p.to_dict():
            self.say("Change tracker", "Those settings already match. No changes were made.")
            return
        snapshot = p.create_snapshot("Before assistant changes",rows=desk.rows)
        win.tabs.setCurrentWidget(self.editor)
        self.verify_pending = None if reviewing else (desk, plan.desk)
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
        snapshot["assistant_edits"] = list(plan.labels)
        snapshot["assistant_targets"] = (plan.revision_links if plan.revision_links is not None else
                                         [tools.anchor(p.rows,t) for t in plan.targets])
        self.action.hide()
        message = "Applied to the open project. Press Ctrl+S to save. Checking the rebuilt crawl…"
        if not reviewing:
            self.say("EasyCrawl",message)
        self.remember("EasyCrawl", "Applied after approval: " + "; ".join(plan.labels))
        self.history.append(("assistant","Applied after approval: "+ "; ".join(plan.labels)))
        if not reviewing and plan.targets and plan.targets[0]:
            win.seek_row(int(plan.targets[0][1:]))

    def on_rebuilt(self, build):
        if self.applied:
            self.check_applied(build)
        elif self.review and self.editor.rows() == self.review.live.rows:
            target, _ = self.review.current_change()
            self.window.seek_row(int(target[1:]))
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
