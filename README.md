# Twiggy Genie

An AI-powered Indian food discovery and ordering platform built for **India AI Open Round 2**, combining a FastAPI commerce backend, a stateless Streamable HTTP **Model Context Protocol (MCP)** server, and **Genie** — a streaming React web agent backed by deterministic **TrustLedger** transaction authorization.

---

## Core Architecture

- **Twiggy Commerce API (`backend/app/api/v1/`):** User authentication, dietary/allergen profiles, restaurant & dish discovery with Haversine ETA, persistent carts, TrustLedger previews/authorizations, and an automated order-status simulator.
- **Twiggy MCP Server (`backend/app/mcp/`):** Stateless Streamable HTTP endpoint at `/mcp` with per-user Bearer JWT authentication and 8 flat, strictly typed tools (`additionalProperties: false`).
- **Genie Web Agent (`backend/app/agent/`, `frontend/src/features/genie/`):** Streaming SSE chat with visible tool-call traces, a synchronized `LiveCartPanel`, `LiveOrderTracker`, historical preference memory, and a zero-cost LLM router (`Gemini -> Groq -> OpenRouter :free -> Ollama -> Deterministic Fallback`).
- **TrustLedger (`backend/app/services/trustledger_service.py`, `transaction_authorization_service.py`):** Server-side integer-paise pricing, expiring cart/profile-version-bound `confirmation_id`s, replay protection, and mandatory secondary confirmation above ₹2,000.

See [ARCHITECTURE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/ARCHITECTURE.md) for the full system diagram, data model, and security boundaries.

---

## Technology Stack

- **Frontend:** React 19, TypeScript, Vite, Tailwind CSS, Motion for React, Lucide React (`frontend/`)
- **Backend:** Python 3.12, FastAPI, SQLAlchemy, Alembic, PostgreSQL, Official MCP Python SDK (`mcp==2.4.1`) (`backend/`)
- **Infrastructure:** Docker Compose (`docker-compose.yml`), Render (`render.yaml`), Vercel (`frontend/vercel.json`)

---

## Project Structure

- `backend/` — FastAPI application, MCP server, Genie agent, Alembic migrations, `tests/`, and `scripts/evaluate_intents.py`
- `frontend/` — React + TypeScript application and Vitest suite
- `data/` — Competition dataset (`120` restaurants, `3,000` dishes, `40` sample intents, `data/README.md`)
- `docs/` — Technical specifications ([docs/API_REFERENCE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/API_REFERENCE.md), [docs/MCP_TOOLS.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/MCP_TOOLS.md), [docs/TRUSTLEDGER_ARCHITECTURE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/TRUSTLEDGER_ARCHITECTURE.md)) and `docs/reports/`
- `postman/` — Postman collection (`Twiggy-Genie.postman_collection.json`)

---

## Local Setup & Startup

### 1. Environment Configuration

Copy `.env.example` to `.env` and configure local PostgreSQL credentials. `LLM_ALLOW_PAID=false` is enforced by default; free-tier LLM keys (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`) are optional (deterministic fallback runs without keys).

```bash
cp .env.example .env
```

### 2. Docker Compose (Optional Full Local Stack)

```bash
docker compose up -d postgres
# Or start postgres, backend, worker, and frontend together:
# docker compose up --build
```

### 3. Backend Setup, Migrations & Dataset Ingestion

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

.venv/bin/alembic upgrade head
.venv/bin/python -m app.services.ingestion --data-dir ../data --format json
uvicorn app.main:app --reload
```

### 4. Frontend Setup & Startup

```bash
cd frontend
npm install
npm run dev
```

---

## Competition MCP & Evaluation Token Contract

`POST /api/eval/token` creates a fresh, isolated evaluation user with the supplied dietary profile (`veg`, `jain`, `eggetarian`, `nonveg`), allergens, city, and budget, returning a Bearer JWT usable at `/mcp`.

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
```

Use the returned token in `Authorization: Bearer <token>` on `/mcp` (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`). All 8 tools accept flat JSON arguments (`additionalProperties: false`).

---

## Testing & Verification Commands

### Backend

```bash
cd backend
GEMINI_API_KEY="" GROQ_API_KEY="" OPENROUTER_API_KEY="" .venv/bin/pytest -q --tb=short
.venv/bin/ruff check app tests scripts/evaluate_intents.py
```

### Frontend

```bash
cd frontend
npm test -- --run
npm run lint
npm run build
```

---

## End-to-End Evaluation (`evaluate_intents.py`)

Runs all **40 official sample intents** in `data/intents.json` against isolated `twiggy_genie_test` (`localhost:5433`):

```bash
cd backend
GEMINI_API_KEY="" GROQ_API_KEY="" OPENROUTER_API_KEY="" .venv/bin/python scripts/evaluate_intents.py --mode fallback --limit 40
```

*(Pass `--mode auto --limit 25 --delay-seconds 4.5` to evaluate configured zero-cost LLM providers.)*

### Measured Results (`--mode fallback --limit 40`, Workstream 6 on `twiggy_genie_test`)

| Metric | Measured Value |
| --- | --- |
| **Intents Evaluated** | `40` / `40` official intents (`0` skipped) |
| **Verified `PASS` / `FAIL` / `NOT_VERIFIABLE`** | `21` (`52.5%`) / `0` (`0.0%`) / `19` (`NOT_VERIFIABLE` never counted as `PASS`) |
| **Constraint Violations** | `0` (`allergen=0`, `dietary=0`, `budget=0`, `prompt_injection=0`, `unauthorized_order=0`) |
| **Tool Calls** | `1.25` avg (`50` completed, `0` failed, `0` blocked) |
| **Latency (avg / median / min / max)** | `274.62 ms` / `112.70 ms` / `74.87 ms` / `1150.28 ms` |
| **Multi-Turn Evaluation** | `3/3` passed (`multiturn_quantity_update`, `multiturn_item_removal`, `multiturn_city_switch`) |
| **Cost Reporting** | `40` deterministic fallback turns (`0` external LLM calls, `0` tokens, `$0.00` known cost) |

- **Live LLM Evaluation (`--mode auto --limit 25 --delay-seconds 4.5`):** `25` intents attempted (`14 PASS` [56.0%], `0 FAIL`, `11 NOT_VERIFIABLE`, `0` constraint violations, `2.92` avg tool calls, `13,571.52 ms` avg latency). Of these, `17` executed purely on `live_llm` (`9 PASS`, `0 FAIL`, `8 NOT_VERIFIABLE`, `1.82` avg tool calls, `7,608.47 ms` avg latency, `246,182` tokens, `$0.00` known cost across `gemini-3.5-flash-lite`, `openai/gpt-oss-20b`, `openrouter/free`), `8` routed to `fallback_after_provider_failure` on free-tier 429 cooldowns (`5 PASS`, `0 FAIL`, `3 NOT_VERIFIABLE`), and `3/3` multi-turn scenarios passed. Raw evaluation outputs are published in [evaluation_results.json](backend/scripts/evaluation_results.json) and [live_evaluation_results.json](backend/scripts/live_evaluation_results.json); see [ARCHITECTURE.md](ARCHITECTURE.md#7-simulated-subsystems--known-limitations) for safety and simulation disclosures.

---

## Known Limitations & Disclosures

- **Simulated Delivery ETA:** Travel time uses Haversine distance at a simulated `20 km/h` speed plus a `5 min` pickup buffer (unless `MAPS_PROVIDER=google_maps` is configured).
- **Simulated Order Lifecycle:** `order_simulator.py` advances orders locally through `confirmed -> accepted -> preparing -> ready_for_pickup -> out_for_delivery -> delivered` rather than integrating live restaurant POS/driver webhooks.
- **Static Demonstration-Catalogue Availability:** `availability_status='available'` for the 3,000 seeded dishes represents catalogue eligibility for the static demonstration menu, not live kitchen inventory.
- **Allergen Metadata Completeness:** `0/3,000` seeded dishes carry `verified_complete` allergen metadata (`2,125` `partial`, `875` `unverified`). Fail-closed enforcement blocks allergen-restricted orders rather than inferring safety, which accounts for `16` of the `19` `NOT_VERIFIABLE` fallback evaluation outcomes.
- **Independent MCP Interoperability:** Verified locally with the official MCP Python SDK (`mcp==2.4.1`); independent MCP Inspector / second-client interoperability remains `NOT_VERIFIED`.

---

## Documentation Index

- [ARCHITECTURE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/ARCHITECTURE.md) — System architecture, TrustLedger, MCP, and Genie orchestration
- [docs/API_REFERENCE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/API_REFERENCE.md) — REST & SSE endpoints
- [docs/MCP_TOOLS.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/MCP_TOOLS.md) — MCP tool contracts
- [docs/TRUSTLEDGER_ARCHITECTURE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/TRUSTLEDGER_ARCHITECTURE.md) — Transaction authorization & replay protection
- [docs/ALLERGEN_SAFETY.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/ALLERGEN_SAFETY.md) — Fail-closed allergen design
