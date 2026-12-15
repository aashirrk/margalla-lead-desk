import argparse
import asyncio
import hmac
import os
import sys

from dotenv import dotenv_values
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer

import agent

HTTP_HOST = "127.0.0.1"
HTTP_PORT = 8765
HTTP_PATH = "/mcp"
HTTP_URL = f"http://{HTTP_HOST}:{HTTP_PORT}{HTTP_PATH}"


class BearerTokenVerifier(TokenVerifier):
    """Verify incoming Bearer tokens against MARGALLA_SERVER_TOKEN from .env."""

    def __init__(self, expected_token: str) -> None:
        self._expected_token = expected_token

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token or not hmac.compare_digest(token.strip(), self._expected_token):
            return None
        return AccessToken(
            token=token,
            client_id="margalla-client",
            scopes=[],
        )


def wrap_tool_result(result: dict) -> dict:
    """Wrap every MCP tool result with the same untrusted-data warning as agent.py."""
    return {
        "data": result,
        "warning": agent.TOOL_WARNING,
    }


def build_mcp_server(
    token_verifier: TokenVerifier | None = None,
    auth_settings: AuthSettings | None = None,
) -> MCPServer:
    """Create the Margalla Estates MCPServer reusing agent.py functions and contracts."""
    mcp = MCPServer(
        name="Margalla Estates Server",
        instructions=(
            "Margalla Estates real estate tools. Listing data is public-only "
            "(never owner details or internal notes). Visit and handoff tools "
            "create requests for staff only, never confirmed bookings."
        ),
        token_verifier=token_verifier,
        auth=auth_settings,
    )

    @mcp.tool(description=agent.TOOL_DESCRIPTIONS["search_listings"])
    def search_listings(
        area: str | None = None,
        property_type: str | None = None,
        buy_or_rent: str | None = None,
        max_budget_pkr: int | None = None,
    ) -> dict:
        return wrap_tool_result(
            agent.search_listings(
                area=area,
                property_type=property_type,
                buy_or_rent=buy_or_rent,
                max_budget_pkr=max_budget_pkr,
            )
        )

    @mcp.tool(description=agent.TOOL_DESCRIPTIONS["get_listing"])
    def get_listing(listing_id: str) -> dict:
        return wrap_tool_result(agent.get_listing(listing_id=listing_id))

    @mcp.tool(description=agent.TOOL_DESCRIPTIONS["score_lead"])
    def score_lead(
        budget_pkr: int | None = None,
        area: str | None = None,
        property_type: str | None = None,
        buy_or_rent: str | None = None,
        timeline: str | None = None,
        listing_id: str | None = None,
    ) -> dict:
        return wrap_tool_result(
            agent.score_lead(
                budget_pkr=budget_pkr,
                area=area,
                property_type=property_type,
                buy_or_rent=buy_or_rent,
                timeline=timeline,
                listing_id=listing_id,
            )
        )

    @mcp.tool(description=agent.TOOL_DESCRIPTIONS["request_site_visit"])
    def request_site_visit(
        listing_id: str,
        lead_name: str,
        preferred_day: str,
    ) -> dict:
        return wrap_tool_result(
            agent.request_site_visit(
                listing_id=listing_id,
                lead_name=lead_name,
                preferred_day=preferred_day,
                require_cli_confirm=False,
            )
        )

    @mcp.tool(description=agent.TOOL_DESCRIPTIONS["hand_to_agent"])
    def hand_to_agent(
        lead_name: str,
        summary: str,
        listing_id: str | None = None,
        contact_preference: str | None = None,
    ) -> dict:
        return wrap_tool_result(
            agent.hand_to_agent(
                lead_name=lead_name,
                summary=summary,
                listing_id=listing_id,
                contact_preference=contact_preference,
                require_cli_confirm=False,
            )
        )

    return mcp


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Margalla Estates MCP server (HTTP with bearer token or staff stdio)."
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help=f"Run Streamable HTTP server on {HTTP_URL} protected by MARGALLA_SERVER_TOKEN.",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="Run stdio transport (requires --role staff and matching STAFF_ADMIN_KEY).",
    )
    parser.add_argument(
        "--role",
        choices=["staff"],
        default=None,
        help="Role for stdio door. Must be 'staff'.",
    )
    parser.add_argument(
        "--staff-key",
        default="",
        help="Staff admin key matching STAFF_ADMIN_KEY in .env (alternative to STAFF_ADMIN_KEY env var).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    # Capture caller-provided STAFF_ADMIN_KEY before reading .env so .env cannot auto-approve itself.
    env_staff_key = os.environ.get("STAFF_ADMIN_KEY", "").strip()
    args = parse_args(argv)
    env_file = dotenv_values(agent.ENV_PATH)

    if args.http and (args.stdio or args.role):
        print(
            "Refused: choose either --http OR stdio with --role staff, not both.",
            file=sys.stderr,
        )
        sys.exit(1)

    if args.http:
        expected_token = (
            os.environ.get("MARGALLA_SERVER_TOKEN")
            or env_file.get("MARGALLA_SERVER_TOKEN")
            or ""
        ).strip()
        if not expected_token:
            print(
                "Refused: MARGALLA_SERVER_TOKEN is missing or empty in .env.",
                file=sys.stderr,
            )
            sys.exit(1)

        auth_settings = AuthSettings(
            issuer_url=f"http://{HTTP_HOST}:{HTTP_PORT}",
            resource_server_url=HTTP_URL,
            validate_token_resource=False,
        )
        mcp = build_mcp_server(
            token_verifier=BearerTokenVerifier(expected_token),
            auth_settings=auth_settings,
        )
        print(
            f"Margalla Estates MCP HTTP server listening on {HTTP_URL} (Bearer token required)",
            file=sys.stderr,
            flush=True,
        )
        asyncio.run(
            mcp.run_streamable_http_async(
                host=HTTP_HOST,
                port=HTTP_PORT,
                streamable_http_path=HTTP_PATH,
                json_response=True,
            )
        )
        return

    if args.role == "staff":
        expected_staff_key = (env_file.get("STAFF_ADMIN_KEY") or "").strip()
        if not expected_staff_key:
            print(
                "Refused: STAFF_ADMIN_KEY is missing or empty in .env.",
                file=sys.stderr,
            )
            sys.exit(1)

        provided_staff_key = (args.staff_key or env_staff_key).strip()
        if not provided_staff_key or not hmac.compare_digest(
            provided_staff_key, expected_staff_key
        ):
            print(
                "Refused: invalid or missing staff key. Pass --staff-key <key> or set "
                "STAFF_ADMIN_KEY in the environment to match .env.",
                file=sys.stderr,
            )
            sys.exit(1)

        mcp = build_mcp_server()
        mcp.run(transport="stdio")
        return

    print(
        "Refused: specify --http (Bearer token) or --role staff (with matching STAFF_ADMIN_KEY).",
        file=sys.stderr,
    )
    sys.exit(1)


if __name__ == "__main__":
    main()
