import hashlib
import io

import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QFileDialog

from crawl import local_model as model
from crawl.ui import preferences as prefs


def test_first_launch_skip_once_and_existing_model(monkeypatch, tmp_path):
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat)
    prompts = []
    monkeypatch.setattr(prefs, "choose_folder", lambda: prompts.append(True))
    monkeypatch.setattr(model, "SUPPORTED", False)
    assert prefs.first_launch(settings) is None and not prompts
    monkeypatch.setattr(model, "SUPPORTED", True)
    monkeypatch.setattr(model, "ready", lambda: False)
    assert prefs.first_launch(settings) is None
    assert prefs.first_launch(settings) is None
    assert prompts == [True]
    settings.clear()
    monkeypatch.setattr(model, "ready", lambda: True)
    assert prefs.first_launch(settings) is None and prompts == [True]


def test_setup_folder_and_restart(monkeypatch, tmp_path):
    settings = QSettings(str(tmp_path / "test.ini"), QSettings.IniFormat)
    monkeypatch.setattr(model, "SUPPORTED", True)
    monkeypatch.setattr(model, "ready", lambda: False)
    monkeypatch.setattr(model, "MODEL", tmp_path / "legacy")
    monkeypatch.setattr(model.sys, "frozen", True, raising=False)
    monkeypatch.setattr(model.sys, "executable", str(tmp_path / "app" / "EasyCrawl.exe"))
    dialog = prefs.ModelSetup()
    assert dialog.folder == tmp_path / "app" / "Models"
    dest = tmp_path / "second drive"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(dest))
    dialog.browse()
    assert dialog.folder == dest
    monkeypatch.setattr(prefs, "ModelSetup", lambda parent: dialog)
    QTimer.singleShot(0, dialog.accept)
    assert prefs.first_launch(settings) == dest
    settings.setValue(prefs.FOLDER, str(dest))
    assert prefs.first_launch(settings) is None
    assert model.MODEL == dest / model.MODEL_NAME


def test_custom_download_stages_on_target_and_reuses_verified_file(monkeypatch, tmp_path):
    root = tmp_path / "runtime"
    folder = tmp_path / "model"
    server = tmp_path / "server"
    server.touch()
    data = b"sample model"
    monkeypatch.setattr(model, "ROOT", root)
    monkeypatch.setattr(model, "SERVER", server)
    monkeypatch.setattr(model, "SUPPORTED", True)
    monkeypatch.setattr(model, "VL_SIZE", len(data))
    monkeypatch.setattr(model, "PROJECTOR_SIZE", len(data))
    monkeypatch.setattr(model, "VL_SHA", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(model, "PROJECTOR_SHA", hashlib.sha256(data).hexdigest())
    calls = []

    def request(*args, **kwargs):
        assert list(folder.iterdir()) and not list(root.iterdir())
        calls.append(True)
        response = io.BytesIO(data)
        response.headers = {"Content-Length": str(len(data))}
        return response

    monkeypatch.setattr(model.urllib.request, "urlopen", request)
    target = model.install(print, lambda: False, folder)
    assert target == folder / model.MODEL_NAME
    assert (folder / model.VL_NAME).read_bytes() == data
    assert (folder / model.PROJECTOR).read_bytes() == data
    assert model.install(print, lambda: False, folder) == target
    target = folder / model.VL_NAME
    target.write_bytes(b"unrelated")
    with pytest.raises(ValueError, match="different file"):
        model.install(print, lambda: False, folder)
    assert target.read_bytes() == b"unrelated" and calls == [True, True]


def test_space_check_before_network(monkeypatch, tmp_path):
    monkeypatch.setattr(model, "ROOT", tmp_path)
    monkeypatch.setattr(model, "SUPPORTED", True)
    monkeypatch.setattr(model.shutil, "disk_usage", lambda p: type("Usage", (), {"free": 0}))
    with pytest.raises(ValueError, match="free"):
        model.install(print, lambda: False, tmp_path)
    assert not list(tmp_path.iterdir())

@pytest.mark.parametrize("resume", [True, False])
def test_resume_or_full_response(monkeypatch, tmp_path, resume):
    dest = tmp_path / "weights"
    data = b"complete sample"
    model.partial(dest).write_bytes(data[:5])

    def request(req, **kwargs):
        assert req.get_header("Range") == "bytes=5-"
        result = io.BytesIO(data[5:] if resume else data)
        result.status = 206 if resume else 200
        result.headers = {"Content-Range": f"bytes 5-{len(data)-1}/{len(data)}"}
        return result

    monkeypatch.setattr(model.urllib.request, "urlopen", request)
    model.download("https://example.com/model", dest, hashlib.sha256(data).hexdigest(),
                   print, lambda: False, len(data))
    assert dest.read_bytes() == data and not model.partial(dest).exists()


def test_corrupt_model_not_published(monkeypatch, tmp_path):
    dest = tmp_path / "weights"
    model.partial(dest).write_bytes(b"bad")
    with pytest.raises(ValueError, match="verification"):
        model.download("https://example.com/model", dest, "invalid", print, lambda:False, 3)
    assert not dest.exists() and not model.partial(dest).exists()


def test_low_memory_and_acceleration_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(model, "ready", lambda:True)
    monkeypatch.setattr(model, "vision_enabled", lambda:True)
    monkeypatch.setattr(model, "MODEL", tmp_path / model.MODEL_NAME)
    attempts = []
    def launch(self, weights, vision, cancelled):
        attempts.append(self.cpu_only)
        if not self.cpu_only:
            raise RuntimeError("test GPU failure")
    monkeypatch.setattr(model.Session, "_launch", launch)
    monkeypatch.setattr(model, "gpu_free_mib", lambda: 1800)
    model.Session().start(lambda:False)
    assert attempts == [True]
    attempts.clear()
    monkeypatch.setattr(model, "gpu_free_mib", lambda: 12000)
    model.Session().start(lambda:False)
    assert attempts == [False, True]


def test_platform_without_local_chat_keeps_editor(monkeypatch):
    from crawl.ui.main_window import MainWindow
    from PySide6.QtWidgets import QPushButton
    monkeypatch.setattr(model, "SUPPORTED", False)
    window = MainWindow()
    try:
        assistant = next(b for b in window.findChildren(QPushButton) if b.text() == "Assistant")
        assert assistant.isHidden()
        assert window.sheet_editor is not None and window.preview is not None
        assert window.output_panel is not None and window.assistant_dialog is None
    finally:
        window.close()
