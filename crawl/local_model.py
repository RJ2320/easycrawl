"""Optional Qwen runtime. Neither weights nor executables live in the checkout."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile


ROOT = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "EasyCrawl" / "Assistant"
MODEL_NAME = "Qwen3-8B-Q4_K_M.gguf"
MODEL = ROOT / MODEL_NAME
SIZE = 5027783488
VL_NAME = "Qwen3VL-8B-Instruct-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3VL-8B-Instruct-F16.gguf"
VL_SIZE = 5027784800
PROJECTOR_SIZE = 1159029824
VISION_ENABLED = True
ENGINE = ROOT / "b13558"
SERVER = ENGINE / "llama-server.exe"
SUPPORTED = sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")


def default_folder():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "Models"
    return ROOT


def vision_installed():
    folder = MODEL.parent
    return all(path.is_file() and path.stat().st_size == size for path, size in (
        (folder / VL_NAME, VL_SIZE), (folder / PROJECTOR, PROJECTOR_SIZE)))


def vision_enabled():
    return VISION_ENABLED and vision_installed()


def text_installed():
    return MODEL.is_file() and MODEL.stat().st_size == SIZE


def ready():
    return SERVER.is_file() and (vision_enabled() or text_installed())


def model_label():
    return "Qwen3-VL 8B" if vision_enabled() else "Qwen3 8B"


VL_URL = ("https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF/resolve/"
          "f982a07559d4a2f6c8744d840bf6fccab30eea96/")
VL_SHA = "67d1659bfe71b89d50b45a4ad1a9e5b997e5bb16ce5da66a6a6167abd569e9e2"
PROJECTOR_SHA = "ca524100ebf825c9a870db1c580d03879e0da0ab2541697e2458e64891cf9d38"
ENGINE_SHA = "f4dd8333752e84e8a2c8a25ad7b920d19a6acdcd1fbbbe79a3452550af87fae5"
ENGINE_URL = ("https://github.com/ggml-org/llama.cpp/releases/download/b13558/"
              "llama-b13558-bin-win-vulkan-x64.zip")


def partial(dest):
    return dest.with_name(dest.name + ".easycrawl-part")


def hash_file(path, cancelled):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            if cancelled():
                raise InterruptedError()
            digest.update(chunk)
    return digest


def download(url, dest, checksum, progress, cancelled, size):
    """Resume only a matching byte range. Publish only verified, complete files."""
    if dest.exists():
        progress(f"Checking {dest.name}…")
        if dest.stat().st_size != size or hash_file(dest, cancelled).hexdigest() != checksum:
            raise ValueError(f"A different file already exists at {dest}. Choose another folder.")
        return
    part = partial(dest)
    if part.is_symlink() or (part.exists() and part.stat().st_nlink > 1):
        raise ValueError("Choose a folder without linked partial files.")
    part.touch(exist_ok=True)
    offset = part.stat().st_size
    if offset > size:
        raise ValueError(f"Unexpected partial file: {part}")
    progress(f"{'Resuming' if offset else 'Starting'} {dest.name}…")
    digest = hash_file(part, cancelled)
    if cancelled():
        raise InterruptedError()
    if offset < size:
        request = urllib.request.Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
        with urllib.request.urlopen(request, timeout=30) as response:
            if getattr(response, "status", 200) == 206:
                span = response.headers.get("Content-Range", "")
                if not re.fullmatch(fr"bytes {offset}-\d+/{size}", span):
                    raise ValueError("Unexpected download range. Retry the download.")
            elif offset:
                # Some mirrors ignore Range and return the entire file.
                offset, digest = 0, hashlib.sha256()
            with part.open("ab" if offset else "wb") as stream:
                last = 0
                while chunk := response.read(1024 * 1024):
                    if cancelled():
                        raise InterruptedError()
                    if stream.tell() + len(chunk) > size:
                        raise ValueError("Unexpected download size.")
                    digest.update(chunk)
                    stream.write(chunk)
                    if time.monotonic() - last > .15:
                        progress(f"{dest.name} · {stream.tell() // 1000000} / {size // 1000000} MB")
                        last = time.monotonic()
    if part.stat().st_size != size:
        raise OSError("Download interrupted. Retry in the same folder to resume.")
    if digest.hexdigest() != checksum:
        part.unlink()
        raise ValueError("Download verification failed. Please retry.")
    if cancelled():
        raise InterruptedError()
    part.rename(dest)


def install(progress, cancelled, folder):
    if not SUPPORTED:
        raise RuntimeError("Local chat requires 64-bit Windows.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ROOT.mkdir(parents=True, exist_ok=True)
    files = [(folder / VL_NAME, VL_SHA, VL_SIZE), (folder / PROJECTOR, PROJECTOR_SHA, PROJECTOR_SIZE)]
    remaining = sum(max(0, size - (partial(path).stat().st_size if partial(path).is_file() else 0))
                    for path, _, size in files if not path.exists())
    if shutil.disk_usage(folder).free < remaining:
        raise ValueError(f"Need {remaining / 1e9:.2f} GB free. Choose another folder.")
    with tempfile.NamedTemporaryFile(dir=folder):
        pass
    if cancelled():
        raise InterruptedError()
    if not SERVER.is_file():
        archive = ROOT / "engine.zip"
        download(ENGINE_URL, archive, ENGINE_SHA, progress, cancelled, 31114089)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(ENGINE)
        if not SERVER.is_file():
            raise RuntimeError("Engine installation failed.")
        archive.unlink()
    for dest, checksum, size in files:
        download(VL_URL + dest.name, dest, checksum, progress, cancelled, size)
    # MODEL remains the legacy filename used to locate either model in this folder.
    return folder / MODEL_NAME


def gpu_free_mib():
    """Probe only when starting a server. Unknown devices use llama.cpp auto-fit."""
    try:
        result = subprocess.run([str(SERVER), "--list-devices"], cwd=ENGINE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=6)
        free = re.findall(rb"(\d+) MiB free", result.stdout)
        return max(map(int, free)) if free else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _answer_prefix(raw):
    """Decode only a leading answer string, withholding incomplete escapes."""
    match = re.match(r'\s*\{\s*"answer"\s*:\s*"', raw)
    if not match:
        return ""
    value = raw[match.end()-1:]
    try:
        text, _ = json.JSONDecoder().raw_decode(value)
    except json.JSONDecodeError:
        try:
            text = json.loads(value + '"')
        except json.JSONDecodeError:
            return ""
    return text


def _stream(response, cancelled, preview):
    raw = last = ""
    for line in response:
        if cancelled():
            raise InterruptedError()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            return raw
        choices = json.loads(data).get("choices")
        if not choices:
            continue
        raw += choices[0]["delta"].get("content") or ""
        text = _answer_prefix(raw)
        if text and text != last and not 0xD800 <= ord(text[-1]) <= 0xDBFF:
            preview(text)
            last = text
    raise RuntimeError("Local response ended early. Please try again.")


class Session:
    """One private, loopback-only server per chat window."""
    process = None

    active_socket = None
    cpu_only = False

    def __init__(self):
        self._startup = threading.Lock()

    def preload(self, cancelled):
        self.start(cancelled)

    def interrupt(self):
        # Wake blocked reads without unloading the model between requests.
        sock = self.active_socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def stop(self):
        child = self.process
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        self.process = None

    def start(self, cancelled):
        # A request may arrive while the dialog's background preload is starting.
        while not self._startup.acquire(timeout=.05):
            if cancelled():
                raise InterruptedError()
        try:
            if cancelled():
                raise InterruptedError()
            self._start(cancelled)
        finally:
            self._startup.release()

    def _start(self, cancelled):
        vision = vision_enabled()
        weights = MODEL.parent / VL_NAME if vision else MODEL
        if self.process and self.process.poll() is None and self.healthy and self.weights == weights:
            return
        if not ready():
            raise RuntimeError("Install the local model first.")
        self.stop()
        self.healthy = False
        free = gpu_free_mib()
        self.cpu_only = free is not None and free < 3072
        try:
            self._launch(weights, vision, cancelled)
        except (RuntimeError, TimeoutError):
            self.stop()
            if self.cpu_only or cancelled():
                raise
            self.cpu_only = True
            self._launch(weights, vision, cancelled)

    def _launch(self, weights, vision, cancelled):
        if cancelled():
            raise InterruptedError()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.key = secrets.token_hex(32)
        self.weights = weights
        args = [str(SERVER), "-m", str(weights), "--offline", "--no-webui",
                "--host", "127.0.0.1", "--port", str(self.port), "--api-key", self.key,
                "-c", "16384", "-np", "1", "--reasoning", "off", "--no-warmup"]
        if vision:
            args.extend(["--mmproj", str(weights.parent / PROJECTOR)])
        if self.cpu_only:
            args.extend(["--device", "none", "-ngl", "0", "--no-mmproj-offload"])
        else:
            args.extend(["--fit", "on", "--fit-target", "2048"])
        self.process = subprocess.Popen(args, cwd=ENGINE, creationflags=subprocess.CREATE_NO_WINDOW,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if cancelled():
                raise InterruptedError()
            if self.process.poll() is not None:
                raise RuntimeError("Local engine exited. Check graphics drivers and available memory.")
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
            try:
                conn.request("GET", "/health")
                if conn.getresponse().status == 200:
                    self.healthy = True
                    return
            except OSError:
                pass
            finally:
                conn.close()
            time.sleep(.2)
        raise TimeoutError("The local engine took too long to start.")

    def ask(self, messages, cancelled=lambda: False, *, structured=False, preview=None):
        if cancelled():
            raise InterruptedError()
        self.start(cancelled)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=150)
        try:
            request = dict(messages=messages, temperature=.1, max_tokens=1400)
            if structured:
                request["response_format"] = {"type": "json_object"}
            if preview:
                request["stream"] = True
            conn.connect()
            self.active_socket = conn.sock
            if cancelled():
                raise InterruptedError()
            data = json.dumps(request)
            conn.request("POST", "/v1/chat/completions", data,
                         {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Local engine error {response.status}. Try a smaller selection or clear chat.")
            if preview:
                return _stream(response, cancelled, preview)
            return json.load(response)["choices"][0]["message"]["content"].strip()
        finally:
            self.active_socket = None
            conn.close()
