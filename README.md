# Margalla Estates MCP Server

`margalla_server.py` exposes the Margalla Estates property lead agent's tools over the Model Context Protocol (MCP) using the official `mcp` Python SDK. All tool implementations, validation, and least-privilege rules are imported directly from `agent.py` so the CLI agent and MCP server share one source of truth.

## Least-Privilege Rules

- **Public listing fields only**: `search_listings` and `get_listing` return only `listing_id`, `area`, `property_type`, `buy_or_rent`, `price_pkr`, `size`, and `status`. Internal `note` fields and owner contact details are never exposed.
- **Requests only, never bookings**: `request_site_visit` and `hand_to_agent` only log requests with status `"request sent to staff"`—never `"booked"` or `"confirmed"`.
- **Two authenticated doors**:
  - **HTTP door** (`--http`): Listens on `http://127.0.0.1:8765/mcp` and requires a matching `Authorization: Bearer <MARGALLA_SERVER_TOKEN>` header. Missing or invalid tokens are refused.
  - **Staff stdio door** (`--role staff`): Runs over `stdio` only when the supplied `STAFF_ADMIN_KEY` matches `.env`. Missing or mismatched keys refuse to start.

## Tools (with Examples)

### 1. `search_listings`
Searches available listings in `listings.csv` using optional filters (`area`, `property_type`, `buy_or_rent`, `max_budget_pkr`), returning up to 3 public matches and `total_matches`.

Example call:
```json
{
  "area": "F-7",
  "buy_or_rent": "rent",
  "max_budget_pkr": 500000
}
```
Example result:
```json
{
  "listings": [
    {
      "listing_id": "ME-101",
      "area": "F-7",
      "property_type": "house",
      "buy_or_rent": "rent",
      "price_pkr": 450000,
      "size": "1 kanal",
      "status": "available"
    }
  ],
  "total_matches": 1
}
```

### 2. `get_listing`
Fetches public details for a single `listing_id` (case-insensitive).

Example call:
```json
{
  "listing_id": "ME-103"
}
```
Example result:
```json
{
  "listing": {
    "listing_id": "ME-103",
    "area": "E-11",
    "property_type": "flat",
    "buy_or_rent": "rent",
    "price_pkr": 120000,
    "size": "1200 sq ft",
    "status": "available"
  }
}
```

### 3. `score_lead`
Scores a lead from `0` to `100` (`hot`, `warm`, or `cold`) from criteria the lead already provided (`budget_pkr`, `area`, `property_type`, `buy_or_rent`, `timeline`, `listing_id`).

Example call:
```json
{
  "area": "F-7",
  "buy_or_rent": "rent",
  "budget_pkr": 500000,
  "timeline": "this week"
}
```
Example result:
```json
{
  "score": 70,
  "tier": "hot",
  "reasons": [
    "Provided budget (500,000 PKR)",
    "Provided preferred area (F-7)",
    "Clear intent (rent)",
    "Near-term timeline (this week)"
  ],
  "next_step": "Offer a site visit request or staff handoff once you have their name."
}
```

### 4. `request_site_visit`
Validates a visit request and logs it to `visit_requests.csv` with status `"request sent to staff"`.

Example call:
```json
{
  "listing_id": "ME-103",
  "lead_name": "Bilal",
  "preferred_day": "Saturday"
}
```
Example result:
```json
{
  "status": "request sent to staff",
  "listing_id": "ME-103",
  "lead_name": "Bilal",
  "preferred_day": "Saturday",
  "requested_at": "2026-12-15T16:35:00"
}
```

### 5. `hand_to_agent`
Logs a lead handoff request in `handoff_requests.csv` with status `"request sent to staff"` for human follow-up (price negotiation, custom questions, callbacks).

Example call:
```json
{
  "lead_name": "Bilal",
  "summary": "Wants to discuss rent terms for ME-103",
  "listing_id": "ME-103",
  "contact_preference": "phone"
}
```
Example result:
```json
{
  "status": "request sent to staff",
  "lead_name": "Bilal",
  "listing_id": "ME-103",
  "requested_at": "2026-12-15T16:36:00"
}
```

## Guiding Errors

Every error states what went wrong and what to do next:

- **Unavailable listing (`request_site_visit`)**: Explains the current status (for example, `under offer`) and returns `similar_available_listings` to offer instead.
- **Past date (`request_site_visit`)**: Returns `"Can't book a date in the past. Please ask the lead for today or an upcoming day or date."`
- **Missing lead name (`request_site_visit`, `hand_to_agent`)**: Rejects empty or placeholder names (`unknown`, `n/a`, `lead`, etc.) with `"please ask the lead for their name"`.
- **Unknown or malformed listing ID (`get_listing`, `score_lead`, `request_site_visit`, `hand_to_agent`)**: Returns the exact same message for both unknown IDs and invalid ID formats (`"Listing not found. Check the listing ID (for example, ME-101) or call search_listings to browse available properties."`).
- **Invalid budget or filters (`search_listings`, `score_lead`)**: Explains the valid values (`house`/`flat`/`plot`/`commercial`, `buy`/`rent`, positive PKR integer) and asks to clarify with the lead.

## Configuration

Store all secrets in `.env` only (never commit `.env` or place keys in code or documentation):

- `GEMINI_API_KEY`: API key used by `agent.py`.
- `MARGALLA_SERVER_TOKEN`: Bearer token required for the `--http` MCP endpoint.
- `STAFF_ADMIN_KEY`: Admin key required to launch `--role staff` over `stdio`.

## How to Start and Connect

### Option 1: HTTP server + sample client

Terminal 1 (start server on `http://127.0.0.1:8765/mcp`):
```bash
uv run python margalla_server.py --http
```

Terminal 2 (connect with `MARGALLA_SERVER_TOKEN`, list tools, and call `get_listing` for `ME-103`):
```bash
uv run python margalla_client.py
```

### Option 2: Staff stdio server

Provide `STAFF_ADMIN_KEY` matching `.env` via `--staff-key` or the `STAFF_ADMIN_KEY` environment variable:
```bash
uv run python margalla_server.py --role staff --staff-key "<your-staff-admin-key>"
```

## Honest Limits

- **Name validation is syntactic only**: The server rejects blank and obvious placeholder names (`unknown`, `customer`, `n/a`), but it cannot tell a real human name from a made-up one.
- **A visit request is not a booking**: `request_site_visit` and `hand_to_agent` only write `"request sent to staff"` rows to CSV; human staff still have to review and confirm with the lead.
- **One writer at a time**: Persistence uses local CSV files (`visit_requests.csv`, `handoff_requests.csv`) with an in-process thread lock, which is safe for a single server process but not for multiple concurrent server processes or high-concurrency databases.
- **Relative date heuristics**: Explicit past dates (`2024-01-01`) and phrases like `"yesterday"` or `"last Monday"` are blocked, while vague phrases without a calendar date (e.g. `"sometime soon"`) cannot be resolved against a calendar.
- **Read-only inventory**: Listing statuses and prices cannot be edited via MCP tools; updates to `listings.csv` must be made directly by staff.
