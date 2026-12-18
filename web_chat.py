"""Margalla Estates web chat for leads (Streamlit).

Run: uv run streamlit run web_chat.py
(the Margalla Lead Server must be running: uv run python margalla_server.py --http)

All the thinking is reused, not copied:
- agent.py: rules, Gemini loop, 5-turn cap, reply checks, server client.
- slack_bot.py: the "reply yes before a visit/handoff is sent" gate and the rate limit.
"""

import uuid

import streamlit as st

import agent
import guards
from slack_bot import MargallaSlackBot, ThreadState

OFFLINE_MESSAGE = "Our assistant is offline. Please try again shortly."
SENT_MESSAGE = "Request sent to our team. They'll confirm with you."
SLOW_DOWN_MESSAGE = "Please slow down. You can send up to 5 messages a minute."
MAX_CHARS = 500
TOO_LONG_MESSAGE = f"Please keep your message under {MAX_CHARS} characters."
ERROR_MESSAGE = "Sorry, something went wrong. Please try again."


@st.cache_resource(show_spinner=False)
def get_bot() -> MargallaSlackBot:
    """One shared server connection and Gemini client. Each session keeps its own memory."""
    bot = MargallaSlackBot(post=lambda *args: None, sent_message=SENT_MESSAGE)
    return bot.__enter__()  # connects to the server; raises if it isn't running


def load_bot() -> MargallaSlackBot | None:
    """Return the shared bot, or None if the server (or config) isn't available."""
    try:
        bot = get_bot()
    except Exception as exc:  # server down, timeout, missing key in .env...
        print(f"[web offline] {type(exc).__name__}: {exc}")
        return None
    # If the server stopped since we connected, drop the old connection and retry once.
    if not (bot.mcp and bot.mcp._thread and bot.mcp._thread.is_alive()):
        get_bot.clear()
        try:
            return get_bot()
        except Exception as exc:
            print(f"[web offline] {type(exc).__name__}: {exc}")
            return None
    return bot


def respond(text: str) -> str:
    """Answer, then clean the reply (private numbers, outside links, HTML) before showing it."""
    return guards.clean_reply(_respond(text), st.session_state.session_id)


def _respond(text: str) -> str:
    """Run the guards, then the shared agent. Always returns text for the lead."""
    session_id = st.session_state.session_id
    print(f"[web incoming] session={session_id}: {text[:MAX_CHARS]}")

    # Guard 1: rate limit (guards.py, shared with the Slack bot), before any Gemini call.
    if not guards.allow_message(session_id):
        return SLOW_DOWN_MESSAGE
    bot = load_bot()
    if bot is None:
        return OFFLINE_MESSAGE
    # Guard 2: long messages are refused without calling Gemini.
    if len(text) > MAX_CHARS:
        print(f"[too long] session={session_id}: {len(text)} characters")
        return TOO_LONG_MESSAGE

    try:
        reply = bot.answer_message(st.session_state.thread, session_id, text, session_id)
    except agent.ServerNotRunningError:
        get_bot.clear()
        return OFFLINE_MESSAGE
    except Exception as exc:
        print(f"[web error] session={session_id}: {type(exc).__name__}: {exc}")
        if not (bot.mcp._thread and bot.mcp._thread.is_alive()):
            get_bot.clear()
            return OFFLINE_MESSAGE
        return ERROR_MESSAGE
    print(f"[web reply] session={session_id}: {reply}")
    return reply


# ---------- page ----------

st.set_page_config(page_title="Margalla Estates", page_icon="🏠")

# Each browser session gets its own id, Gemini memory and message list.
if "session_id" not in st.session_state:
    st.session_state.session_id = f"web-{uuid.uuid4().hex[:8]}"
    st.session_state.thread = ThreadState()
    st.session_state.messages = []

st.title("Margalla Estates: find your property")
st.write("Ask about houses, flats and plots in Islamabad to rent or buy, in English or Roman Urdu.")

# st.text shows plain text: no HTML and no Markdown is ever rendered.
for role, content in st.session_state.messages:
    with st.chat_message(role):
        st.text(content)

prompt = st.chat_input("Type your message...")
if prompt and prompt.strip():
    prompt = prompt.strip()
    st.session_state.messages.append(("user", prompt))
    with st.chat_message("user"):
        st.text(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            answer = respond(prompt)
        st.text(answer)
    st.session_state.messages.append(("assistant", answer))

st.caption("Demo for Edversity: all listings are made up.")
