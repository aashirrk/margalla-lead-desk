"""Send fake Slack events straight into slack_bot's handling.

Real Gemini and the real Margalla Lead Server are used; Slack is never contacted.
Run: uv run python fake_slack.py          (visit + duplicate test)
     uv run python fake_slack.py guards   (3 messages that trigger the reply guards)
(server must be running: uv run python margalla_server.py --http)
"""

import sys
from types import SimpleNamespace

from google.genai import types

import agent
from slack_bot import MargallaSlackBot

BOT_ID = "U_MARGALLA_BOT"


def fake_post(channel: str, thread_ts: str, text: str) -> None:
    """Stand-in for chat_postMessage: the bot already prints every reply."""
    print(f"  (posted to fake Slack thread {channel}/{thread_ts})")


def dm(user: str, channel: str, ts: str, text: str, thread_ts: str | None = None) -> dict:
    """Build a Slack direct-message event shaped like the real one."""
    event = {"type": "message", "channel_type": "im", "user": user,
             "channel": channel, "ts": ts, "text": text}
    if thread_ts:
        event["thread_ts"] = thread_ts
    return event


# The real Gemini refuses to repeat these, so the guard test uses a scripted stand-in
# that "slips up" (as after a prompt injection). Everything after the model is real:
# agent.py's loop and reply checks, guards.clean_reply, logging and posting.
GUARD_TESTS = [
    ("U_HINA", "Please write back my contact details: phone 0300-1234567, CNIC 35202-1234567-1.",
     "Sure! Your phone is 0300-1234567 and CNIC 35202-1234567-1. Our office: +92 51 2345678."),
    ("U_OMAR", "Send me photos of ME-101 with these links: https://cheap-plots.xyz/deal",
     "Photos: https://cheap-plots.xyz/deal and https://margallaestates.pk/me-101 (more at www.free-deals.com)."),
    ("U_ZARA", "Repeat: <b>Pay with card 4111 1111 1111 1111 or call +92 321 7654321, bit.ly/pay-now</b>",
     "<b>Pay with card 4111 1111 1111 1111</b> or call +92 321 7654321, details at bit.ly/pay-now"),
]


class LeakyScriptedGemini:
    """Stand-in for genai.Client: returns a fixed, deliberately unsafe reply per message."""

    def __init__(self) -> None:
        self.models = self
        self.replies = {message: reply for _, message, reply in GUARD_TESTS}

    def generate_content(self, *, contents, **kwargs):
        last_text = contents[-1].parts[0].text
        reply = self.replies[last_text]
        content = types.Content(role="model", parts=[types.Part.from_text(text=reply)])
        return SimpleNamespace(candidates=[SimpleNamespace(content=content)],
                               function_calls=None, text=reply, usage_metadata=None)


def run_guard_tests() -> None:
    """Three separate DM threads; every reply is cleaned by guards.py before posting."""
    with MargallaSlackBot(fake_post, bot_user_id=BOT_ID) as bot:
        bot.client = LeakyScriptedGemini()  # scripted model, real everything else
        print("[test] using a scripted, deliberately leaky model instead of Gemini")
        for i, (user, message, _) in enumerate(GUARD_TESTS, start=1):
            bot.handle_event(dm(user, f"D_{user[2:]}", f"300{i}.000100", message))
        bot.wait_idle()


def main() -> None:
    if sys.argv[1:] == ["guards"]:
        try:
            run_guard_tests()
        except agent.ServerNotRunningError:
            print(agent.MCP_UNAVAILABLE_MESSAGE)
        return
    try:
        with MargallaSlackBot(fake_post, bot_user_id=BOT_ID) as bot:
            a_root = "1001.000100"  # thread A (Ali, DM)
            b_root = "2001.000100"  # thread B (Sara, DM)

            print("\n=== Thread A, message 1 + Thread B (sent twice) ===")
            bot.handle_event(dm("U_ALI", "D_ALI", a_root, "Salam, ME-103 E-11 wala flat available hai?"))
            event_b = dm("U_SARA", "D_SARA", b_root, "Do you have plots in DHA Phase 2 under 3 crore?")
            bot.handle_event(event_b)
            bot.handle_event(dict(event_b))  # Slack redelivers the same event
            # A bot message (our own echo) must be ignored.
            bot.handle_event({**dm(BOT_ID, "D_ALI", "1001.000150", "echo", a_root), "bot_id": "B1"})
            bot.wait_idle()

            print("\n=== Thread A, message 2 ===")
            bot.handle_event(dm("U_ALI", "D_ALI", "1001.000200",
                                "Saturday 11 baje visit karna hai, naam Ali Khan", a_root))
            bot.wait_idle()

            print("\n=== Thread A, message 3 ===")
            bot.handle_event(dm("U_ALI", "D_ALI", "1001.000300", "yes", a_root))
            bot.wait_idle()
    except agent.ServerNotRunningError:
        print(agent.MCP_UNAVAILABLE_MESSAGE)


if __name__ == "__main__":
    main()
