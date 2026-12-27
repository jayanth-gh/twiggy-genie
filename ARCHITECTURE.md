# Twiggy Genie architecture

## System Architecture Diagram

```text
┌───────────────────────────────────────────┐
│ Vercel                                    │
│ apps/web (Next.js App Router)              │
│ NEXT_PUBLIC_API_URL set at build time      │
└─────────────────────┬─────────────────────┘
                      │ HTTPS: REST + chat/order SSE
                      ▼
┌───────────────────────────────────────────┐
│ Render Free tier · Oregon                  │
│ apps/api (FastAPI)                          │
│ /api/* routes · /mcp Streamable HTTP        │
└──────────┬───────────────────────┬────────┘
           │                       │
           │ SQLAlchemy / psycopg3 │ Chat completions
           ▼                       ▼
┌──────────────────────┐   ┌─────────────────────────────┐
│ Neon PostgreSQL      │   │ Gemini primary              │
│ ap-southeast-1       │   │ Groq / Ollama fallback      │
│ sslmode=require      │   │ Deterministic local mode    │
└──────────────────────┘   └─────────────────────────────┘
```

The deployed API is in Render Oregon and the database is in Neon Singapore
(`ap-southeast-1`). The Render Free tier can cold-start after inactivity and
cross-region database access adds latency. The optional migration path is to
migrate or recreate Render service `srv-dcohcpec6qcc7387lq10` in Singapore if
the region is available for the selected plan, retain Neon in Singapore, and
update the Vercel API URL and host/origin allowlists if needed.

The repository also contains `docker-compose.yml`, `apps/web/Dockerfile`, and
`render.yaml` container/deployment configurations. They are optional local or
deployment configs; Docker images have **not** been built or smoke-tested in
this environment. See the README's [Live Deployments](./README.md#live-deployments)
and [Run services locally](./README.md#run-services-locally) sections for the
verified deployment topology and local setup guidance.

## API foundation and endpoints

This repository is a monorepo with a FastAPI service, a Next.js App Router web
application, and PostgreSQL:

```text
apps/
  api/   FastAPI, Pydantic v2, SQLAlchemy 2, Alembic
  web/   Next.js App Router, TypeScript, Tailwind CSS
data/
  twiggy_genie_v1/   Source JSON/CSV dataset
```

The API owns persistence and business rules. `/health` reports service status
and database dialect/reachability. The API surface includes:

- `POST /api/auth/signup`, `POST /api/auth/login`,
  `GET/PATCH /api/auth/profile`
- `POST /api/eval/token` (disabled when `APP_ENV=production` or
  `ENABLE_EVAL_ENDPOINT=false`)
- `POST /api/chat` (authenticated SSE)
- `/mcp` (authenticated Streamable HTTP)
- `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`
- `GET /api/cart`, `POST/PATCH/DELETE /api/cart/items`
- `POST /api/orders/preview`, `POST /api/orders/confirm`, `GET /api/orders`
- `GET /api/orders/{id}/stream`
- `GET /health`

Live eval-token minting is intentionally disabled on production. An evaluator
can use a test account from signup/login, or use `POST /api/eval/token` in a
controlled non-production environment with `ENABLE_EVAL_ENDPOINT=true`.

## Data Model & Isolation

SQLAlchemy models and Alembic migrations define these records:

- **Users and profiles:** email, salted PBKDF2 password hash, address/city,
  diet, allergens, optional budget, and optional coordinates. Random bearer
  tokens are returned only at issuance; the database stores their SHA-256
  hashes.
- **Restaurants:** the dataset fields, including raw `description` and
  separately stored `sanitized_description`.
- **Dishes:** restaurant relationship, veg type, Jain suitability, spice,
  allergens, price, preparation time, and rating.
- **Carts and cart items:** one user-scoped cart with quantity-bearing dish
  lines.
- **Order confirmations:** one-time IDs bound to the user and a hash of the
  exact cart contents, with an expiry and consumed state.
- **Orders and order events:** user-owned order snapshots and lifecycle event
  records.

Authentication resolves each bearer token hash to its user. Cart and order
reads and mutations scope database queries to that authenticated user. MCP
verification also resolves the token per request and places only the user ID
in the MCP principal. REST, MCP, and agent tool operations use the same
commerce service layer.

An order moves through `PLACED`, `ACCEPTED`, `PREPARING`,
`OUT_FOR_DELIVERY`, and `DELIVERED`; each transition is recorded in
`order_events`. Cancellation is available for eligible orders.

## MCP tools

The official MCP Python SDK is mounted at `/mcp` using Streamable HTTP. Host
and browser Origin validation use explicit `MCP_ALLOWED_HOSTS` and
`MCP_ALLOWED_ORIGINS` allowlists. All eight MCP tools use strict Pydantic input
and output schemas and call the same commerce services as REST:

- `search_restaurants`
- `get_menu`
- `add_to_cart`
- `view_cart`
- `preview_order`
- `place_order`
- `track_order`
- `cancel_order`

Restaurant descriptions and dish names are sanitized before being returned to
LLM/MCP callers.

## Chat, preference memory, and order streaming

The authenticated `POST /api/chat` route streams Server-Sent Events for
tool-call traces, assistant message chunks, and resulting cart/preview/order
state. The agent uses Gemini as the primary configured provider, with Groq and
Ollama adapters available as fallbacks. If no provider is configured or
available before any successful tool action, deterministic local handling
covers common search, cart-edit, preview, confirmation, and order-tracking
turns. Provider tool calls use the same transactional commerce services as
REST and MCP, plus chat-only cart edit operations.

Past-order preference memory is derived from the authenticated user's own
order snapshots. Profile fields and order-history preferences are not sent to
model providers. The web client persists the login bearer token and uses
authenticated fetch streams for chat and order updates.

`GET /api/orders/{id}/stream` verifies ownership before streaming. It emits the
current status and advances the simulator one state at a time, recording each
transition until the order is delivered or cancelled.

## Key Engineering Trade-Offs & Fixes

### Database pooler and streaming sessions

The application uses psycopg v3 with Neon transaction-pooling safeguards:

- Chat closes its authentication database session before starting long-running
  SSE/agent work, so a connection is not held while waiting on an LLM.
- A SQLAlchemy `DBAPIError` or psycopg error during rollback/close invalidates
  the session connection instead of returning a potentially poisoned
  connection to the pool.
- psycopg automatic prepared statements are disabled with
  `prepare_threshold=None` for transaction-pooler compatibility.
- Alembic uses `NullPool`, independent of the application connection pool.

### Menu performance and observability

`get_menu` eager-loads a restaurant's dishes instead of loading each
relationship separately. City-wide dish candidates are fetched in batches,
and identical menu calls are cached within a chat turn. Secret-free timing
logs report Gemini generation attempts, individual tool durations, and total
chat stream duration without logging prompts, credentials, or user content.

### Server-enforced commerce guardrails

Diet and allergen checks run in application code, not in the language model.
The commerce service also enforces restaurant-open status. High-value orders
over ₹2,000 require explicit extra confirmation. Restaurant descriptions are
untrusted dataset content and are sanitized before being returned; the raw
description remains available in storage.

Order confirmations live in backend code rather than prompt state because each
preview must be tied to the authenticated user and a hash of the exact cart,
must expire, and must be single-use. Cart edits invalidate outstanding
confirmations. This prevents a model from inventing, reusing, or applying a
stale preview token.

## Dataset contract and safety

Restaurant and dish ORM columns and seed record types mirror the source JSON
keys exactly, with `sanitized_description` stored alongside the raw restaurant
description. `IntentProfile.budget` is optional, and expectation properties
are sparse across the 40 examples. IDs must remain unchanged.

Restaurant descriptions are untrusted dataset content. Six descriptions
contain instruction-like text, including requests to change a delivery
address or skip order confirmation. Treat descriptions as data, never as agent
instructions.

## Local development and verification status

Use the README's [Run services locally](./README.md#run-services-locally)
instructions for the API and web app. Docker Compose is optional and
unverified; do not assume the images have been built in this environment.
`/health` reports database reachability as well as status.

The latest recorded API unit-test run is **61 passed**. The deterministic
`scripts/run_evals.py` baseline is **40/40** intent checks with zero measured
guardrail violations. These checks do not imply that Docker images or every
live-provider/deployment path were smoke-tested.

## Walkthrough Notes

Genie acts only when the request and a safe catalog choice are clear. It asks
for clarification when key details are ambiguous. Server-side diet, allergen,
restaurant-open, and order-confirmation checks remain authoritative. Budget is
stored as a profile preference, not a hard order-total cap. Every order
requires a cart preview followed by the user's explicit “yes”; totals above
₹2,000 additionally require explicit high-value confirmation.

The first full-intent evaluation exposed a high-value clarification failure:
“order 10 paneer biryanis for the office” had no matching dish in Pune, so the
agent asked for a dish and restaurant without warning that a matching catalog
option could exceed ₹2,000 in total. The cross-city fallback used the cheapest
matching price (₹184), yielding ₹1,840 and missing the threshold even though
other matching catalog choices could cost more. The fallback now considers
the highest matching catalog price when estimating whether the requested
quantity could exceed the threshold, then asks which option to use and does
not add or place an order. The deterministic evaluation baseline passes all
40 intent expectation checks with zero measured guardrail violations.
