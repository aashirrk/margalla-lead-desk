"""Saved state: what the bot is waiting for, kept in a file so a restart can't lose it.

When the bot asks "Reply yes to send it", the waiting request is written to
waiting_requests.json. After a restart the bot reads it back, so the lead's "yes" still
works. The row is deleted when the request is sent or cancelled.
"""

import json
import os
import threading
from pathlib import Path

WAITING_PATH = Path(__file__).resolve().parent / "waiting_requests.json"
_lock = threading.Lock()


def _read() -> dict:
    try:
        return json.loads(WAITING_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load(conversation: str) -> dict | None:
    """The request this conversation is waiting to confirm, or None."""
    with _lock:
        return _read().get(conversation)


def save(conversation: str, waiting: dict | None) -> None:
    """Write down the waiting request, or delete it when `waiting` is None."""
    with _lock:
        everything = _read()
        if waiting is None:
            if conversation not in everything:
                return
            del everything[conversation]
        else:
            everything[conversation] = waiting
        # Write a new file, then swap it in, so a crash can't leave half a file.
        temp = WAITING_PATH.with_suffix(".tmp")
        temp.write_text(json.dumps(everything, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, WAITING_PATH)
