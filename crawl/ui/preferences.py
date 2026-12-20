"""Application preferences shared across projects."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGroupBox, QLabel,
                               QMessageBox, QPushButton, QVBoxLayout)

from .. import local_model
from .assistant_dialog import Job


class Preferences(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("EasyCrawl Preferences")
        self.setMinimumWidth(430)
        self.job = None
        layout = QVBoxLayout(self)
        group = QGroupBox("Local assistant")
        layout.addWidget(group)
        box = QVBoxLayout(group)
        box.addWidget(QLabel("Qwen3 8B"))
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        description = QLabel("Chat runs on this computer. The optional model is shared across "
                             "projects. You can compare files without it.")
        description.setWordWrap(True)
        box.addWidget(description)
        self.manage = QPushButton()
        self.manage.setAutoDefault(False)
        self.manage.clicked.connect(self.manage_model)
        box.addWidget(self.manage, 0, Qt.AlignLeft)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        if self.job:
            return
        installed = local_model.ready()
        self.manage.setVisible(local_model.SUPPORTED)
        self.manage.setEnabled(True)
        self.manage.setText("Remove model…" if installed else "Download model…")
        if not local_model.SUPPORTED:
            self.status.setText("Local chat currently requires Windows x64.")
        elif installed:
            self.status.setText("Installed · 5.03 GB")
        else:
            self.status.setText("Not installed · 5.1 GB download")

    def manage_model(self):
        if self.job:
            self.job.requestInterruption()
            self.manage.setEnabled(False)
            self.status.setText("Cancelling download…")
            return
        if local_model.ready():
            chat = self.parent().assistant_dialog
            if chat and chat.job:
                QMessageBox.information(self, "Assistant busy", "Wait for the current request or stop it in chat.")
                return
            if QMessageBox.question(self, "Remove local model?",
                    "Remove Qwen3 8B for all projects on this computer? Your projects and preferences will be kept.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if chat:
                chat.stop()
            try:
                local_model.MODEL.unlink()
            except OSError as exc:
                QMessageBox.warning(self, "Could not remove model", str(exc))
            self.sync()
        elif QMessageBox.question(self, "Download local assistant?",
                "Download Qwen3 8B from Hugging Face and llama.cpp from GitHub (about 5.1 GB)? "
                "The download continues if you close Preferences.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.manage.setText("Cancel download")
            self.status.setText("Starting download…")
            self.job = Job(local_model.install)
            self.job.status.connect(self.status.setText)
            self.job.finished.connect(self.finished_download)
            self.job.start()

    def finished_download(self):
        job = self.job
        self.job = None
        self.sync()
        if job.error and not job.isInterruptionRequested():
            self.status.setText("Download failed. " + job.error)
            if not self.isVisible():
                self.parent().statusBar().showMessage("Assistant download failed. Retry in Preferences.", 8000)
        elif local_model.ready():
            self.parent().statusBar().showMessage("Local assistant ready.", 5000)
        job.deleteLater()

    def sync(self):
        self.refresh()
        chat = self.parent().assistant_dialog
        if chat:
            chat.refresh_model()

    def shutdown(self):
        if self.job:
            self.job.requestInterruption()
            self.job.wait()
