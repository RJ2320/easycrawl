"""Optional Qwen runtime. Neither weights nor executables live in the checkout."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile


ROOT = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "EasyCrawl" / "Assistant"
MODEL = ROOT / "Qwen3-8B-Q4_K_M.gguf"
SIZE = 5027783488
ENGINE = ROOT / "b13558"
SERVER = ENGINE / "llama-server.exe"
SUPPORTED = sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")


def ready():
    return SERVER.is_file() and MODEL.is_file() and MODEL.stat().st_size == SIZE


def download(url, dest, checksum, progress, cancelled):
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as output:
        temp = Path(output.name)
    try:
        with urllib.request.urlopen(url, timeout=60) as response, temp.open("wb") as output:
            total = int(response.headers.get("Content-Length", 0))
            while chunk := response.read(1024 * 1024):
                if cancelled():
                    raise InterruptedError()
                digest.update(chunk)
                output.write(chunk)
                progress(f"Downloading {dest.name} · {output.tell() // 1000000} / {total // 1000000} MB")
        if digest.hexdigest() != checksum:
            raise ValueError("Download verification failed. Please retry.")
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


def install(progress, cancelled):
    if not SUPPORTED:
        raise RuntimeError("This preview currently supports 64-bit Windows PCs.")
    ROOT.mkdir(parents=True, exist_ok=True)
    if not SERVER.is_file():
        archive = ROOT / "engine.zip"
        download("https://github.com/ggml-org/llama.cpp/releases/download/b13558/"
                 "llama-b13558-bin-win-vulkan-x64.zip", archive,
                 "f4dd8333752e84e8a2c8a25ad7b920d19a6acdcd1fbbbe79a3452550af87fae5",
                 progress, cancelled)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(ENGINE)
        archive.unlink()
        if not SERVER.is_file():
            raise RuntimeError("Engine installation failed.")
    if not ready():
        download("https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/main/" + MODEL.name,
                 MODEL, "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785",
                 progress, cancelled)


class Session:
    """One private, loopback-only server per chat window."""
    process = None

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
        if self.process and self.process.poll() is None:
            return
        if not ready():
            raise RuntimeError("Install the local model first.")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.key = secrets.token_hex(32)
        args = [str(SERVER), "-m", str(MODEL), "--offline", "--no-webui",
                "--host", "127.0.0.1", "--port", str(self.port), "--api-key", self.key,
                "-c", "16384", "-np", "1", "--reasoning", "off", "--no-warmup"]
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
                    return
            except OSError:
                pass
            finally:
                conn.close()
            time.sleep(.2)
        raise TimeoutError("The local engine took too long to start.")

    def ask(self, messages, cancelled=lambda: False, *, structured=False):
        if cancelled():
            raise InterruptedError()
        self.start(cancelled)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=150)
        try:
            request = dict(messages=messages, temperature=.1, max_tokens=1400)
            if structured:
                request["response_format"] = {"type": "json_object"}
            data = json.dumps(request)
            conn.request("POST", "/v1/chat/completions", data,
                         {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"Local engine error {response.status}. Try a smaller selection or clear chat.")
            return json.load(response)["choices"][0]["message"]["content"].strip()
        finally:
            conn.close()
