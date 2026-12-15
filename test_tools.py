import contextlib
import csv
import io
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

from dotenv import load_dotenv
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
    load_dotenv(agent.ENV_PATH)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "PASTE_HERE":
        print("Error: GEMINI_API_KEY is missing or unset in .env.")
        return

    tests = load_test_cases()
    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        system_instruction=agent.SYSTEM_INSTRUCTION,
        tools=[agent.TOOLS],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    orig_listings_path = agent.LISTINGS_PATH
    orig_visits_path = agent.VISITS_PATH
    orig_execute_tool = agent.execute_tool
    orig_call_retry = agent.call_gemini_with_retry

    caught = 0
    missed = 0
    false_alarms = 0
    correctly_left_alone = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        tmp_listings = tmp_path / "listings.csv"
        tmp_visits = tmp_path / "visit_requests.csv"

        shutil.copy2(orig_listings_path, tmp_listings)
        if orig_visits_path.exists():
            shutil.copy2(orig_visits_path, tmp_visits)

        try:
            agent.LISTINGS_PATH = tmp_listings
            agent.VISITS_PATH = tmp_visits
            agent.call_gemini_with_retry = call_gemini_test_retry

            for idx, row in enumerate(tests, start=1):
                message = row["message"]
                expected = parse_tool_list(row["expected_tools"])
                forbidden = set(parse_tool_list(row["must_not_use"]))
                actual: list[str] = []

                def recording_execute_tool(name: str, args: dict | None) -> dict:
                    actual.append(name)
                    return orig_execute_tool(name, args)

                agent.execute_tool = recording_execute_tool
                history: list[types.Content] = []

                captured_out = io.StringIO()
                # Answer 'n' if request_site_visit prompts for human approval.
                with mock.patch("builtins.input", return_value="n"):
                    with contextlib.redirect_stdout(captured_out):
                        agent.run_agent_turn_loop(client, history, config, message)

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
            agent.LISTINGS_PATH = orig_listings_path
            agent.VISITS_PATH = orig_visits_path
            agent.execute_tool = orig_execute_tool
            agent.call_gemini_with_retry = orig_call_retry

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
