"""Safety guards shared by slack_bot.py and web_chat.py.

1. Rate limit: at most 5 messages per person per minute.
2. Daily cap: at most 200 Gemini calls per day for the whole app (Slack + web together).
3. Every reply is cleaned before sending: phone numbers, CNICs and card numbers become
   [hidden], links not on margallaestates.pk are removed, and HTML tags are stripped.
4. Every block is logged to guard_log.csv (time, guard, user, detail). The log never
   contains the hidden number or the message text itself.
"""

import csv
import json
import os
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent
GUARD_LOG_PATH = BASE_DIR / "guard_log.csv"
DAILY_COUNT_PATH = BASE_DIR / "guard_daily_count.json"

RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW = 60  # seconds
DAILY_GEMINI_CAP = 200
BUSY_MESSAGE = "We're very busy, please call our office."
ALLOWED_DOMAIN = "margallaestates.pk"

_lock = threading.Lock()  # protects data shared by threads in one process
_user_times: dict[str, deque[float]] = {}


# ---------- 4. logging ----------

@contextmanager
def _file_lock(path: Path):
    """Simple lock file so the Slack bot and web chat (two processes) don't clash."""
    lock_path = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + 5
    while True:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.monotonic() > deadline:  # left behind by a crash: take it over
                lock_path.unlink(missing_ok=True)
                deadline = time.monotonic() + 5
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        lock_path.unlink(missing_ok=True)


def log_block(guard: str, user: str, detail: str) -> None:
    """Append one row to guard_log.csv and print it in the terminal."""
    print(f"[guard] {guard} | user={user} | {detail}")
    row = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "guard": guard,
        "user": user,
        "detail": detail,
    }
    with _lock, _file_lock(GUARD_LOG_PATH):
        new_file = not GUARD_LOG_PATH.exists() or GUARD_LOG_PATH.stat().st_size == 0
        with GUARD_LOG_PATH.open("a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(row))
            if new_file:
                writer.writeheader()
            writer.writerow(row)


# ---------- 1. rate limit ----------

def allow_message(user: str) -> bool:
    """Sliding window: False (and logged) if the user sent 5 messages in the last minute."""
    now = time.monotonic()
    with _lock:
        times = _user_times.setdefault(user, deque())
        while times and now - times[0] > RATE_LIMIT_WINDOW:
            times.popleft()
        allowed = len(times) < RATE_LIMIT_MAX
        if allowed:
            times.append(now)
    if not allowed:
        log_block("rate limit", user, f"more than {RATE_LIMIT_MAX} messages in {RATE_LIMIT_WINDOW}s")
    return allowed


# ---------- 2. daily Gemini cap ----------

def _read_count() -> int:
    """Today's Gemini call count (0 on a new day or if the file is missing)."""
    try:
        saved = json.loads(DAILY_COUNT_PATH.read_text(encoding="utf-8"))
        return int(saved["count"]) if saved.get("date") == date.today().isoformat() else 0
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def daily_cap_reached() -> bool:
    with _lock, _file_lock(DAILY_COUNT_PATH):
        return _read_count() >= DAILY_GEMINI_CAP


def take_gemini_call() -> bool:
    """Count one Gemini call. Returns False (and counts nothing) once the cap is reached."""
    with _lock, _file_lock(DAILY_COUNT_PATH):
        count = _read_count()
        if count >= DAILY_GEMINI_CAP:
            return False
        DAILY_COUNT_PATH.write_text(
            json.dumps({"date": date.today().isoformat(), "count": count + 1}), encoding="utf-8"
        )
        return True


class DailyCapReached(RuntimeError):
    """Raised instead of calling Gemini once today's cap is used up."""


class CappedGeminiClient:
    """Wraps a genai.Client so every generate_content call counts toward the daily cap."""

    def __init__(self, client) -> None:
        self._client = client
        self.models = self  # agent.py calls client.models.generate_content(...)

    def generate_content(self, **kwargs):
        if not take_gemini_call():
            raise DailyCapReached(f"daily cap of {DAILY_GEMINI_CAP} Gemini calls reached")
        return self._client.models.generate_content(**kwargs)


# ---------- 3. clean every reply ----------

# CNIC: 12345-1234567-1 or 13 digits in a row.
CNIC_PATTERN = re.compile(r"(?<!\d)\d{5}-?\d{7}-?\d(?!\d)")
# Pakistani phones: 0300-1234567, +92 300 1234567, 0092..., landlines like 051-1234567.
PHONE_PATTERN = re.compile(r"(?<![\d+])(?:\+92|0092|0)[\s-]?\d{2,4}[\s-]?\d{6,8}(?!\d)")
# Card numbers: 13 to 19 digits, spaces or dashes allowed between them.
CARD_PATTERN = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
# Links with http(s)://, www., or a bare domain with a common ending.
LINK_PATTERN = re.compile(
    r"\bhttps?://[^\s<>|\"')\]]+"
    r"|\bwww\.[^\s<>|\"')\]]+"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|pk|net|org|io|co|info|biz|xyz|ly|me|app|link|site|online)\b(?:/[^\s<>|\"')\]]*)?",
    re.IGNORECASE,
)
HTML_TAG_PATTERN = re.compile(r"</?[a-zA-Z][^>]*>")


def _is_allowed_link(link: str) -> bool:
    """Only margallaestates.pk (or its subdomains). Tricks like user@host are caught."""
    url = link if "://" in link else f"http://{link}"
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host == ALLOWED_DOMAIN or host.endswith("." + ALLOWED_DOMAIN)


def clean_reply(text: str, user: str) -> str:
    """Hide private numbers, drop outside links and HTML. Logs what it changed."""
    for kind, pattern in (("CNIC", CNIC_PATTERN), ("phone", PHONE_PATTERN), ("card", CARD_PATTERN)):
        text, count = pattern.subn("[hidden]", text)
        if count:
            log_block("hidden number", user, f"{count} {kind} number(s) hidden")

    def drop_link(match: re.Match) -> str:
        link = match.group(0).rstrip(".,;:!?")
        trailing = match.group(0)[len(link):]
        if _is_allowed_link(link):
            return match.group(0)
        host = urlsplit(link if "://" in link else f"http://{link}").hostname or link
        log_block("removed link", user, f"link to {host} removed")
        return "[link removed]" + trailing

    text = LINK_PATTERN.sub(drop_link, text)
    return HTML_TAG_PATTERN.sub("", text).strip()


def slack_plain(text: str) -> str:
    """Escape Slack's special characters so a reply can't become a link or @channel."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
