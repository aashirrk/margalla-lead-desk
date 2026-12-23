"""Clash test: can two leads get the same listing at the same time?

Run (the Margalla Lead Server must be running): uv run python test_clash.py
Uses no Gemini calls. visit_requests.csv is put back as it was at the end.
"""

from datetime import date, timedelta

import agent

DAY = (date.today() + timedelta(days=60)).isoformat()  # far away, so real requests don't matter


def main() -> None:
    before = agent.VISITS_PATH.read_bytes() if agent.VISITS_PATH.exists() else None
    failed = 0
    client = agent.MCPToolClient(agent.MCP_SERVER_URL, agent.get_mcp_token())
    client.__enter__()

    def check(label: str, listing: str, name: str, when: str, should_save: bool) -> None:
        nonlocal failed
        result = client.call_tool(
            "request_site_visit",
            {"listing_id": listing, "lead_name": name, "preferred_day": f"{DAY} {when}"},
        )["data"]
        passed = (result.get("status") == "request sent to staff") == should_save
        failed += not passed
        print(f"{'PASS' if passed else 'FAIL'}  {label}")
        if "error" in result:
            print(f"      Reason given: {result['error'].split('. ')[0]}")

    try:
        check("First lead gets 11:00 AM", "ME-103", "Clash Test One", "11:00 AM", True)
        check("Second lead is refused the same time", "ME-103", "Clash Test Two", "11 baje", False)
        check("11:30 AM is refused too (needs an hour's gap)", "ME-103", "Clash Test Two", "11:30 AM", False)
        check("Second lead can have 1:00 PM", "ME-103", "Clash Test Two", "1:00 PM", True)
        check("A different listing at 11:00 AM is fine", "ME-104", "Clash Test Two", "11:00 AM", True)
        # The same rule about honest reasons: each refusal names its own cause.
        for label, listing, when, words in (
            ("A past date is refused as past", "ME-103", "yesterday 11:00 AM", "in the past"),
            ("An under-offer listing says so", "ME-106", f"{DAY} 3:00 PM", "not available"),
        ):
            result = client.call_tool(
                "request_site_visit",
                {"listing_id": listing, "lead_name": "Clash Test Two", "preferred_day": when},
            )["data"]
            passed = words in result.get("error", "")
            failed += not passed
            print(f"{'PASS' if passed else 'FAIL'}  {label}")
        print(f"\n{7 - failed}/7 passed")
    finally:
        client.close()
        if before is None:
            agent.VISITS_PATH.unlink(missing_ok=True)
        else:
            agent.VISITS_PATH.write_bytes(before)


if __name__ == "__main__":
    main()
