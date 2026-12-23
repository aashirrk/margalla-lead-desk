"""Online version of the Margalla Lead Desk (Streamlit Community Cloud).

On my laptop I start three programs in three terminals. Online there is only one
start button, so this file starts all three inside the same Streamlit machine:
1. the Margalla Lead Server (MCP), which holds the 5 tools,
2. the Slack bot, if its two Slack keys are in the Secrets box,
3. the web chat page (web_chat.py).

Main file path on Streamlit Cloud: streamlit_app.py
"""

import os
import runpy
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import streamlit as st

# Show every log line in "Manage app" right away. Online, Python holds them back otherwise.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(line_buffering=True)
os.environ["PYTHONUNBUFFERED"] = "1"  # the same for the server and the Slack bot

FOLDER = Path(__file__).resolve().parent
KEYS = ("GEMINI_API_KEY", "MARGALLA_SERVER_TOKEN", "SLACK_BOT_TOKEN", "SLACK_APP_TOKEN")


def server_is_up() -> bool:
    """True if something is listening at the Lead Server's door (port 8765)."""
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", 8765)) == 0


@st.cache_resource
def shared() -> dict:
    """One shared list of running programs for all visitors, with a lock."""
    return {"lock": threading.Lock(), "running": {}, "slack_starts": 0}


def start_what_is_missing() -> None:
    """Start the server and the Slack bot if they aren't running (also after a crash)."""
    # Hand the keys from the Secrets box to the programs, the way .env does at home.
    try:
        for key in KEYS:
            if key in st.secrets:
                os.environ[key] = str(st.secrets[key])
    except FileNotFoundError:
        pass  # no Secrets box, as on my laptop: the programs read .env themselves

    state = shared()
    with state["lock"]:  # two visitors at once must not start two copies
        running = state["running"]
        if not server_is_up():
            running["server"] = subprocess.Popen(
                [sys.executable, "margalla_server.py", "--http"], cwd=FOLDER
            )
            for _ in range(60):  # wait up to 30 seconds for it to open its door
                if server_is_up():
                    break
                time.sleep(0.5)

        has_slack_keys = os.getenv("SLACK_BOT_TOKEN") and os.getenv("SLACK_APP_TOKEN")
        slack_down = "slack" not in running or running["slack"].poll() is not None
        # At most 3 starts, so a wrong Slack key can't make it restart forever.
        if has_slack_keys and slack_down and state["slack_starts"] < 3:
            state["slack_starts"] += 1
            running["slack"] = subprocess.Popen([sys.executable, "slack_bot.py"], cwd=FOLDER)


with st.spinner("Starting the Margalla desk..."):
    start_what_is_missing()

runpy.run_path(str(FOLDER / "web_chat.py"), run_name="__main__")
