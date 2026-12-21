"""Bounded, machine-local transcripts for saved projects."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .local_model import ROOT

LIMIT = 512 * 1024


def location(project):
    name = os.path.normcase(str(Path(project).resolve()))
    return ROOT / "Chats" / (hashlib.sha256(name.encode()).hexdigest() + ".json")


def read(path):
    if not path or not path.exists():
        return []
    data = json.loads(path.read_bytes())
    if not isinstance(data, list) or not all(
        isinstance(chat, dict) and isinstance(chat.get("id"), str)
        and isinstance(chat.get("date"), str) and isinstance(chat.get("messages"), list)
        and chat["messages"] and all(isinstance(m, list) and len(m) == 2
            and all(isinstance(v, str) for v in m) for m in chat["messages"])
        for chat in data
    ):
        raise ValueError("Invalid chat history")
    return data


def write(path, chats):
    if not path:
        return
    if not chats:
        path.unlink(missing_ok=True)
        return
    del chats[25:]
    while True:
        data = json.dumps(chats, ensure_ascii=False, separators=(",", ":")).encode()
        if len(data) <= LIMIT:
            break
        if len(chats) > 1:
            chats.pop()
        else:
            messages = chats[0]["messages"]
            if len(messages) == 1:
                raise ValueError("Message too large")
            del messages[:max(1, len(messages)//10)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
