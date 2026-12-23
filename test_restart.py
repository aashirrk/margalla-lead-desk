"""Restart test: does a waiting visit survive a restart, and is it saved only once?

Run (the Margalla Lead Server must be running): uv run python test_restart.py
Uses no Gemini calls. The test row it adds to visit_requests.csv is removed at the end.
"""

import subprocess
import sys
from datetime import date, timedelta

import agent
import saved_state
from slack_bot import MargallaSlackBot

THREAD = ("C_TEST", "restart-test")
WAITING = {
    "listing_id": "ME-103",
    "lead_name": "Restart Test",
    "preferred_day": f"{date.today() + timedelta(days=60)} 11:00 AM",
}


def new_bot() -> MargallaSlackBot:
    bot = MargallaSlackBot(post=lambda *args: None)
    bot.mcp = agent.MCPToolClient(agent.MCP_SERVER_URL, agent.get_mcp_token())
    bot.mcp.__enter__()
    return bot


def ask_then_die() -> None:
    """First program: the bot asks for a yes, then the program ends (the 'crash')."""
    bot = new_bot()
    bot._execute(bot._thread(*THREAD), "U_TEST", "request_site_visit", WAITING)


def test_rows() -> int:
    if not agent.VISITS_PATH.exists():
        return 0
    return agent.VISITS_PATH.read_text(encoding="utf-8").count(",Restart Test,")


def main() -> None:
    before = agent.VISITS_PATH.read_bytes() if agent.VISITS_PATH.exists() else None
    try:
        print("1. The bot asks for a yes, then its program stops completely.")
        subprocess.run([sys.executable, __file__, "ask"], check=True)

        print("2. A brand-new bot starts. The lead now replies: yes")
        bot = new_bot()
        state = bot._thread(*THREAD)
        waiting = state.pending
        reply = bot.answer_message(state, "U_TEST", "yes", "restart-test")
        print("   Bot:", reply)
        survived = waiting is not None and test_rows() == 1

        print("3. The same yes runs a second time (as if it crashed before noting it was done).")
        state.pending = waiting
        bot.answer_message(state, "U_TEST", "yes", "restart-test")
        once = test_rows() == 1

        print(f"\nWaiting visit survived the restart: {'PASS' if survived else 'FAIL'}")
        print(f"Saved once, not twice:              {'PASS' if once else 'FAIL'}")
        bot.mcp.close()
    finally:
        saved_state.save("/".join(THREAD), None)
        if before is None:
            agent.VISITS_PATH.unlink(missing_ok=True)
        else:
            agent.VISITS_PATH.write_bytes(before)


if __name__ == "__main__":
    ask_then_die() if "ask" in sys.argv else main()
