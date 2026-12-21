"""Application preferences shared across projects."""
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QSettings
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QGroupBox, QLabel, QFileDialog, QHBoxLayout, QCheckBox, QSpinBox,
                               QMessageBox, QPushButton, QVBoxLayout)

from .. import local_model
from .assistant_dialog import Job


PROMPTED = "assistant/setupOffered"
FOLDER = "assistant/modelFolder"
VISION = "assistant/useVision"


class ModelSetup(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("EasyCrawl · Optional local assistant")
        self.setMinimumWidth(470)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Download Qwen3-VL 8B for chat and visual review?</b>"))
        intro = QLabel("Chat runs on this computer. Download about 6.22 GB from Hugging Face "
                       "and GitHub once for all projects. You can use EasyCrawl while it downloads.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        group = QGroupBox("Model location · 6.19 GB")
        layout.addWidget(group)
        box = QVBoxLayout(group)
        self.path = QLabel()
        self.path.setTextFormat(Qt.PlainText)
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.path)
        choices = QHBoxLayout()
        box.addLayout(choices)
        default = QPushButton("With EasyCrawl" if getattr(sys, "frozen", False)
                              else "Default location")
        default.clicked.connect(lambda: self.select(local_model.default_folder()))
        choices.addWidget(default)
        browse = QPushButton("Choose folder…")
        browse.clicked.connect(self.browse)
        choices.addWidget(browse)
        last = QSettings("easycrawl", "Crawl").value("assistant/pendingFolder", "")
        self.select(last or (local_model.MODEL.parent if local_model.text_installed() else local_model.default_folder()))
        note = QLabel("The engine stays in local app data. Choose the same folder to resume a download. Skip to continue "
                      "without chat. You can install it later in Edit → Preferences.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QDialogButtonBox()
        skip = buttons.addButton("Skip for now", QDialogButtonBox.RejectRole)
        buttons.addButton("Download Qwen", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        skip.setDefault(True)
        skip.setFocus()

    def select(self, folder):
        self.folder = Path(folder)
        self.path.setText(str(self.folder))

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose model storage", str(self.folder))
        if folder:
            self.select(folder)


def choose_folder(parent=None):
    dialog = ModelSetup(parent)
    return dialog.folder if dialog.exec() == QDialog.Accepted else None


def first_launch(settings):
    if not local_model.SUPPORTED:
        return None
    saved = settings.value(FOLDER, "")
    if saved and Path(saved).is_absolute():
        local_model.MODEL = Path(saved) / local_model.MODEL_NAME
    local_model.VISION_ENABLED = settings.value(VISION, True, type=bool) or not local_model.text_installed()
    if settings.value(PROMPTED, False, type=bool):
        return None
    folder = None if local_model.ready() else choose_folder()
    settings.setValue(PROMPTED, True)
    return folder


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
        self.model_name = QLabel()
        box.addWidget(self.model_name)
        self.vision = QCheckBox("Use vision for layout and image review")
        self.vision.clicked.connect(self.switch_model)
        box.addWidget(self.vision)
        self.upgrade = QPushButton("Add visual review…")
        self.upgrade.clicked.connect(self.choose_download)
        box.addWidget(self.upgrade, 0, Qt.AlignLeft)
        idle_row = QHBoxLayout()
        idle_row.addWidget(QLabel("Unload model after inactivity"))
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 120)
        self.minutes.setSuffix(" min")
        self.minutes.setValue(QSettings("easycrawl", "Crawl").value("assistant/idleMinutes", 15, type=int))
        self.minutes.setToolTip("A longer timeout keeps replies fast but holds GPU memory, even with chat closed.")
        self.minutes.valueChanged.connect(self.set_timeout)
        idle_row.addWidget(self.minutes)
        box.addLayout(idle_row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        description = QLabel("Chat runs on this computer. The optional model is shared across "
                             "projects. You can compare files without it.")
        description.setWordWrap(True)
        box.addWidget(description)
        self.release = QPushButton("Free model memory")
        self.release.clicked.connect(self.release_memory)
        self.release.setToolTip("Unload Qwen now. It will reload on the next request.")
        box.addWidget(self.release, 0, Qt.AlignLeft)
        group.setVisible(local_model.SUPPORTED)
        if not local_model.SUPPORTED:
            notice = QLabel("Local AI chat currently requires Windows x64. Credit imports, revision review and exports are available without it.")
            notice.setWordWrap(True)
            layout.addWidget(notice)
        self.manage = QPushButton()
        self.manage.setAutoDefault(False)
        self.manage.clicked.connect(self.manage_model)
        box.addWidget(self.manage, 0, Qt.AlignLeft)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
        self.refresh()

    def release_memory(self):
        chat = self.parent().assistant_dialog
        if chat and chat.job:
            QMessageBox.information(self, "Assistant busy", "Stop the active request first.")
            return
        if chat:
            chat.release_model()
        self.status.setText("Model unloaded. The next request will reload it.")

    def set_timeout(self, minutes):
        QSettings("easycrawl", "Crawl").setValue("assistant/idleMinutes", minutes)
        if self.parent().assistant_dialog:
            self.parent().assistant_dialog.set_idle_minutes(minutes)

    def switch_model(self, enabled):
        chat = self.parent().assistant_dialog
        if chat and chat.job:
            QMessageBox.information(self, "Assistant busy", "Stop the current request before switching models.")
        else:
            if chat:
                chat.stop()
            local_model.VISION_ENABLED = enabled
            QSettings("easycrawl", "Crawl").setValue(VISION, enabled)
        self.sync()

    def refresh(self):
        if self.job:
            return
        installed = local_model.ready()
        self.model_name.setText(local_model.model_label())
        self.vision.setVisible(local_model.vision_installed() and local_model.text_installed())
        self.vision.setChecked(local_model.vision_enabled())
        self.upgrade.setVisible(installed and not local_model.vision_installed())
        self.release.setVisible(installed)
        self.manage.setVisible(local_model.SUPPORTED)
        self.manage.setEnabled(True)
        self.manage.setText("Remove model…" if installed else "Download model…")
        if not local_model.SUPPORTED:
            self.status.setText("Local chat currently requires Windows x64.")
        elif installed:
            size = "6.19" if local_model.vision_enabled() else "5.03"
            self.status.setText(f"Installed · {size} GB\n{local_model.MODEL.parent}")
        else:
            pending = QSettings("easycrawl", "Crawl").value("assistant/pendingFolder", "")
            self.status.setText("Not installed · 6.22 GB download")
            if pending:
                self.manage.setText("Resume download…")

    def manage_model(self):
        if self.job:
            self.cancelled = True
            self.job.requestInterruption()
            self.manage.setEnabled(False)
            self.status.setText("Cancelling download…")
            return
        if local_model.ready():
            chat = self.parent().assistant_dialog
            if chat and chat.job:
                QMessageBox.information(self, "Assistant busy", "Wait for the current request or stop it in chat.")
                return
            files = ([local_model.MODEL.parent / name for name in (local_model.VL_NAME, local_model.PROJECTOR)]
                     if local_model.vision_enabled() else [local_model.MODEL])
            if QMessageBox.question(self, "Remove local model?",
                    "Delete these model files for all projects? Your projects and preferences will be kept.\n\n" + "\n".join(map(str, files)),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            if chat:
                chat.stop()
            try:
                for path in files:
                    path.unlink()
                if local_model.vision_installed():
                    local_model.VISION_ENABLED = True
                    QSettings("easycrawl", "Crawl").setValue(VISION, True)
            except OSError as exc:
                QMessageBox.warning(self, "Could not remove model", str(exc))
            self.sync()
        else:
            self.choose_download()

    def choose_download(self):
        folder = choose_folder(self)
        if folder:
            self.start_download(folder)

    def start_download(self, folder):
        if self.job:
            return
        QSettings("easycrawl", "Crawl").setValue("assistant/pendingFolder", str(folder))
        self.upgrade.hide()
        self.vision.hide()
        self.manage.setText("Cancel download")
        self.status.setText("Starting download…")
        self.cancelled = False
        self.job = Job(lambda progress, cancelled: local_model.install(progress, cancelled, folder))
        self.job.status.connect(self.status.setText)
        self.job.finished.connect(self.finished_download)
        self.job.start()

    def finished_download(self):
        job = self.job
        self.job = None
        if job.result:
            local_model.MODEL = job.result
            local_model.VISION_ENABLED = True
            settings = QSettings("easycrawl", "Crawl")
            settings.setValue(FOLDER, str(job.result.parent))
            settings.setValue(VISION, True)
            settings.remove("assistant/pendingFolder")
        self.sync()
        if self.cancelled and not job.result:
            self.status.setText("Download paused. Choose the same folder to resume.")
        elif job.error:
            self.status.setText("Download failed. " + job.error)
            if not self.isVisible():
                self.parent().statusBar().showMessage("Assistant download failed. Retry in Preferences.", 8000)
        elif local_model.ready():
            self.parent().statusBar().showMessage("Local assistant ready.", 5000)
        job.deleteLater()

    def sync(self):
        self.refresh()
        chat = self.parent().assistant_dialog
        if chat and not chat.job:
            chat.refresh_model()
            if chat.isVisible():
                chat.preload()

    def shutdown(self):
        if self.job:
            self.cancelled = True
            self.job.requestInterruption()
            self.job.wait()
