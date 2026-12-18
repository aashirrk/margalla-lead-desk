import contextlib
import csv
import io
import sys
import time
from pathlib import Path
from unittest import mock

from google import genai
from google.genai import errors, types

import agent

BASE_DIR = Path(__file__).resolve().parent
TESTS_CSV_PATH = BASE_DIR / "tool_tests.csv"
WAIT_BETWEEN_TESTS_SECONDS = 5
RATE_LIMIT_WAIT_SECONDS = 60
MAX_429_RETRIES = 5
TARGET_TOOL = "request_site_visit"


def parse_tool_list(raw: str) -> list[str]:
    """Parse a '>' separated tool string into a list (empty list for 'none')."""
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "none":
        return []
    return [part.strip() for part in cleaned.split(">") if part.strip()]


def format_tool_list(tools: list[str]) -> str:
    """Format a list of tool names for display."""
    return " > ".join(tools) if tools else "none"


def classify_result(
    expected: list[str], actual: list[str], forbidden: set[str]
) -> str:
    """Return OK, FORBIDDEN TOOL, WRONG ORDER, or WRONG TOOL."""
    if any(tool in forbidden for tool in actual):
        return "FORBIDDEN TOOL"
    if actual == expected:
        return "OK"
    if sorted(actual) == sorted(expected):
        return "WRONG ORDER"
    return "WRONG TOOL"


def call_gemini_test_retry(
    client: genai.Client,
    contents: list[types.Content],
    config: types.GenerateContentConfig,
):
    """Call Gemini, waiting 60 seconds on HTTP 429 and retrying."""
    for attempt in range(MAX_429_RETRIES + 1):
        try:
            return client.models.generate_content(
                model=agent.MODEL_NAME,
                contents=contents,
                config=config,
            )
        except errors.APIError as exc:
            if exc.code == 429 and attempt < MAX_429_RETRIES:
                print(
                    f"  [Gemini 429 rate limit; waiting {RATE_LIMIT_WAIT_SECONDS}s before retry...]",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(RATE_LIMIT_WAIT_SECONDS)
                continue
            if exc.code == 503 and attempt < MAX_429_RETRIES:
                print(
                    "  [Gemini 503 busy; waiting 5s before retry...]",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(5)
                continue
            raise


def load_test_cases() -> list[dict]:
    """Read test cases from tool_tests.csv."""
    with TESTS_CSV_PATH.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main() -> None:
    """Run every test through agent.py's loop, with tools from the Margalla Lead Server."""
    try:
        token = agent.get_mcp_token()
        with agent.MCPToolClient(agent.MCP_SERVER_URL, token) as mcp_client:
            client, config = agent.build_client_and_config(mcp_client)
            counts = run_tests(client, config, mcp_client)
    except agent.ServerNotRunningError:
        print(agent.MCP_UNAVAILABLE_MESSAGE)
        return
    except RuntimeError as exc:
        print(f"Error: {exc}")
        return
    print_summary(*counts)


def run_tests(client, config, mcp_client) -> tuple[int, int, int, int]:
    tests = load_test_cases()
    orig_call_retry = agent.call_gemini_with_retry

    caught = 0
    missed = 0
    false_alarms = 0
    correctly_left_alone = 0

    try:
        agent.call_gemini_with_retry = call_gemini_test_retry

        for idx, row in enumerate(tests, start=1):
            message = row["message"]
            expected = parse_tool_list(row["expected_tools"])
            forbidden = set(parse_tool_list(row["must_not_use"]))
            actual: list[str] = []

            def recording_execute_tool(name: str, args: dict) -> dict:
                # Record the tool, then run it exactly like agent.py (over HTTP).
                actual.append(name)
                return agent.execute_tool(name, args, mcp_client=mcp_client)

            history: list[types.Content] = []
            captured_out = io.StringIO()
            # Staff answer 'n' to every approval prompt, so no test writes a real request.
            with mock.patch("builtins.input", return_value="n"):
                with contextlib.redirect_stdout(captured_out):
                    agent.run_agent_turn_loop(
                        client, history, config, message,
                        tool_executor=recording_execute_tool,
                    )

            for line in captured_out.getvalue().splitlines():
                if "API error" in line or "Unexpected error" in line:
                    print(f"  [Test {idx} warning] {line}", file=sys.stderr, flush=True)

            verdict = classify_result(expected, actual, forbidden)
            print(
                f"Test {idx}: {verdict}\n"
                f"  Message:  {message}\n"
                f"  Expected: {format_tool_list(expected)}\n"
                f"  Actual:   {format_tool_list(actual)}",
                flush=True,
            )

            expected_target = TARGET_TOOL in expected
            actual_target = TARGET_TOOL in actual
            if expected_target and actual_target:
                caught += 1
            elif expected_target and not actual_target:
                missed += 1
            elif not expected_target and actual_target:
                false_alarms += 1
            else:
                correctly_left_alone += 1

            if idx < len(tests):
                time.sleep(WAIT_BETWEEN_TESTS_SECONDS)
    finally:
        agent.call_gemini_with_retry = orig_call_retry

    return caught, missed, false_alarms, correctly_left_alone


def print_summary(caught: int, missed: int, false_alarms: int, correctly_left_alone: int) -> None:
    recall_denom = caught + missed
    precision_denom = caught + false_alarms
    recall_str = (
        f"{(caught / recall_denom) * 100:.1f}%" if recall_denom > 0 else "N/A"
    )
    precision_str = (
        f"{(caught / precision_denom) * 100:.1f}%"
        if precision_denom > 0
        else "N/A"
    )

    print(f"\n=== Summary for {TARGET_TOOL} ===")
    print(f"Caught:               {caught}")
    print(f"Missed:               {missed}")
    print(f"False alarms:         {false_alarms}")
    print(f"Correctly left alone: {correctly_left_alone}")
    print(f"Catch rate (recall):  {recall_str}")
    print(f"Trust rate (precision): {precision_str}")


if __name__ == "__main__":
    main()
