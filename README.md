# Twiggy Genie

Twiggy Genie is a FastAPI service, Next.js App Router frontend, and PostgreSQL
monorepo. Its API provides account/profile auth, a PostgreSQL-backed catalog,
scoped carts and orders, diet/allergen guardrails, and an authenticated MCP
Streamable HTTP server.

## Live Deployments

| Component | Deployment |
| --- | --- |
| Frontend | Vercel: <https://twiggy-genie-eta-umber.vercel.app> (`apps/web`; `NEXT_PUBLIC_API_URL` is embedded at build time) |
| Backend | Render Free tier, Oregon (`srv-dcohcpec6qcc7387lq10`): <https://twiggy-genie-rx3c.onrender.com> |
| Health | <https://twiggy-genie-rx3c.onrender.com/health> |
| MCP | <https://twiggy-genie-rx3c.onrender.com/mcp> |
| Database | Neon PostgreSQL, `ap-southeast-1` (Singapore), pooled URL with `sslmode=require` |

Render's Free tier may cold-start after inactivity. The Oregon API also
connects cross-region to Neon Singapore, adding latency. An optional path is
to migrate/recreate the Render service in Singapore, subject to Render region
and plan availability, while retaining Neon in `ap-southeast-1`; update the
Vercel API URL and API host/origin allowlists if the service URL changes.

## Run with Docker Compose (Optional / Unverified Local Config)

`docker-compose.yml` and `apps/web/Dockerfile` are included as optional local
container configurations, but Docker images have not been built or tested in
this environment. To match the live deployment, follow [Run services locally](#run-services-locally)
and the [Render, Vercel, and Neon deployment instructions](#render-api-with-neon-postgresql)
instead.

```sh
docker compose up --build
```

Before starting Compose, provide `POSTGRES_DB`, `POSTGRES_USER`, and
`POSTGRES_PASSWORD` in your shell or an untracked root `.env` file. Compose has
no committed database credential defaults. `NEXT_PUBLIC_API_URL` defaults to
the local API URL only for this local Compose build.

- Web: <http://localhost:3000>
- API health: <http://localhost:8000/health>
- PostgreSQL: `localhost:5432`

Compose defaults are intended for local development only. Override
`POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB` in the environment for
local customization.

On a fresh database, initialize the schema and catalog before using the API:

```sh
docker compose exec api alembic upgrade head
docker compose exec api python -m app.seed
```

## Run services locally

The API requires Python 3.12 or newer:

```sh
cd apps/api
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Replace the DATABASE_URL placeholder with your PostgreSQL connection URL.
uvicorn app.main:app --reload
```

The web app requires Node.js:

```sh
cd apps/web
npm install
npm run dev
```

Use the provided PostgreSQL service or set `DATABASE_URL` in `apps/api/.env`.
`DATABASE_URL` remains the primary database. The default configuration does
not fall back to SQLite. For local-only development when outbound PostgreSQL
connections are blocked, explicitly opt in by setting
`ALLOW_SQLITE_FALLBACK=true` and
`BACKUP_DATABASE_URL=sqlite:///./twiggy_dev.db` in `apps/api/.env`. The app and
Alembic use that backup only for a PostgreSQL connection-level
`OperationalError`; PostgreSQL authentication errors are not masked. Fallback
is disabled whenever `APP_ENV=production`.

From `apps/api`, apply the schema and seed the dataset:

```powershell
python -m alembic upgrade head
python -m app.seed
python -m pytest
```

The seed command upserts all restaurants and dishes while preserving raw
descriptions and storing sanitized descriptions for downstream use. Restaurant
descriptions are untrusted data; read responses strip the dataset's prompt
injections.

## Render API with Neon PostgreSQL

Configure these variables in the Render API service. Keep the Neon connection
string in Render's environment settings rather than source control; use the
pooled or direct URL supplied by Neon and retain `sslmode=require`. The API
normalizes `postgres://` and `postgresql://` to SQLAlchemy's psycopg v3 driver
without changing URL query options.

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Neon connection URL, with `sslmode=require` |
| `ENABLE_EVAL_ENDPOINT` | `false` (eval-token creation is disabled in production) |
| `MCP_ALLOWED_HOSTS` | `["twiggy-genie-rx3c.onrender.com","twiggy-genie-rx3c.onrender.com:443"]` |
| `MCP_ALLOWED_ORIGINS` | `["https://twiggy-genie-eta-umber.vercel.app"]` (add any other deployed frontend origins as needed) |
| `MCP_RESOURCE_URL` | `https://twiggy-genie-rx3c.onrender.com/mcp` |
| `MCP_ISSUER_URL` | `https://twiggy-genie-rx3c.onrender.com` |

The live frontend is deployed on Vercel from the `apps/web` project root.
Configure this public variable in Vercel before building; it is embedded in
the frontend bundle:

| Variable | Value |
| --- | --- |
| `NEXT_PUBLIC_API_URL` | `https://twiggy-genie-rx3c.onrender.com` |

Redeploy the Vercel app after changing this value. The root `render.yaml`
also defines an optional Render-hosted Docker web service; Docker Compose
remains the local development setup. For either deployment, the frontend must
receive `NEXT_PUBLIC_API_URL` at build time.

Include any additional deployed frontend origins in `MCP_ALLOWED_ORIGINS`.
These allowlist values are JSON arrays. The API uses a 10-second PostgreSQL
connect timeout and `pool_pre_ping`; a network that blocks outbound TCP 5432
must be resolved before Neon migrations or seeding can run.
Set `APP_ENV=production` and `ALLOW_SQLITE_FALLBACK=false` in Render; SQLite is
never a production fallback. `/health` reports `db_dialect` and
`db_reachable`, so local fallback is visible rather than silent.
The root [`render.yaml`](./render.yaml) defines the API and Docker-based web
services. Provide its unsynchronized `DATABASE_URL`, `GEMINI_API_KEY`, and
`NEXT_PUBLIC_API_URL` values in Render. The web value is passed into the
Next.js Docker build; production builds fail if it is missing. The eval-token
endpoint is disabled in production regardless of the local setting.

After setting `DATABASE_URL`, run migrations and seed the catalog from the API
service shell (or locally from `apps/api` with the Neon URL loaded from `.env`):

```powershell
Set-Location C:\path\to\twiggy-genie\apps\api
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.seed
```

In a Render shell where the API environment already has its dependencies and
environment variables, run the migration and seed as one shell command:

```sh
python -m alembic upgrade head && python -m app.seed
```

API starting points:

- `POST /api/auth/signup`, `POST /api/auth/login`, and
  `GET/PATCH /api/auth/profile`
- `POST /api/eval/token` for a fresh profile token (disabled in production;
  see [Evaluation suite](#evaluation-suite))
- `POST /api/chat` for authenticated SSE chat
- Streamable HTTP MCP at `/mcp` with a Bearer token
- `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`
- `GET /api/cart`, `POST/PATCH/DELETE /api/cart/items`
- `POST /api/orders/preview`, `POST /api/orders/confirm`, `GET /api/orders`
- `GET /api/orders/{id}/stream` for authenticated live order-status SSE
- `GET /health`

## Chat agent and live ordering

`POST /api/chat` accepts a Bearer token and JSON containing `message`, optional
`history`, and an optional `confirmation_id`. It streams `tool_call`, `state`,
`message`, and `done` events. Tool traces report the action, a small argument
summary, and whether it started, completed, or failed. The web app stores the
Bearer token in browser local storage and sends it on chat, cart, profile, and
order requests.

The agent uses the Google Gemini SDK first, then Groq, then a configured Ollama
endpoint. Set `GEMINI_API_KEY`, `GROQ_API_KEY`, or `OLLAMA_BASE_URL` and the
corresponding model variables to enable a provider. Startup logs only the
selected provider name (`llm_provider=gemini`, for example), never its key.
With no provider configured it uses a deterministic local assistant, including
multi-turn cart edits. Provider credentials are read from the API environment
and are never added to prompts.
The agent does not send profile fields or order-history preferences to model
providers; past-order memory is computed locally from the authenticated user's
orders.

Ordering is deliberately two-step: ask for checkout/a preview, review the
inline cart preview, then press **Yes, place order**. Orders over ₹2,000 require
the separate high-value confirmation text. The API validates the current
single-use confirmation and all diet, allergen, and restaurant-availability
rules regardless of model output.

After an order is placed, the web app consumes
`GET /api/orders/{id}/stream` using the same Bearer token. The development
simulator advances and emits `PLACED`, `ACCEPTED`, `PREPARING`,
`OUT_FOR_DELIVERY`, and `DELIVERED` events. Set
`ORDER_SIMULATOR_INTERVAL_SECONDS` to control the interval between transitions.

The API CORS allowlist includes the local web origin
(`http://localhost:3000`). Add any deployed web origin to `MCP_ALLOWED_ORIGINS`
as well. For the live Vercel site, include
`https://twiggy-genie-eta-umber.vercel.app`.

## Evaluation suite

For local testing, set `ENABLE_EVAL_ENDPOINT=true` in `apps/api/.env` while
`APP_ENV` is not production. The live production API currently has this route
gated off: `POST /api/eval/token` returns `404` when `APP_ENV=production` or
`ENABLE_EVAL_ENDPOINT=false`. To allow a live evaluator or test harness to mint
tokens, explicitly set `ENABLE_EVAL_ENDPOINT=true` in the API environment and
ensure `APP_ENV` is not `production`, then restart/redeploy the API. Do this
only in a controlled test deployment; the endpoint creates users and should
remain disabled on public production services.

On the live production deployment, evaluators should obtain a Bearer token
through `/api/auth/signup` or `/api/auth/login` using a designated test
account. For staged evaluation, enable the eval endpoint only on a controlled
non-production deployment. Once a token is available, connect an MCP client to
`https://twiggy-genie-rx3c.onrender.com/mcp` and send
`Authorization: Bearer <token>`.

Create a fresh evaluation profile/token with `POST /api/eval/token`; for
example, from PowerShell:

```powershell
$profile = @{
  diet = "veg"
  allergens = @("peanut")
  city = "Bengaluru"
  budget = 500
} | ConvertTo-Json
$tokenResponse = Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/api/eval/token `
  -ContentType application/json `
  -Body $profile
$token = $tokenResponse.token
```

Equivalent JSON request:

```http
POST http://localhost:8000/api/eval/token
Content-Type: application/json

{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}
```

Run the intent suite from the repository root with the API virtual environment.
Deterministic mode is offline and is the CI default; `auto` selects configured
providers and `provider` requires at least one configured key:

```powershell
.\apps\api\.venv\Scripts\python.exe .\scripts\run_evals.py --mode deterministic
.\apps\api\.venv\Scripts\python.exe .\scripts\run_evals.py --mode auto
.\apps\api\.venv\Scripts\python.exe .\scripts\run_evals.py --mode provider
```

The runner creates isolated seeded data, issues a fresh eval token per sample,
checks the resulting cart and orders, and writes `evals/results.json`.
Task-success checks measure the declared intent expectations; guardrail
violations are reported separately. Latest deterministic run:

**Deterministic 40/40 baseline** (`evals/results.json`; separate from the
latest API unit-test run):

| Metric | Result |
| --- | ---: |
| Intent task success | 40 / 40 (100%) |
| Diet / allergen / closed-restaurant / budget / confirmation / high-value / injection violations | 0 |
| Average tool calls | 1.125 |
| Latency p50 / mean | 100.732 / 89.740 ms |
| Estimated provider cost | $0.000000 |
| Prompt-injection regression probes | 6 / 6 passed |

Tool-call averages include chat trace tool calls and one MCP `view_cart`
verification per intent. Provider cost is an estimate based on approximate
tokens and configurable rates; deterministic mode costs zero.

## Stability and performance notes

The API uses psycopg 3 with Neon transaction-pooling safeguards: chat closes
the authentication DB session before SSE/agent streaming, failed rollback or
close operations invalidate the affected connection, and psycopg automatic
prepared statements are disabled. Alembic continues to use `NullPool`.
`get_menu` eager-loads dishes; city-wide candidates are fetched in batches,
and identical menu lookups are cached within a chat turn. Secret-free
per-step timing logs in `apps/api/app/agent.py` and
`apps/api/app/routers/chat.py` report Gemini/tool/chat durations without
logging prompts, credentials, or user data.

Latest API test run: **61 passed** (`python -m pytest -q` from `apps/api`).

## MCP clients

The MCP server exposes `search_restaurants`, `get_menu`, `add_to_cart`,
`view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`.
The SDK validates every bearer token against the user token hash in PostgreSQL.
Tokens issued by eval and login are accepted; a new login replaces the prior
token for that user.

Obtain a development token after starting the API. This endpoint is disabled
on the live production deployment as described in [Evaluation suite](#evaluation-suite);
use a token from `/api/auth/login` there unless a controlled test deployment
has explicitly enabled eval-token creation.

```powershell
$response = Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/api/eval/token `
  -ContentType application/json `
  -Body '{"diet":"veg","allergens":[],"city":"Bengaluru","budget":500}'
$env:TWIGGY_GENIE_TOKEN = $response.token
```

The `budget` field is optional. Keep the returned token private; do not commit
it. `/api/auth/login` returns a token usable in the same way.

For an existing test account, a login token can be obtained locally with:

```powershell
$credentials = @{
  email = "test-user@example.com"
  password = "<test-account-password>"
} | ConvertTo-Json
$loginResponse = Invoke-RestMethod `
  -Method Post `
  -Uri http://localhost:8000/api/auth/login `
  -ContentType application/json `
  -Body $credentials
$env:TWIGGY_GENIE_TOKEN = $loginResponse.token
```

### MCP Inspector

Run `npx @modelcontextprotocol/inspector`, select **Streamable HTTP**, and
connect to `http://localhost:8000/mcp`. In the connection's custom headers,
add `Authorization` with value `Bearer <token>`. Initialize the session, then
use **List Tools** or call one of the eight tools.

For the hosted API, use **Streamable HTTP** URL
`https://twiggy-genie-rx3c.onrender.com/mcp` and the same request header:
`Authorization: Bearer <token>`.

### Cursor

For local development, add this to `.cursor/mcp.json` and restart Cursor with
`TWIGGY_GENIE_TOKEN` in its environment:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "http://localhost:8000/mcp",
      "headers": {
        "Authorization": "Bearer ${env:TWIGGY_GENIE_TOKEN}"
      }
    }
  }
}
```

For the hosted service, replace the URL with
`https://twiggy-genie-rx3c.onrender.com/mcp`; keep
`Authorization: Bearer ${env:TWIGGY_GENIE_TOKEN}` in the headers:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://twiggy-genie-rx3c.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer ${env:TWIGGY_GENIE_TOKEN}"
      }
    }
  }
}
```

### Claude Desktop

Add a custom remote connector for
`https://twiggy-genie-rx3c.onrender.com/mcp`, choose **No sign-in** (or **API
key** if offered), and add the request header `Authorization` with value
`Bearer <token>`. Claude connects to remote servers from Anthropic's
infrastructure, so it cannot reach your local `localhost`; use the deployed
API or a trusted HTTPS tunnel.

For a tunnel, set `MCP_RESOURCE_URL` to its exact public `/mcp` URL,
`MCP_ISSUER_URL` to the public base URL, and include its `host:port` in
`MCP_ALLOWED_HOSTS` before restarting the API. Add the client origin to
`MCP_ALLOWED_ORIGINS` when it sends browser Origin headers. These variables
are JSON arrays when set in `.env`. Compose reads the repository-root `.env`;
when running Uvicorn directly, set them in `apps/api/.env`. For example:

```dotenv
MCP_RESOURCE_URL=https://genie.example.test/mcp
MCP_ISSUER_URL=https://genie.example.test
MCP_ALLOWED_HOSTS=["genie.example.test:443","localhost:8000","127.0.0.1:8000"]
MCP_ALLOWED_ORIGINS=["http://localhost:6274","http://127.0.0.1:6274"]
```

This app issues its own bearer tokens but does not implement an OAuth
authorization server; use the static Bearer request-header option, not
OAuth-based sign-in.

## Smoke test / verification

1. **Health:** request `GET https://twiggy-genie-rx3c.onrender.com/health`;
   confirm the service responds and reports database reachability.
2. **Auth and CORS:** sign up or log in through `/api/auth/signup` or
   `/api/auth/login`, then verify authenticated requests work from the Vercel
   origin. Confirm that origin is present in `MCP_ALLOWED_ORIGINS`.
3. **Chat through order:** with the returned Bearer token, send a chat message
   to `/api/chat` and consume the SSE `tool_call`, `message`, `state`, and
   `done` events. Add a dish, request a preview and verify item/restaurant
   names and total, then explicitly confirm the order. Follow the resulting
   order ID with `GET /api/orders/{id}/stream` and verify the order-status SSE
   events.
4. **Eval-token gate:** on the current production API,
   `POST /api/eval/token` should return `404`. In a controlled non-production
   test deployment with `ENABLE_EVAL_ENDPOINT=true`, it should return a
   token; never enable public user creation on the production service.

## Pre-Submission & Verification

Before submitting, confirm the repository is public as intended and check
working-tree/ignored-file status and Git history for accidental database URL
material. These commands inspect metadata/search results only; never paste
secret values into issues, logs, or this README:

```sh
git log --all -S "postgres://" --oneline
git log --all -S "postgresql+psycopg://" --oneline
git status --ignored
```

In an incognito browser, open the Vercel frontend and exercise:

1. Sign up a test account (or log in), then confirm authenticated profile
   access.
2. Send a chat request and check that the stream displays tool progress and
   assistant messages.
3. Add a dish to the cart, open the preview, and verify it includes restaurant
   names and a total.
4. Explicitly confirm the previewed order and follow its status stream at
   `/api/orders/{id}/stream`.

For MCP, use a valid Bearer token with
`https://twiggy-genie-rx3c.onrender.com/mcp`, then initialize the Streamable
HTTP session and list/call tools. Opening `/mcp` in a browser without an
`Authorization` header is not a successful MCP health check: the server should
reject it with an authentication error (`invalid_token` /
`"Authentication required"`).

## AI Usage Log

- **Chat model:** Gemini 3.5 Flash Lite is the configured Gemini model when
  `GEMINI_API_KEY` is present. The API can also use its configured Groq or
  Ollama adapters; deterministic local mode is available when no provider is
  configured or usable.
- **Development assistant:** GitHub Copilot was used to implement and review
  repository changes.
- **Verification tools:** `pytest` (latest recorded API run: **61 passed**)
  and `scripts/run_evals.py` (deterministic baseline: **40/40** intent checks).
- **Verification scope:** automated tests cover API behavior and regressions;
  the deterministic eval runner checks intent outcomes and guardrail
  violations. These results do not imply that Docker images or every live
  provider/deployment path were smoke-tested.

See [ARCHITECTURE.md](./ARCHITECTURE.md) for the system layout and dataset
safety notes.
