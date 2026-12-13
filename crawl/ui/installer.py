"""Interactive updates for installed copies of EasyCrawl."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

from PySide6.QtCore import QProcess, QThread, Signal
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout

from .. import __version__, updates


class Transfer(QThread):
    progress = Signal(int)
    staging = Signal()

    def __init__(self, parent, release=None, folder=None):
        super().__init__(parent)
        self.release = release
        self.folder = folder
        self.error = None
        self.path = self.stage = None

    def run(self):
        try:
            if self.release is None:
                self.release = updates.check_release(__version__)
            else:
                self.path = updates.download(self.release, self.folder, self.progress.emit,
                                             self.isInterruptionRequested)
                if sys.platform == "darwin" and not self.isInterruptionRequested():
                    self.staging.emit()
                    self.stage = updates.stage_mac(self.path, self.release.tag)
        except Exception as exc:
            self.error = str(exc) or "The update could not be completed."


class Progress(QDialog):
    def __init__(self, parent, release=None, folder=None):
        super().__init__(parent)
        self.setWindowTitle("Update EasyCrawl")
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        self.message = QLabel(f"Downloading EasyCrawl {release.tag}…" if release else "Checking for updates…")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100 if release else 0)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        for widget in (self.message, self.bar, self.cancel):
            layout.addWidget(widget)
        self.worker = Transfer(self, release, folder)
        self.worker.progress.connect(self.bar.setValue)
        self.worker.staging.connect(self.preparing)
        self.worker.finished.connect(self.accept)

    def preparing(self):
        self.message.setText("Preparing the Mac application…")
        self.bar.setRange(0, 0)

    def reject(self):
        self.worker.requestInterruption()
        self.message.setText("Cancelling…")
        self.cancel.setEnabled(False)

    def run(self):
        self.worker.start()
        self.exec()
        self.worker.wait()
        worker = self.worker
        if not self.cancel.isEnabled():
            if worker.stage:
                shutil.rmtree(worker.stage, ignore_errors=True)
            return None
        if worker.error:
            QMessageBox.warning(self.parentWidget(), "Update EasyCrawl", worker.error)
            return None
        return worker


def install(window):
    title = "Update EasyCrawl"
    if window._exporting() or getattr(window, "_revision_dialog", None) is not None:
        QMessageBox.information(window, title, "Finish the export or revision review before updating.")
        return
    check = Progress(window)
    result = check.run()
    check.deleteLater()
    if result is None:
        return
    release = result.release
    if not release:
        window.update_banner.hide()
        QMessageBox.information(window, title, f"EasyCrawl {__version__} is up to date.")
        return
    if QMessageBox.question(window, title,
            f"Download and install EasyCrawl {release.tag} ({release.size / 1_000_000:.0f} MB)?\n\n"
            "After verification, you can save your work before EasyCrawl closes and restarts.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
        return
    try:
        folder = Path(tempfile.mkdtemp(prefix="EasyCrawl-update-"))
    except OSError as error:
        QMessageBox.warning(window, title, str(error))
        return
    transfer = None
    started = False
    dialog = Progress(window, release, folder)
    try:
        transfer = dialog.run()
        if not transfer or window._exporting() or getattr(window, "_revision_dialog", None) is not None:
            return
        if sys.platform == "win32":
            program = str(transfer.path)
            args = ["/SP-", "/SILENT", "/NORESTART", "/NOCLOSEAPPLICATIONS", "/EasyCrawlUpdate=1"]
        else:
            program = "/bin/sh"
            args = ["-c", updates.MAC_INSTALL, "easycrawl-update", str(os.getpid()),
                    str(transfer.stage.parent), str(transfer.stage)]
        # The ordinary close path handles Save, Discard and Cancel.
        if not window.close():
            return
        started, _ = QProcess.startDetached(program, args, str(folder.parent))
        if not started:
            window.show()
            window._sync_google()
            QMessageBox.warning(window, title, "Could not start the installer. Please try again.")
    finally:
        if not started and transfer and transfer.stage:
            shutil.rmtree(transfer.stage, ignore_errors=True)
        dialog.deleteLater()
        if not started or sys.platform == "darwin":
            # Never traverse a disk image if macOS failed to detach it.
            if not (folder / "volume").exists():
                shutil.rmtree(folder, ignore_errors=True)
