import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp.client.session import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
SERVER_URL = "http://127.0.0.1:8765/mcp"


async def run_client() -> None:
    load_dotenv(ENV_PATH)
    token = os.getenv("MARGALLA_SERVER_TOKEN", "").strip()
    if not token:
        print("Error: MARGALLA_SERVER_TOKEN is missing or empty in .env.", file=sys.stderr)
        sys.exit(1)

    headers = {"Authorization": f"Bearer {token}"}
    async with create_mcp_http_client(headers=headers) as http_client:
        async with streamable_http_client(SERVER_URL, http_client=http_client) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                tools_result = await session.list_tools()
                print("Available tools:")
                for tool in tools_result.tools:
                    first_line = (tool.description or "").splitlines()[0] if tool.description else ""
                    print(f"- {tool.name}: {first_line}")

                print("\nCalling get_listing for ME-103:")
                call_result = await session.call_tool("get_listing", {"listing_id": "ME-103"})
                if call_result.structured_content is not None:
                    print(json.dumps(call_result.structured_content, indent=2))
                else:
                    for block in call_result.content:
                        text = getattr(block, "text", None)
                        print(text if text is not None else block)


def main() -> None:
    asyncio.run(run_client())


if __name__ == "__main__":
    main()
