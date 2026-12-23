"""Margalla Estates lead assistant for Slack (slack_bolt, Socket Mode).

Run: uv run python slack_bot.py   (the Margalla Lead Server must be running:
     uv run python margalla_server.py --http)

All tools come from the Margalla Lead Server over HTTP, exactly like agent.py.
The Slack-free logic lives in MargallaSlackBot so fake_slack.py can test it.
"""

import os
import re
import threading
import time
from collections import deque
from typing import Callable

from dotenv import load_dotenv
from google.genai import types

import agent
import guards
import saved_state

BURST_WAIT_SECONDS = 3  # wait this long after the last message in a thread
YES_WORDS = {"yes", "haan", "ji"}
WRITE_TOOLS = {"request_site_visit", "hand_to_agent"}

# Extra rules for Slack, added on top of agent.py's SYSTEM_INSTRUCTION.
SLACK_RULES = """
- For a site visit, put both the day and the time in preferred_day (for example "Saturday 11:00 AM").
- When the lead has given everything a visit or handoff needs, call the tool directly. The system itself shows the lead the details and asks them to reply yes before anything is sent, so do not ask for that confirmation yourself."""

# Finds a time inside text like "Saturday 11 baje" or "Sunday 4:30 PM".
TIME_PATTERN = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.|baje|bje|bajay)(?!\w)"
    r"|\b\d{1,2}:\d{2}\b"
    r"|\b(?:morning|afternoon|evening|noon|subah|dopahar|shaam|sham)\b",
    re.IGNORECASE,
)
MENTION_PATTERN = re.compile(r"<@[A-Z0-9]+>")


def split_day_and_time(preferred_day: str) -> tuple[str, str]:
    """Split 'Saturday 11 baje' into ('Saturday', '11 baje'). Time is '' if none."""
    match = TIME_PATTERN.search(preferred_day)
    if not match:
        return preferred_day.strip(), ""
    day = (preferred_day[: match.start()] + preferred_day[match.end() :]).strip()
    day = re.sub(r"\s+(at|ko)$", "", day, flags=re.IGNORECASE).strip(" ,")
    return day, match.group(0).strip()


def is_yes(text: str) -> bool:
    """True if the whole message is just yes / haan / ji (any case, punctuation ok)."""
    return re.sub(r"[^\w\s]", "", text).strip().lower() in YES_WORDS


def wrap(data: dict) -> dict:
    """Wrap data like a server tool result, with the untrusted-data warning."""
    return {"data": data, "warning": agent.TOOL_WARNING}


class ThreadState:
    """Memory and buffers for one Slack thread."""

    def __init__(self, save_as: str | None = None) -> None:
        self.save_as = save_as  # name in waiting_requests.json (None = memory only)
        self.history: list[types.Content] = []  # Gemini conversation for this thread
        self.buffer: list[tuple[str, str]] = []  # (user, text) waiting for the burst timer
        self.generation = 0  # bumps on every new message, so only the last timer answers
        # Write tool waiting for the lead's "yes", read back from the file after a restart.
        self._pending: dict | None = saved_state.load(save_as) if save_as else None
        self.buffer_lock = threading.Lock()
        self.run_lock = threading.Lock()  # one answer per thread at a time

    @property
    def pending(self) -> dict | None:
        return self._pending

    @pending.setter
    def pending(self, waiting: dict | None) -> None:
        """Every change is written to the file too, so a restart can't lose it."""
        self._pending = waiting
        if self.save_as:
            saved_state.save(self.save_as, waiting)


class MargallaSlackBot:
    """Slack-independent bot logic. `post(channel, thread_ts, text)` sends a reply."""

    def __init__(
        self,
        post: Callable[[str, str, str], None],
        bot_user_id: str | None = None,
        sent_message: str | None = None,
    ) -> None:
        self.post = post
        self.bot_user_id = bot_user_id
        # Optional fixed reply after a confirmed request (web_chat.py uses one).
        self.sent_message = sent_message
        self.threads: dict[tuple[str, str], ThreadState] = {}
        self.seen_events: deque[tuple[str, str]] = deque(maxlen=2000)
        self.lock = threading.Lock()
        self.mcp: agent.MCPToolClient | None = None

    # ---------- start / stop ----------

    def __enter__(self) -> "MargallaSlackBot":
        # Connect to the Margalla Lead Server (bearer token from .env) and build Gemini.
        self.mcp = agent.MCPToolClient(agent.MCP_SERVER_URL, agent.get_mcp_token())
        self.mcp.__enter__()
        self.client, base_config = agent.build_client_and_config(self.mcp)
        self.config = base_config.model_copy(
            update={"system_instruction": agent.SYSTEM_INSTRUCTION + SLACK_RULES}
        )
        print(f"[ready] tools from server: {[t.name for t in self.mcp.tools]}")
        return self

    def __exit__(self, *exc) -> None:
        if self.mcp:
            self.mcp.close()

    # ---------- incoming events ----------

    def handle_event(self, event: dict) -> None:
        """Entry point for every Slack message / app_mention event."""
        user = event.get("user")
        channel = event.get("channel", "")
        ts = event.get("ts", "")

        # Ignore bots (including ourselves) and edits/deletes/other subtypes.
        if event.get("bot_id") or event.get("subtype") or not user or user == self.bot_user_id:
            print(f"[ignored bot/system message] channel={channel} ts={ts}")
            return

        # Ignore a Slack event we already handled (same channel + timestamp).
        with self.lock:
            if (channel, ts) in self.seen_events:
                print(f"[duplicate event ignored] channel={channel} ts={ts}")
                return
            self.seen_events.append((channel, ts))

        text = MENTION_PATTERN.sub("", event.get("text", "")).strip()
        thread_ts = event.get("thread_ts") or ts  # top-level message starts a new thread
        print(f"[incoming] thread={channel}/{thread_ts} user={user}: {text}")

        # Rate limit happens before any Gemini call (guards.py logs it).
        if not guards.allow_message(user):
            print(f"[rate limited] user={user} thread={channel}/{thread_ts}: {text}")
            return
        if not text:
            return

        state = self._thread(channel, thread_ts)
        with state.buffer_lock:
            state.buffer.append((user, text))
            state.generation += 1
            generation = state.generation
        # Burst handling: each new message restarts the 3-second wait.
        timer = threading.Timer(
            BURST_WAIT_SECONDS, self._flush, args=(channel, thread_ts, generation)
        )
        timer.daemon = True
        timer.start()

    def _thread(self, channel: str, thread_ts: str) -> ThreadState:
        with self.lock:
            if (channel, thread_ts) not in self.threads:
                self.threads[(channel, thread_ts)] = ThreadState(f"{channel}/{thread_ts}")
            return self.threads[(channel, thread_ts)]

    def tracks_thread(self, channel: str, thread_ts: str | None) -> bool:
        """True if the bot is already talking in this thread, or was before a restart."""
        if not thread_ts:
            return False
        return (channel, thread_ts) in self.threads or bool(
            saved_state.load(f"{channel}/{thread_ts}")
        )

    # ---------- answering ----------

    def _flush(self, channel: str, thread_ts: str, generation: int) -> None:
        """Runs 3 s after a message; answers only if no newer message came in."""
        state = self._thread(channel, thread_ts)
        with state.run_lock:
            with state.buffer_lock:
                if generation != state.generation or not state.buffer:
                    return  # a newer message restarted the wait
                batch, state.buffer = state.buffer, []
            label = f"{channel}/{thread_ts}"
            if len(batch) > 1:
                print(f"[burst] thread={label}: answering {len(batch)} messages together")
            try:
                reply = self._answer(state, batch, label)
            except agent.ServerNotRunningError:
                print(f"[error] {agent.MCP_UNAVAILABLE_MESSAGE}")
                reply = "Sorry, our system is offline right now. Please try again in a few minutes."
            except Exception as exc:  # never crash the bot on one bad message
                print(f"[error] thread={label}: {type(exc).__name__}: {exc}")
                reply = "Sorry, something went wrong. Please try again."
            if reply:
                # Hide private numbers, drop outside links and HTML before sending.
                reply = guards.clean_reply(reply, batch[-1][0])
                print(f"[reply] thread={label}: {reply}")
                self.post(channel, thread_ts, reply)

    def answer_message(self, state: ThreadState, user: str, text: str, label: str) -> str:
        """Answer one message right away, without the burst wait (used by web_chat.py)."""
        return self._answer(state, [(user, text)], label)

    def _answer(self, state: ThreadState, batch: list[tuple[str, str]], label: str) -> str:
        users = {user for user, _ in batch}
        last_user = batch[-1][0]
        combined = "\n".join(text for _, text in batch)

        # A visit/handoff is waiting for "yes": only that exact person saying yes runs it.
        if state.pending:
            pending = state.pending
            if users == {pending["user"]} and is_yes(combined):
                reply = self._run_confirmed(state, pending, combined, label)
                state.pending = None  # forget it only after it was sent
                return reply
            state.pending = None
            print(f"[confirmation] thread={label}: cancelled (got {combined!r} from {sorted(users)})")
            guards.log_block(
                "cancelled request", last_user,
                f"{pending['tool']} for {pending['args'].get('listing_id') or 'no listing'}: reply was not yes",
            )
            note = "Okay, I cancelled that request. Nothing was sent to our team."
            # Let Gemini know it was cancelled, then answer the new message normally.
            state.history.append(types.Content(role="model", parts=[types.Part.from_text(text=note)]))
            gemini_reply = self._run_gemini(state, combined, last_user)
            return f"{note}\n{gemini_reply}".strip()

        return self._run_gemini(state, combined, last_user)

    def _run_gemini(self, state: ThreadState, text: str, user: str) -> str:
        """agent.py's loop (rules, 5-turn cap, reply checks) with a Slack tool gate."""
        # Daily cap for the whole app: no Gemini call at all once it's used up.
        if guards.daily_cap_reached():
            guards.log_block("daily cap", user, f"{guards.DAILY_GEMINI_CAP} Gemini calls used today")
            return guards.BUSY_MESSAGE
        history_size = len(state.history)
        _, reply = agent.run_agent_turn_loop(
            guards.CappedGeminiClient(self.client),  # counts every Gemini call
            state.history,
            self.config,
            text,
            tool_executor=lambda name, args: self._execute(state, user, name, args),
        )
        if not reply and guards.daily_cap_reached():  # cap ran out mid-answer
            del state.history[history_size:]  # drop the half-finished turn
            guards.log_block("daily cap", user, f"{guards.DAILY_GEMINI_CAP} Gemini calls used today")
            return guards.BUSY_MESSAGE
        return reply or "Sorry, I couldn't answer that just now. Please try again."

    def _execute(self, state: ThreadState, user: str, name: str, args: dict) -> dict:
        """Read tools run now. Write tools never run here: they wait for the lead's yes."""
        if name not in WRITE_TOOLS:
            return self.mcp.call_tool(name, args)

        problem = self._missing_details(name, args)
        if problem:
            return wrap({"error": problem})
        if state.pending:
            return wrap({"error": "Another request is already waiting for the lead's reply."})

        state.pending = {"tool": name, "args": dict(args), "user": user}
        print(f"[confirmation] waiting for yes from user={user} before running {name}")
        return {
            **wrap({"status": "shown to the lead, waiting for them to reply yes; nothing sent yet"}),
            "pause_with_reply": self._preview(name, args),
        }

    @staticmethod
    def _missing_details(name: str, args: dict) -> str:
        """Code-level check so we never ask for a yes on an incomplete request."""
        if not agent._is_valid_lead_name(args.get("lead_name")):
            return "Missing lead_name: ask the lead for their name."
        if name == "request_site_visit":
            if not str(args.get("listing_id") or "").strip():
                return "Missing listing_id: ask which listing they want to visit."
            day, visit_time = split_day_and_time(str(args.get("preferred_day") or ""))
            if not day:
                return "Missing preferred_day: ask which day they want to visit."
            if not visit_time:
                return "Missing visit time: ask what time they want to visit, then put day and time in preferred_day."
        if name == "hand_to_agent" and not str(args.get("summary") or "").strip():
            return "Missing summary: describe what the lead needs."
        return ""

    @staticmethod
    def _preview(name: str, args: dict) -> str:
        """Exactly what will be sent, written by code (not Gemini)."""
        if name == "request_site_visit":
            day, visit_time = split_day_and_time(args["preferred_day"])
            details = (
                f"• Listing: {args['listing_id']}\n"
                f"• Day: {day}\n"
                f"• Time: {visit_time}\n"
                f"• Name: {args['lead_name']}"
            )
            what = "this site visit request"
        else:
            lines = [f"• Name: {args['lead_name']}"]
            if args.get("listing_id"):
                lines.append(f"• Listing: {args['listing_id']}")
            if args.get("contact_preference"):
                lines.append(f"• Contact: {args['contact_preference']}")
            lines.append(f"• Request: {args['summary']}")
            details = "\n".join(lines)
            what = "this request to a staff member"
        return (
            f"I will send {what} to our team:\n{details}\n"
            "Reply yes (or haan / ji) to send it. Anything else cancels it."
        )

    def _run_confirmed(self, state: ThreadState, pending: dict, text: str, label: str) -> str:
        """The lead said yes: now (and only now) call the write tool on the server."""
        name, args = pending["tool"], pending["args"]
        print(f"[confirmation] thread={label}: user={pending['user']} said yes, running {name}")
        print(f"  Tool requested: {name}")
        print(f"  Inputs: {args}")
        result = self.mcp.call_tool(name, args)
        print(f"  Returned: {result}")

        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        if data.get("status") == "request sent to staff":
            if self.sent_message:
                reply = self.sent_message
            elif name == "request_site_visit":
                day, visit_time = split_day_and_time(args["preferred_day"])
                reply = (
                    f"Request sent to our team: visit to {args['listing_id']} on {day} at "
                    f"{visit_time} for {args['lead_name']}. Our staff will contact you to confirm it."
                )
            else:
                reply = f"Request sent to our team, {args['lead_name']}. A staff member will contact you."
        else:
            error = str(data.get("error") or data.get("status") or "unknown problem")
            reply = f"Sorry, I couldn't send that request: {error.split('. ')[0].rstrip('.')}."

        # Keep this thread's memory in step with what happened.
        state.history.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
        state.history.append(types.Content(role="model", parts=[types.Part.from_text(text=reply)]))
        return reply

    def wait_idle(self, timeout: float = 180) -> None:
        """Block until no thread has queued messages or a running answer (for tests)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                states = list(self.threads.values())
            if all(not s.buffer and not s.run_lock.locked() for s in states):
                return
            time.sleep(0.2)


def main() -> None:
    """Connect to Slack in Socket Mode and hand events to MargallaSlackBot."""
    load_dotenv(agent.ENV_PATH)
    bot_token = os.getenv("SLACK_BOT_TOKEN", "").strip()
    app_token = os.getenv("SLACK_APP_TOKEN", "").strip()
    if not bot_token or not app_token:
        print("Error: SLACK_BOT_TOKEN and SLACK_APP_TOKEN must be set in .env.")
        return

    # Imported here so fake_slack.py never needs a Slack connection.
    from slack_bolt import App
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    app = App(token=bot_token)
    bot_user_id = app.client.auth_test()["user_id"]

    def post(channel: str, thread_ts: str, text: str) -> None:
        # Plain text only: no Slack formatting, links or @mentions in replies.
        app.client.chat_postMessage(
            channel=channel, thread_ts=thread_ts, text=guards.slack_plain(text), mrkdwn=False
        )

    try:
        with MargallaSlackBot(post, bot_user_id) as bot:

            @app.event("app_mention")
            def on_mention(event):
                bot.handle_event(event)

            @app.event("message")
            def on_message(event):
                # DMs always count. In channels, follow-ups (like "yes") count only in
                # threads the bot is already in; messages that mention the bot arrive
                # as app_mention instead.
                if event.get("channel_type") == "im":
                    bot.handle_event(event)
                elif f"<@{bot_user_id}>" not in event.get("text", "") and bot.tracks_thread(
                    event.get("channel", ""), event.get("thread_ts")
                ):
                    bot.handle_event(event)

            print("Margalla Slack bot running (Socket Mode). Ctrl+C to stop.")
            SocketModeHandler(app, app_token).start()
    except agent.ServerNotRunningError:
        print(agent.MCP_UNAVAILABLE_MESSAGE)
    except RuntimeError as exc:
        print(f"Error: {exc}")


if __name__ == "__main__":
    main()
