"""Optional local runtime. Neither weights nor executables live in the checkout."""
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
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile


MAC = sys.platform == "darwin"
DATA = Path.home() / "Library" / "Application Support" if MAC else Path(os.getenv("LOCALAPPDATA") or Path.home())
ROOT = DATA / "EasyCrawl" / "Assistant"
GEMMA = ROOT / "Gemma4" / "12b"
GEMMA_NAME = "gemma-4-12b-it-Q4_K_M.gguf"
GEMMA_SIZE = 7121861440
GEMMA_SHA = "0a270ec9fe6b34f4a0d33992b6135117b484ebc4766ab76b51d4ae8c457e4c42"
GEMMA_PROJECTOR = "mmproj-F16.gguf"
GEMMA_PROJECTOR_SIZE = 175115840
GEMMA_PROJECTOR_SHA = "91f086971e56d7a7d8d39e271873fccdb49541bd259d6e02c401a4f1cb7a219e"
GEMMA_URL = ("https://huggingface.co/unsloth/gemma-4-12b-it-GGUF/resolve/"
             "fc034cfff751157913579611efad8462ac1be606/")

# Continue using existing Qwen downloads until the user opts into Gemma.
MODEL_NAME = "Qwen3-8B-Q4_K_M.gguf"
MODEL = ROOT / MODEL_NAME
SIZE = 5027783488
VL_NAME = "Qwen3VL-8B-Instruct-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3VL-8B-Instruct-F16.gguf"
VL_SIZE = 5027784800
PROJECTOR_SIZE = 1159029824
VISION_ENABLED = True
ENGINE = ROOT / "b13558"
SERVER = ENGINE / ("llama-server" if MAC else "llama-server.exe")
SUPPORTED = (MAC and platform.machine().lower() in ("arm64", "aarch64")) or sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")


def default_folder():
    if not MAC and getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "Models"
    return ROOT / "Gemma4" / "12b"


def gemma_installed():
    return all(path.is_file() and path.stat().st_size == size for path, size in (
        (GEMMA / GEMMA_NAME, GEMMA_SIZE), (GEMMA / GEMMA_PROJECTOR, GEMMA_PROJECTOR_SIZE)))


def vision_installed():
    if gemma_installed():
        return True
    folder = MODEL.parent
    return all(path.is_file() and path.stat().st_size == size for path, size in (
        (folder / VL_NAME, VL_SIZE), (folder / PROJECTOR, PROJECTOR_SIZE)))


def vision_enabled():
    return gemma_installed() or (VISION_ENABLED and vision_installed())


def text_installed():
    return MODEL.is_file() and MODEL.stat().st_size == SIZE


def ready():
    return SERVER.is_file() and (vision_enabled() or text_installed())


def active_files():
    if gemma_installed():
        return [GEMMA / GEMMA_NAME, GEMMA / GEMMA_PROJECTOR]
    if vision_enabled():
        return [MODEL.parent / VL_NAME, MODEL.parent / PROJECTOR]
    return [MODEL]


def model_label():
    if gemma_installed() or not ready():
        return "Gemma 4 12B"
    return "Qwen3-VL 8B" if vision_enabled() else "Qwen3 8B"


ENGINE_SHA = "f4dd8333752e84e8a2c8a25ad7b920d19a6acdcd1fbbbe79a3452550af87fae5"
ENGINE_URL = ("https://github.com/ggml-org/llama.cpp/releases/download/b13558/"
              "llama-b13558-bin-win-vulkan-x64.zip")


if MAC:
    ENGINE_SHA = "3f042c6f55f25c48b4929fc5a298030fbb6118f6efbd683b02032b1714e21ed2"
    ENGINE_URL = ("https://github.com/ggml-org/llama.cpp/releases/download/b13558/"
                  "llama-b13558-bin-macos-arm64.tar.gz")


def extract_engine(archive):
    if MAC:
        # Keep the relative dylib links and executable permissions together.
        with tempfile.TemporaryDirectory(dir=ROOT) as stage:
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(stage, filter="data")
            source = Path(stage) / "llama-b13558"
            if not (source / "llama-server").is_file():
                raise RuntimeError("Missing Apple silicon engine.")
            shutil.copytree(source, ENGINE, symlinks=True, dirs_exist_ok=True)
    else:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(ENGINE)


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
        raise RuntimeError("Local chat requires Windows x64 or an Apple silicon Mac.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ROOT.mkdir(parents=True, exist_ok=True)
    files = [(folder / GEMMA_NAME, GEMMA_SHA, GEMMA_SIZE),
             (folder / GEMMA_PROJECTOR, GEMMA_PROJECTOR_SHA, GEMMA_PROJECTOR_SIZE)]
    remaining = sum(max(0, size - (partial(path).stat().st_size if partial(path).is_file() else 0))
                    for path, _, size in files if not path.exists())
    if shutil.disk_usage(folder).free < remaining:
        raise ValueError(f"Need {remaining / 1e9:.2f} GB free. Choose another folder.")
    with tempfile.NamedTemporaryFile(dir=folder):
        pass
    if cancelled():
        raise InterruptedError()
    if not SERVER.is_file():
        archive = ROOT / ("engine.tar.gz" if MAC else "engine.zip")
        download(ENGINE_URL, archive, ENGINE_SHA, progress, cancelled, 17874005 if MAC else 31114089)
        extract_engine(archive)
        if not SERVER.is_file():
            raise RuntimeError("Engine installation failed.")
        archive.unlink()
    for dest, checksum, size in files:
        download(GEMMA_URL + dest.name, dest, checksum, progress, cancelled, size)
    return folder / GEMMA_NAME


def gpu_free_mib():
    """Probe only when starting a server. Unknown devices use llama.cpp auto-fit."""
    try:
        result = subprocess.run([str(SERVER), "--list-devices"], cwd=ENGINE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=6)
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
        self._request = threading.Lock()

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
        weights, *projector = active_files()
        vision = projector[0] if projector else None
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
            args.extend(["--mmproj", str(vision)])
        if self.cpu_only:
            args.extend(["--device", "none", "-ngl", "0", "--no-mmproj-offload"])
        else:
            args.extend(["--fit", "on", "--fit-target", "2048"])
        self.process = subprocess.Popen(args, cwd=ENGINE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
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
        # Only one request can own the interruptible socket. A cancelled background
        # explanation may still be unwinding when the user sends a question.
        with self._request:
            return self._ask(messages, cancelled, structured, preview)

    def _ask(self, messages, cancelled, structured, preview):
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
