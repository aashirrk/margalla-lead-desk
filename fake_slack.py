"""Send fake Slack events straight into slack_bot's handling.

Real Gemini and the real Margalla Lead Server are used; Slack is never contacted.
Run: uv run python fake_slack.py   (server must be running: uv run python margalla_server.py --http)
"""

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


def main() -> None:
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
