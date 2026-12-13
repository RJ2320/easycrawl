import subprocess
from types import SimpleNamespace
from crawl.updates import update_available


def test_update_check_detects_newer_commits_without_pulling(tmp_path, monkeypatch):
    (tmp_path / '.git').mkdir()
    calls=[]
    outputs=iter(['origin/main','main','origin','','2'])
    def run(args, **kwargs):
        calls.append(args)
        assert kwargs['env']['GIT_TERMINAL_PROMPT']=='0'
        return SimpleNamespace(stdout=next(outputs),check_returncode=lambda: None)
    monkeypatch.setattr(subprocess,'run',run)
    assert update_available(tmp_path)
    assert not any('pull' in args for args in calls)


def test_update_check_is_quiet_when_offline(tmp_path,monkeypatch):
    (tmp_path / '.git').mkdir()
    def run(*args,**kwargs):
        raise subprocess.TimeoutExpired('git',12)
    monkeypatch.setattr(subprocess,'run',run)
    assert not update_available(tmp_path)


def test_update_check_is_quiet_when_current(tmp_path,monkeypatch):
    (tmp_path / '.git').mkdir()
    outputs=iter(['origin/main','main','origin','','0'])
    monkeypatch.setattr(subprocess,'run',lambda *args,**kwargs: SimpleNamespace(stdout=next(outputs),check_returncode=lambda: None))
    assert not update_available(tmp_path)


def test_packaged_updates_choose_the_matching_platform(monkeypatch):
    import io, json, urllib.request
    from crawl.updates import latest_release
    def response(*args, **kwargs):
        return io.BytesIO(json.dumps({'tag_name':'v0.3.4','assets':[
            {'name':'EasyCrawl-Setup-0.3.4-windows.exe','browser_download_url':'https://github.com/RJ2320/easycrawl/releases/download/v0.3.4/EasyCrawl-Setup-0.3.4-windows.exe', "digest":"sha256:"+"a"*64,"size":12},
            {'name':'EasyCrawl-0.3.4-mac.dmg','browser_download_url':'https://github.com/RJ2320/easycrawl/releases/download/v0.3.4/EasyCrawl-0.3.4-mac.dmg', "digest":"sha256:"+"b"*64,"size":12}]}).encode())
    monkeypatch.setattr(urllib.request,'urlopen',response)
    assert latest_release('0.3.3','win32')[1].endswith('-windows.exe')
    assert latest_release('0.3.3','darwin')[1].endswith('mac.dmg')
    assert latest_release('0.3.4','win32') is None
    assert latest_release('0.3.3','linux') is None


def test_packaged_update_ignores_untrusted_download(monkeypatch):
    import io, json, urllib.request
    from crawl.updates import latest_release
    monkeypatch.setattr(urllib.request,'urlopen',lambda *a,**k: io.BytesIO(json.dumps(
        {'tag_name':'v0.3.4','assets':[{'name':'EasyCrawl-Setup-0.3.4-windows.exe','browser_download_url':'https://example.com/setup.exe'}]}).encode()))
    assert latest_release('0.3.3','win32') is None


def test_download_rejects_corruption_partial_files_and_cancel(tmp_path, monkeypatch):
    import hashlib
    import io
    import pytest
    from crawl import updates
    url = 'https://github.com/RJ2320/easycrawl/releases/download/v1.0.0/setup.exe'
    release = updates.Release('v1.0.0', url, 4, hashlib.sha256(b'good').hexdigest())

    def response(_):
        stream = io.BytesIO(payload)
        stream.geturl = lambda: url
        return stream
    monkeypatch.setattr(updates, '_open', response)
    for payload in (b'bad!', b'go', b'good!'):
        with pytest.raises(ValueError):
            updates.download(release, tmp_path, lambda _: None, lambda: False)
        assert not list(tmp_path.iterdir())
    payload = b'good'
    with pytest.raises(InterruptedError):
        updates.download(release, tmp_path, lambda _: None, lambda: True)
    assert not list(tmp_path.iterdir())
    progress = []
    assert updates.download(release, tmp_path, progress.append, lambda: False).read_bytes() == payload
    assert progress[-1] == 100


def test_packaged_install_respects_close_and_verifies_before_handoff(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget, QMessageBox
    from crawl.ui import installer
    from crawl import updates
    import io
    import hashlib
    import sys
    window = QWidget()
    window._exporting = lambda: False
    calls = []
    url = 'https://github.com/RJ2320/easycrawl/releases/download/v1.0.0/setup.exe'
    release = updates.Release('v1.0.0', url, 4, hashlib.sha256(b'good').hexdigest())
    monkeypatch.setattr(updates, 'check_release', lambda _: release)
    monkeypatch.setattr(sys, 'platform', 'win32')
    monkeypatch.setattr(installer.tempfile, 'mkdtemp', lambda **kw: str(tmp_path / 'update'))
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: calls.append('warning'))

    def response(_):
        stream = io.BytesIO(payload)
        stream.geturl = lambda: url
        return stream

    def start(path, args, cwd):
        from pathlib import Path
        assert Path(path).read_bytes() == b'good'
        assert '/EasyCrawlUpdate=1' in args
        calls.append('launch')
        return True, 123

    monkeypatch.setattr(updates, '_open', response)
    monkeypatch.setattr(installer.QProcess, 'startDetached', start)
    window.close = lambda: calls.append('close') or allow_close
    for payload, allow_close, expected in [(b'bad!', True, ['warning']), (b'good', False, ['close']),
                                           (b'good', True, ['close', 'launch'])]:
        calls.clear()
        (tmp_path / 'update').mkdir()
        installer.install(window)
        assert calls == expected
    window.deleteLater()


def test_mac_staging_rejects_wrong_bundle_and_detaches(tmp_path, monkeypatch):
    from crawl import updates
    import plistlib
    import pytest
    import sys
    from pathlib import Path
    apps = tmp_path / 'Applications'
    apps.mkdir()
    current = apps / 'EasyCrawl.app' / 'Contents' / 'MacOS' / 'EasyCrawl'
    monkeypatch.setattr(sys, 'executable', str(current))
    image = tmp_path / 'update.dmg'
    contents = tmp_path / 'volume' / 'EasyCrawl.app' / 'Contents'
    contents.mkdir(parents=True)
    calls = []
    monkeypatch.setattr(subprocess, 'run', lambda args, **kw: calls.append(args))
    info = contents / 'Info.plist'
    info.write_bytes(plistlib.dumps({'CFBundleIdentifier':'other.app'}))
    with pytest.raises(ValueError):
        updates.stage_mac(image, 'v1.2.3')
    assert calls[-1][1] == 'detach' and not list(apps.iterdir())
    info.write_bytes(plistlib.dumps({'CFBundleIdentifier':'app.easycrawl','CFBundleShortVersionString':'1.2.3'}))
    stage = updates.stage_mac(image, 'v1.2.3')
    assert stage.parent == apps and calls[-2][0] == '/usr/bin/ditto'
    assert calls[-1][1] == 'detach'
