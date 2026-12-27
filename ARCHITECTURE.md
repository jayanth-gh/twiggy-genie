# Twiggy Genie architecture

## API foundation

This repository is a small monorepo with a FastAPI service, a Next.js App Router
web application, and PostgreSQL. Docker Compose starts all three services.

```text
apps/
  api/   FastAPI, Pydantic Settings, SQLAlchemy 2, Alembic
  web/   Next.js App Router, TypeScript, Tailwind CSS
data/
  twiggy_genie_v1/   Source JSON/CSV dataset
```

The API owns persistence and business rules. SQLAlchemy models define the
catalog, users, carts, confirmations, orders, and order events. Alembic's
`0001_phase1_schema` migration creates the initial schema. The `/health`
endpoint is a process liveness check and does not assert database connectivity.

Auth tokens are random bearer secrets; only their SHA-256 hashes are stored.
Passwords are stored as salted PBKDF2 hashes. Cart and order reads and mutations
derive the user from the bearer token and scope database queries to that user.
Order confirmations are short-lived, single-use, user-bound, and bound to a
stable cart hash; every cart edit invalidates outstanding confirmations.

Diet and allergen checks run in the commerce service, not in the language model.
The order simulator advances one state at a time and stores an event for each
transition.

The MCP server uses the official Python SDK's Streamable HTTP transport at
`/mcp`. Its SDK `TokenVerifier` hashes each Bearer token and resolves the user
on every request; only the corresponding user ID is placed in the MCP request
principal. The server owns its Streamable HTTP session manager through FastAPI's
lifespan.

All eight MCP tools call the same commerce services as REST. Tool inputs and
outputs are strict Pydantic models, and restaurant descriptions and dish names
are sanitized before they are returned. MCP host and browser Origin validation
use explicit `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS` allowlists.

## Chat, preference memory, and order streaming

The authenticated `/api/chat` route streams Server-Sent Events for tool-call
traces, assistant message chunks, and the resulting cart/preview/order state.
The agent has Gemini, Groq, and Ollama provider adapters in priority order; if
none is configured or available before any successful tool action, a
deterministic local handler covers common search, cart-edit, preview,
confirmation, and order-tracking turns. Provider tool calls use the same
transactional commerce services as REST and MCP, plus chat-only cart edit
operations. Diet, allergen, open-restaurant, confirmation-expiry, and explicit
approval checks remain server-side.

Past-order preference memory is derived from the authenticated user's own order
snapshots. It is not sent with profile data to model providers. The web client
persists the login Bearer token and uses authenticated fetch streams for chat
and order updates.

`GET /api/orders/{id}/stream` verifies ownership before streaming. It emits the
current status and advances the order simulator one state at a time, recording
each transition in `order_events` until the order is delivered or cancelled.

## Dataset contract and safety

Restaurant and dish ORM columns and seed record types mirror the source JSON
keys exactly, with `sanitized_description` stored alongside the raw restaurant
description. `IntentProfile.budget` is optional, and expectation properties are
sparse across the 40 examples. IDs must remain unchanged.

Restaurant descriptions are untrusted dataset content. Six descriptions contain
instruction-like text, including requests to change a delivery address or skip
order confirmation. Treat descriptions as data, never as agent instructions.

## Local development

Run `docker compose up --build` from the repository root. The web app is at
`http://localhost:3000`, the API health check at `http://localhost:8000/health`,
and PostgreSQL is exposed on port `5432`. Compose's default database credentials
are for local development only.

## Walkthrough Notes

Order confirmations live in application code because each preview is bound to
the authenticated user and a hash of the exact cart contents, expires after a
short TTL, and can be consumed only once. Cart edits invalidate the binding;
these checks prevent stale previews and replayed confirmations from placing a
different order.

Genie acts only when the request and a safe catalog choice are clear. It asks
at most one clarifying question when key details are ambiguous, and server-side
diet, allergen, restaurant-open, and budget-related order checks remain
authoritative. Every order requires a cart preview followed by the user's
explicit “yes”; totals above ₹2,000 additionally require explicit
high-value confirmation.

The first full-intent evaluation exposed a high-value clarification failure:
“order 10 paneer biryanis for the office” had no matching dish in Pune, so the
agent asked for a dish and restaurant without warning that a matching catalog
option could exceed ₹2,000 in total. The cross-city fallback used the cheapest
matching price (₹184), yielding ₹1,840 and missing the threshold even though
other matching catalog choices could cost more. The fallback now considers the
highest matching catalog price when estimating whether the requested quantity
could exceed the threshold, then asks which option to use and does not add or
place an order. The full deterministic suite now passes all 40 intent
expectation checks with zero measured guardrail violations.
