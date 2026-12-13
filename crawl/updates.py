"""Check for EasyCrawl updates and verify packaged downloads."""
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

import certifi


def update_available(root):
    root = Path(root)
    if not (root / ".git").exists():
        return False
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    def git(*args):
        result = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True,
                                text=True, timeout=12,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        result.check_returncode()
        return result.stdout.strip()
    try:
        upstream = git("rev-parse", "--abbrev-ref", "@{upstream}")
        remote = git("config", "--get", "branch." + git("symbolic-ref", "--short", "HEAD") + ".remote")
        git("fetch", "--quiet", remote)
        return int(git("rev-list", "--count", "HEAD.." + upstream)) > 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


@dataclass(frozen=True)
class Release:
    tag: str
    url: str
    size: int
    digest: str


def _open(url):
    request = urllib.request.Request(url, headers={"User-Agent": "EasyCrawl"})
    return urllib.request.urlopen(request, timeout=15, context=ssl.create_default_context(cafile=certifi.where()))


def check_release(current_version, platform=None):
    """A manual check distinguishes an unavailable feed from a current install."""
    platform = platform or sys.platform
    with _open("https://api.github.com/repos/RJ2320/easycrawl/releases/latest") as response:
        data = json.load(response)
    tag = data.get("tag_name", "")
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("Unrecognized EasyCrawl release version.")
    version = tag[1:]
    if data.get("prerelease") or data.get("draft"):
        return None
    if tuple(map(int, version.split("."))) <= tuple(map(int, current_version.lstrip("v").split("."))):
        return None
    name = {"win32": f"EasyCrawl-Setup-{version}-windows.exe",
            "darwin": f"EasyCrawl-{version}-mac.dmg"}.get(platform)
    if not name:
        return None
    url = f"https://github.com/RJ2320/easycrawl/releases/download/{tag}/{name}"
    for asset in data.get("assets", []):
        if asset.get("name") != name or asset.get("browser_download_url") != url:
            continue
        digest = asset.get("digest") or ""
        size = asset.get("size")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) or type(size) is not int or not 0 < size <= 2**30:
            raise ValueError("The installer has no valid checksum or file size. Try again later.")
        return Release(tag, url, size, digest[7:])
    raise ValueError("No matching installer is available yet. Try again later.")


def latest_release(current_version, platform=None):
    try:
        release = check_release(current_version, platform)
        if release:
            return release.tag, release.url
    except (OSError, HTTPException, ValueError, TypeError, AttributeError):
        pass  # Startup checks are quiet when offline.


def download(release, folder, progress, cancelled):
    """Write into a private temporary directory. Only return verified files."""
    path = Path(folder) / release.url.rsplit("/", 1)[1]
    digest = hashlib.sha256()
    count = 0
    output = path.open("xb")
    try:
        with output, _open(release.url) as response:
            if not response.geturl().startswith("https://"):
                raise ValueError("Insecure download redirect.")
            while True:
                if cancelled():
                    raise InterruptedError()
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                if count > release.size:
                    raise ValueError("Installer exceeds the published size.")
                digest.update(chunk)
                output.write(chunk)
                progress(count * 100 // release.size)
        if count != release.size or digest.hexdigest() != release.digest:
            raise ValueError("Installer verification failed. Please retry the download.")
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def stage_mac(image, tag):
    """Prepare a replacement beside the installed app, leaving it untouched."""
    import plistlib
    import shutil
    current = Path(sys.executable).parents[2]
    if current.name != "EasyCrawl.app" or not os.access(current.parent, os.W_OK):
        raise OSError("Move EasyCrawl.app into a writable Applications folder and try again.")
    stage = Path(tempfile.mkdtemp(prefix=".easycrawl-", dir=current.parent))
    mount = image.parent / "volume"
    try:
        subprocess.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint",
                        str(mount), str(image)], check=True, timeout=120)
        try:
            source = mount / "EasyCrawl.app"
            info = plistlib.loads((source / "Contents/Info.plist").read_bytes())
            if (info.get("CFBundleIdentifier") != "app.easycrawl" or
                    info.get("CFBundleShortVersionString") != tag[1:]):
                raise ValueError("The disk image contains a different app or version.")
            subprocess.run(["/usr/bin/ditto", str(source), str(stage / "EasyCrawl.app")],
                           check=True, timeout=180)
        finally:
            subprocess.run(["/usr/bin/hdiutil", "detach", str(mount)], check=True, timeout=60)
        return stage
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


# Positional arguments keep paths out of the script. Retain the previous
# bundle if swapping or launching fails.
MAC_INSTALL = """
PATH=/usr/bin:/bin
while kill -0 "$1" 2>/dev/null; do sleep 1; done
app="$2/EasyCrawl.app"
old="$3/Previous.app"
if mv "$app" "$old"; then
    if mv "$3/EasyCrawl.app" "$app"; then
        if /usr/bin/open "$app"; then
            mv "$old" "$HOME/.Trash/EasyCrawl-previous-$$.app"
            rmdir "$3"
            exit 0
        fi
        mv "$app" "$3/EasyCrawl.app" || exit 1
    fi
    mv "$old" "$app"
fi
/usr/bin/osascript -e 'display alert "EasyCrawl could not finish updating. Check your Applications folder."'
"""
