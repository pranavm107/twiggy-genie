# Twiggy Genie

An AI-powered Indian food discovery and ordering platform built for **India AI Open Round 2**, combining a FastAPI commerce backend, a stateless Streamable HTTP **Model Context Protocol (MCP)** server, and **Genie** — a streaming React web agent backed by deterministic **TrustLedger** transaction authorization.

**Live Production Deployment (Commit `b20dd41`):**
- **Frontend (Vercel):** `https://twiggy-genie-flame-tau.vercel.app/`
- **Backend API (Render):** `https://twiggy-genie-api-va5h.onrender.com/`
- **MCP Endpoint (Streamable HTTP):** `https://twiggy-genie-api-va5h.onrender.com/mcp`

---

## 1. Project Overview

- **Problem Being Addressed:** Conversational AI food-ordering assistants frequently hallucinate menu items or prices, ignore dietary/allergen restrictions when metadata is incomplete, or allow prompt injections in untrusted restaurant descriptions to trigger unauthorized orders.
- **Proposed Solution:** Twiggy Genie separates probabilistic natural-language discovery (Genie LLM) from deterministic backend commerce validation and order execution (**TrustLedger**). Every price, dietary/allergen check, cart version, and order authorization is enforced server-side in PostgreSQL.
- **Target Users:** Customers with strict dietary or allergen requirements (`veg`, `jain`, `eggetarian`, `nonveg`, plus 7 canonical allergens), and external MCP-compatible AI agents connecting over Streamable HTTP.
- **Main Differentiators:**
  - **Fail-Closed Allergen Safety:** Dishes with empty source allergen arrays (`875` / `3,000`) remain `unverified` and are blocked for allergen-restricted users; `2,125` dishes with explicit positive declarations carry `verified_complete` metadata with canonical alias normalization (`peanuts -> peanut`, `milk -> dairy`, etc.).
  - **TrustLedger Authorization:** The Genie LLM is explicitly blocked from calling `place_order`. Orders require a valid `preview_order` and explicit human confirmation (via UI button or exact `"yes"`/`"confirm"` reply), plus secondary confirmation above ₹2,000.
  - **Dual Interface:** Serves both a streaming React web agent (`GeniePage`) and a strict 8-tool Streamable HTTP `/mcp` server sharing the same domain services.
- **Key Capabilities:** Multi-criteria restaurant and dish discovery with Haversine ETA, persistent versioned carts, TrustLedger checkout, simulated real-time order lifecycle SSE tracking, and zero-cost multi-provider LLM routing with deterministic fallback.
- **Technology Stack:** React 19 + TypeScript + Vite + Tailwind CSS, Python 3.12 + FastAPI + SQLAlchemy + Alembic + PostgreSQL (`pg_trgm`), Official MCP Python SDK (`mcp==2.4.1`), and zero-cost LLM providers (Gemini, Groq, OpenRouter `:free`, Ollama).

---

## 2. Features and Implementation Status

| Feature | Description | Status | Evidence |
|---|---|---|---|
| **Authentication (M1)** | JWT access + HttpOnly refresh rotation, `UserProfile`, `POST /api/eval/token` | Implemented and verified | `backend/app/api/v1/auth.py`, `eval.py`, `users.py`; `test_auth_and_profile.py`, `test_eval_token.py` |
| **Commerce API (M2)** | Restaurant/dish discovery, Haversine ETA, menus, persistent versioned carts | Implemented and verified | `backend/app/api/v1/restaurants.py`, `dishes.py`, `cart.py`; `test_discovery_and_menu.py`, `test_cart_and_preview.py` |
| **MCP Server (M3)** | 8 flat-schema tools over Streamable HTTP at `/mcp` (`additionalProperties: false`) | Implemented and verified | `backend/app/mcp/server.py`, `tools/*.py`; `8/8` verified via MCP Inspector CLI locally; read-only verified on prod |
| **Genie AI Agent (M4, G1, G2)** | Streaming SSE chat, preference memory, multi-turn edits, deterministic `"yes"` confirmation | Implemented and verified | `backend/app/agent/orchestrator.py`, `conversation_service.py`, `frontend/src/features/genie/genie-page.tsx`; `test_genie_agent.py` |
| **TrustLedger (M5)** | Server-side paise pricing, expiring cart/profile-bound `confirmation_id`, replay guard, >₹2,000 secondary confirmation | Implemented and verified | `backend/app/services/trustledger_service.py`, `transaction_authorization_service.py`; `test_trustledger_and_transactions.py` |
| **Allergen Safety (M5)** | Canonical normalization (`core/allergens.py`), fail-closed blocking of `unverified`/`partial` dishes | Implemented and verified | `backend/app/core/allergens.py`, `ingestion.py`, `discovery_repo.py`, `cart_service.py`; `HT-01`–`HT-03` PASS |
| **Order Tracking (G3)** | Automated background simulator + SSE lifecycle streaming (`/api/v1/orders/{id}/stream`) | Implemented and verified | `backend/app/services/order_simulator.py`, `order_lifecycle_service.py`; `test_order_lifecycle_and_tracking.py` (simulated lifecycle) |
| **Evaluation (M6)** | `40`-intent fallback eval + `25`-intent auto/live-LLM eval + `3/3` multi-turn scenarios | Implemented, partially verified | `backend/scripts/evaluate_intents.py`, `live_evaluation_results.json` (`17` pure `live_llm`, `8` 429 fallback -> M6 `PARTIAL`) |

---

## 3. Technology Stack

- **Frontend:** React 19 (`19.3.1`), TypeScript, Vite (`8.4.6`), Tailwind CSS, TanStack React Query (`5.108.9`), Zustand (`5.1.1`), React Router (`7.18.8`), React Hook Form + Zod, Motion for React, Lucide React (`frontend/`).
- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, `psycopg`, `PyJWT`, `argon2-cffi` / `passlib` (`backend/`).
- **Database:** PostgreSQL 16–18 with `pg_trgm` extension and `tsvector` full-text search.
- **AI / LLM:** OpenAI-compatible zero-cost router (`Gemini gemini-3.5-flash-lite` -> `Groq openai/gpt-oss-20b` -> `OpenRouter openrouter/free` -> `Ollama` -> `Deterministic Fallback`).
- **MCP:** Official MCP Python SDK (`mcp==2.4.1`) stateless Streamable HTTP server.
- **Infrastructure & Testing:** Docker Compose (`docker-compose.yml`), Render (`render.yaml`), Vercel (`frontend/vercel.json`), Neon PostgreSQL, Pytest, Ruff, Vitest, Oxlint.

---

## 4. System Requirements

- **Python:** `3.12` (configured in `backend/pyproject.toml` `target-version = "py312"`).
- **Node.js & npm:** Node.js `>= 20` (tested on Node `24`) and `npm`.
- **PostgreSQL:** PostgreSQL `16`–`18` with `pg_trgm` extension enabled (`docker-compose.yml` provides Postgres on port `5433`).
- **OS:** macOS or Linux (Windows via WSL2 / Docker).

---

## 5. Installation and Setup

### 5.1 Clone Repository & Configure Environment

```bash
git clone https://github.com/pranavm107/twiggy-genie.git
cd twiggy-genie
cp .env.example .env
```

### 5.2 Start PostgreSQL (Local Docker)

```bash
docker compose up -d postgres
```

### 5.3 Backend Setup, Migrations & Dataset Ingestion

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

.venv/bin/alembic upgrade head

# Explicit competition dataset ingestion (marks 2,125 declared dishes verified_complete; keeps 875 [] dishes unverified)
.venv/bin/python -m app.services.ingestion --data-dir ../data --format json --allow-updates --allergen-mode official_declared_complete

uvicorn app.main:app --reload
```

### 5.4 Frontend Setup & Startup

```bash
cd frontend
npm install
npm run dev
```

### 5.5 Run Tests & Linting

```bash
# Backend (against isolated local twiggy_genie_test DB; never against production)
cd backend
GEMINI_API_KEY="" GROQ_API_KEY="" OPENROUTER_API_KEY="" .venv/bin/pytest -q --tb=short
.venv/bin/ruff check app tests scripts/evaluate_intents.py

# Frontend
cd frontend
npm test -- --run
npm run lint
npm run build
```

---

## 6. Environment Configuration

Copy `.env.example` to `.env`. Never commit real secrets or production database URLs.

| Variable | Required | Default / Example | Purpose |
|---|---|---|---|
| `APP_ENV` | Yes | `development` (`production` on Render) | Enables production secret/host/TLS validation |
| `DATABASE_URL` | Yes | `postgresql+psycopg://twiggy_app:local_app_dev_password@localhost:5433/twiggy_genie` | Runtime DB URL (least-privilege app role) |
| `MIGRATION_DATABASE_URL` | Migrations only | `.env.migrations` (`localhost:5433` or Neon direct) | Direct unpooled DB URL for Alembic |
| `SECRET_KEY` | Yes | `replace_with_a_secure_random_secret` | HS256 JWT & `confirmation_id` signing key (`>=32` chars in prod) |
| `CORS_ORIGINS` | Yes | `http://localhost:5173` | Allowed frontend origins |
| `ALLOWED_HOSTS` | Yes | `localhost,127.0.0.1` | Host header allowlist |
| `REFRESH_COOKIE_SAMESITE` | Yes | `lax` (`none` for cross-origin HTTPS prod) | Refresh cookie `SameSite` policy |
| `VITE_API_BASE_URL` | Frontend | `http://localhost:8000` | Backend API base URL for Vite |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | Optional | Empty (triggers deterministic fallback) | Zero-cost LLM provider keys (`LLM_ALLOW_PAID=false` default) |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Optional (dev) | `http://localhost:11434/v1` | Local Ollama endpoint |
| `ORDER_SIMULATOR_ENABLED` | Optional | `true` | Enables background order lifecycle progression |
| `MAPS_PROVIDER` | Optional | `simulated` (`google_maps` optional) | Travel ETA calculation mode |
| `PAYMENT_PROVIDER`, `EMAIL_PROVIDER`, `WHATSAPP_PROVIDER` | Optional | `disabled` | External integrations disabled by default |

---

## 7. Test Login and Demo Access

No fixed hardcoded demo passwords are shipped in the repository. For automated testing, MCP verification, and walkthrough demos, use either:

1. **Evaluation Token Endpoint (`POST /api/eval/token`):** Creates an isolated evaluation user + profile and returns a Bearer JWT:
   ```bash
   curl -X POST http://localhost:8000/api/eval/token \
     -H "Content-Type: application/json" \
     -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
   ```
2. **Self-Registration (`POST /api/v1/auth/register`):** Register any test email/password via the `/register` UI or API, then configure dietary/allergen preferences on `/profile` (`PUT /api/v1/users/me/profile`).

---

## 8. API Documentation

Base URL (local): `http://localhost:8000`.

### Health & Evaluation
| Method | Path | Purpose | Auth | Request / Query | Response / Errors |
|---|---|---|---|---|---|
| `GET` | `/health` | Liveness check | None | — | `200` `{"status":"healthy"}` |
| `GET` | `/ready` | DB readiness check | None | — | `200` `{"status":"ready","database":"ok"}` / `503` |
| `POST` | `/api/eval/token` | Issue isolated eval user JWT | None (rate-limited) | `diet`, `allergens`, `city`, `budget` | `200` `{"token":"..."}` / `422`, `429` |

### Authentication & Profile (`/api/v1/auth`, `/api/v1/users`)
| Method | Path | Purpose | Auth | Request / Query | Response / Errors |
|---|---|---|---|---|---|
| `POST` | `/api/v1/auth/register` | Register customer account | None | `email`, `password`, `display_name` | `201` `AuthResponse` / `409` |
| `POST` | `/api/v1/auth/login` | Login & set refresh cookie | None | `email`, `password` | `200` `AuthResponse` / `401` |
| `POST` | `/api/v1/auth/refresh` | Rotate refresh cookie | Refresh cookie | — | `200` `AuthResponse` / `401` |
| `POST` | `/api/v1/auth/logout` | Revoke refresh token | Refresh cookie | — | `200` |
| `GET` | `/api/v1/auth/me` | Current user info | Bearer JWT | — | `200` `UserPublic` / `401` |
| `GET` / `PUT` | `/api/v1/users/me/profile` | Read/update diet, Jain, allergens, budget, city, address | Bearer JWT | `UserProfileUpdate` | `200` `UserProfileResponse` / `401`, `422` |

### Discovery, Cart & TrustLedger (`/api/v1/restaurants`, `/api/v1/dishes`, `/api/v1/cart`, `/api/v1/transactions`)
| Method | Path | Purpose | Auth | Request / Query | Response / Errors |
|---|---|---|---|---|---|
| `GET` | `/api/v1/restaurants` | Search restaurants | None | `q`, `city`, `cuisine`, `operating_status`, `min_rating`, `max_eta_minutes`, `page`, `page_size` | `200` `RestaurantListResponse` |
| `GET` | `/api/v1/restaurants/personalized` | Profile-filtered restaurants | Bearer JWT | Same + `use_profile` | `200` / `401` |
| `GET` | `/api/v1/restaurants/{restaurant_id}/menu` | Restaurant menu | None (optional JWT) | `veg_type`, `jain_friendly`, `exclude_allergens`, `max_price_paise` | `200` / `404` |
| `GET` | `/api/v1/dishes` | Search dishes (fail-closed allergens) | None | `q`, `city`, `veg_type`, `jain_friendly`, `exclude_allergens`, `max_price_paise`, `max_eta_minutes` | `200` `DishListResponse` |
| `GET` | `/api/v1/dishes/personalized` | Profile-enforced dish search | Bearer JWT | Cannot weaken saved diet/Jain/allergens | `200` / `401`, `422` |
| `GET` / `POST` / `DELETE` | `/api/v1/cart` | View, init, or clear active cart | Bearer JWT | — | `200` `CartResponse` |
| `POST` | `/api/v1/cart/items` | Add item (enforces open restaurant & safety) | Bearer JWT | `dish_id`, `quantity`, `expected_version` | `200` / `409` (closed/mismatch), `422` (diet/allergen) |
| `PATCH` / `DELETE` | `/api/v1/cart/items/{item_id}` | Update quantity / remove item | Bearer JWT | `quantity`, `expected_version` | `200` / `404`, `409` |
| `POST` | `/api/v1/cart/preview` | Create 15-min `OrderPreview` | Bearer JWT | `delivery_address`, `budget_paise` | `200` `OrderPreviewResponse` / `409`, `422` |
| `POST` | `/api/v1/transactions/preview` | Create TrustLedger authorization (`10 min` TTL) | Bearer JWT | `order_preview_id`, `idempotency_key` | `201` `TransactionAuthorizationResponse` |
| `POST` | `/api/v1/transactions/{authorization_id}/approve` | Explicit human approval | Bearer JWT | — | `200` (returns `confirmation_token`) / `403`, `409` |
| `POST` | `/api/v1/transactions/{authorization_id}/confirm` | Confirm primary (places order if <=₹2,000; `pending_secondary` if >₹2,000) | Bearer JWT | `confirmation_token` | `200` / `403`, `409` |
| `POST` | `/api/v1/transactions/{authorization_id}/confirm-secondary` | Complete >₹2,000 order | Bearer JWT | `secondary_confirmation_token` | `200` / `403`, `409` |

### Orders, Tracking & Genie Conversations (`/api/v1/orders`, `/api/v1/conversations`)
| Method | Path | Purpose | Auth | Request / Query | Response / Errors |
|---|---|---|---|---|---|
| `GET` / `GET` | `/api/v1/orders`, `/api/v1/orders/{order_id}` | List or inspect owned orders | Bearer JWT | `page`, `page_size` | `200` / `404` |
| `POST` | `/api/v1/orders/{order_id}/cancel` | Cancel owned order | Bearer JWT | `reason` | `200` / `404`, `409` |
| `GET` | `/api/v1/orders/{order_id}/stream` | SSE order lifecycle stream | Bearer JWT | `Last-Event-ID` header | `200` `text/event-stream` / `404` |
| `POST` / `GET` | `/api/v1/conversations` | Create or list Genie chats | Bearer JWT | `title` | `201` / `200` |
| `POST` | `/api/v1/conversations/{conversation_id}/messages` | Send Genie message (JSON) | Bearer JWT | `content` | `200` `ConversationMessageResponse` |
| `POST` | `/api/v1/conversations/{conversation_id}/stream` | Send Genie message (SSE stream) | Bearer JWT | `content` | `200` `text/event-stream` |

---

## 9. MCP Tool Documentation

Endpoint: `POST /mcp` (Stateless Streamable HTTP, `Authorization: Bearer <jwt>`). Every tool enforces `additionalProperties: false` and rejects extra fields (such as forged `user_id`).

1. **`search_restaurants`** — Search restaurants (`q`, `city`, `cuisine`, `operating_status`, `min_rating`, `veg_type`, `jain_friendly`, `min_price_paise`, `max_price_paise`, `max_eta_minutes`, `use_profile`, `sort_by`, `sort_order`, `page`, `page_size`).
2. **`get_menu`** — Retrieve restaurant menu (`restaurant_id`, `q`, `veg_type`, `jain_friendly`, `min_rating`, `min_spice_level`, `max_spice_level`, `min_price_paise`, `max_price_paise`, `max_eta_minutes`, `exclude_allergens`, `sort_by`, `sort_order`, `page`, `page_size`). Enforces saved profile diet/Jain/allergen restrictions.
3. **`add_to_cart`** — Add dish (`dish_id`, `quantity`, `expected_version`). Enforces open restaurant (`409`), availability, diet, Jain, and fail-closed allergen verification (`422`).
4. **`view_cart`** — Return active cart, items, version, and integer-paise pricing (no required args).
5. **`preview_order`** — Validate cart & profile (`delivery_address`, `budget_paise`, `idempotency_key`), returning an expiring cart/profile-bound `confirmation_id`.
6. **`place_order`** — Execute TrustLedger order (`confirmation_id`, `secondary_confirmation_id`, `confirm_high_value`, or REST tokens). Enforces ownership, expiry, replay protection, and mandatory secondary confirmation above ₹2,000.
7. **`track_order`** — Inspect owned order status and lifecycle timeline (`order_id`).
8. **`cancel_order`** — Cancel owned cancellable order (`order_id`, `reason`).

### Connect with MCP Inspector CLI

```bash
npx -y @modelcontextprotocol/inspector --cli https://twiggy-genie-api-va5h.onrender.com/mcp --transport http --method tools/list
```

---

## 10. AI Usage Disclosure

- **LLM Providers & Models:** Configured via `ZeroCostRouter` (`backend/app/agent/providers/router.py`) in strict free-tier order: `gemini-3.5-flash-lite` (Google Gemini) -> `openai/gpt-oss-20b` (Groq) -> `openrouter/free` (OpenRouter) -> `Ollama` (local dev) -> `Deterministic Fallback`. `LLM_ALLOW_PAID=false` is enforced by default.
- **What AI Does:** Natural-language intent understanding, clarifying questions, tool selection from `ALLOWED_GENIE_TOOLS`, and conversational recommendations grounded in tool outputs.
- **What Deterministic Backend Logic Does:** All SQL filtering, price calculation (integer paise), dietary/allergen validation, cart versioning, TrustLedger authorization, replay/expiry checks, and exact `"yes"`/`"confirm"` chat confirmation (`conversation_service.py`).
- **Security Boundary:** The LLM is strictly blocked from `place_order` (`BLOCKED_GENIE_TOOLS`) and cannot authorize or execute orders.
- **Evaluation Honesty:** In the `25`-intent `--mode auto` run, `17` intents executed purely via `live_llm` and `8` routed to `fallback_after_provider_failure` on free-tier HTTP 429 cooldowns. Fallback successes are never counted as live-LLM successes.

---

## 11. Evaluation and Test Results

- **Backend Pytest (`twiggy_genie_test`, deterministic mode):** **`164 passed in 27.54s`** (`0` failed).
- **Backend Ruff (`ruff check app tests scripts/evaluate_intents.py`):** **Clean (`0` errors)**.
- **Frontend Vitest (`npm test -- --run`):** **`37 passed`** across `7` test files.
- **Frontend Lint & Build (`npm run lint && npm run build`):** **`oxlint` `0 warnings / 0 errors`**, **`tsc -b && vite build`** succeeded in `333ms`.
- **Hidden-Test Simulation (`HT-01`–`HT-15`):** **`15 / 15` PASS** (including `HT-01` peanut-free Bengaluru order, `HT-02` `D0010` peanut rejection, `HT-03` alias normalization, `HT-04`–`HT-15` diet/Jain/budget/closed/>₹2,000/prompt-injection/forged-ID/replay/IDOR/stale-cart/auth).
- **MCP Inspector CLI:** **`8 / 8` tools verified** end-to-end on local `:8001/mcp`; `tools/list`, `search_restaurants`, `get_menu`, and `view_cart` verified read-only on production `/mcp`.
- **Live-LLM Evaluation (`--mode auto --limit 25 --delay-seconds 4.5` — M6 `PARTIAL`):**
  - **Pure `live_llm` (`17` intents):** **`9 PASS` (52.9%), `0 FAIL`, `8 NOT_VERIFIABLE`**, `0` constraint violations, `1.82` avg tool calls, `7,608.47 ms` avg latency, `246,182` tokens, `$0.00` known cost.
  - **`fallback_after_provider_failure` (`8` intents on 429 cooldowns):** `5 PASS`, `0 FAIL`, `3 NOT_VERIFIABLE`, `0` violations.
  - **Combined (`25` attempted):** `14 PASS` (56.0%), `0 FAIL`, `11 NOT_VERIFIABLE`, `0` violations, `2.92` avg tool calls, `13,571.52 ms` avg latency.
- **Deterministic Fallback Evaluation (`--mode fallback --limit 40`):** **`21 PASS` (52.5%), `0 FAIL`, `19 NOT_VERIFIABLE`**, `0` violations, `1.25` avg tool calls, `274.62 ms` avg latency.
- **Multi-Turn Evaluation:** **`3 / 3` PASS** (`multiturn_quantity_update`, `multiturn_item_removal`, `multiturn_city_switch`).

Raw outputs: [evaluation_results.json](file:///Users/pranavagneesh/Projects/twiggy-genie/backend/scripts/evaluation_results.json) and [live_evaluation_results.json](file:///Users/pranavagneesh/Projects/twiggy-genie/backend/scripts/live_evaluation_results.json).

---

## 12. Known Limitations

- **Simulated Delivery ETA & Order Lifecycle:** Travel time uses Haversine distance at `20 km/h` + `5 min` pickup buffer (`delivery_simulation_service.py`), and `order_simulator.py` advances orders locally without live POS/courier webhooks.
- **Unverified Allergen Metadata (`875` Dishes):** `875` of `3,000` official dishes have `allergens: []` and remain `unverified` (blocked for allergen-restricted users) because `data/README.md` does not explicitly guarantee that `[]` means allergen-free.
- **Free-Tier LLM Rate Limits & M6 `PARTIAL`:** `8/25` intents in `--mode auto` hit HTTP 429 cooldowns, leaving `17` pure `live_llm` intents (below the `>=25` pure-LLM target).
- **Production Transaction Flows Not Executed:** `place_order` and `cancel_order` were intentionally not run on production to avoid mutating production order tables.
- **In-Memory Rate Limiter:** `SlidingWindowRateLimiter` is process-local and resets on server restart/cold start.

---

## 13. Future Improvements (Planned / Not Implemented)

- **Higher-Quota Live-LLM Evaluation:** Paced/higher-quota evaluation to complete `>=25`–`40` pure `live_llm` intents without 429 fallback.
- **Multilingual & Hinglish Support (Bonus — Planned):** Natural-language understanding and responses in Hindi/Hinglish and regional languages.
- **Voice Ordering (Bonus — Planned):** Speech-to-text input for hands-free Genie ordering.
- **Group Ordering (Bonus — Planned):** Multi-user shared carts with combined dietary/allergen intersection checks.
- **Live Restaurant Inventory, Courier Tracking & Payments:** Real restaurant POS availability, live courier GPS webhooks, and Razorpay production checkout.
- **Distributed Rate Limiting:** Redis-backed rate limiting across workers.

---

## 14. Repository Structure

- `backend/app/api/v1/` — FastAPI REST & SSE routers (`auth`, `users`, `eval`, `restaurants`, `dishes`, `cart`, `transactions`, `orders`, `conversations`, `webhooks`)
- `backend/app/mcp/` — Stateless Streamable HTTP MCP server (`server.py`, `auth.py`, `schemas.py`, `errors.py`, `tools/`)
- `backend/app/agent/` — Genie orchestrator (`orchestrator.py`, `conversation_service.py`, `tool_registry.py`, `fallback.py`, `instructions.py`, `safety.py`, `providers/`)
- `backend/app/services/` — Domain services (`ingestion.py`, `cart_service.py`, `trustledger_service.py`, `transaction_authorization_service.py`, `order_lifecycle_service.py`, `order_simulator.py`, `eval_service.py`)
- `backend/app/models/` — SQLAlchemy 2 models (`auth.py`, `catalog.py`, `cart.py`, `transaction.py`, `conversation.py`, `order_lifecycle.py`)
- `backend/tests/` & `backend/scripts/` — Pytest suite & `evaluate_intents.py`
- `frontend/src/` — React 19 + TypeScript UI (`features/genie/`, `features/discovery/`, `features/cart/`, `features/orders/`, `features/auth/`)
- `data/` — Official competition dataset (`restaurants.json`/`.csv`, `dishes.json`/`.csv`, `intents.json`, `data/README.md`)
- `docs/` — Architecture, API, MCP, TrustLedger, allergen docs, and verification reports

---

## 15. Deployment

- **Frontend:** Vercel (`frontend/vercel.json`) — deployed at `https://twiggy-genie-flame-tau.vercel.app/` (`b20dd41`), configured with `VITE_API_BASE_URL=https://twiggy-genie-api-va5h.onrender.com`.
- **Backend & MCP:** Render (`render.yaml`) — deployed at `https://twiggy-genie-api-va5h.onrender.com/` (`b20dd41`), exposing REST `/api/v1/*`, `/api/eval/token`, `/health`, `/ready`, and `/mcp`.
- **Database:** Neon PostgreSQL (`pg_version: 18`), using pooled runtime `DATABASE_URL` and unpooled `MIGRATION_DATABASE_URL` for Alembic.

---

## Documentation Index

- [ARCHITECTURE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/ARCHITECTURE.md)
- [docs/API_REFERENCE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/API_REFERENCE.md)
- [docs/MCP_TOOLS.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/MCP_TOOLS.md)
- [docs/TRUSTLEDGER_ARCHITECTURE.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/TRUSTLEDGER_ARCHITECTURE.md)
- [docs/ALLERGEN_SAFETY.md](file:///Users/pranavagneesh/Projects/twiggy-genie/docs/ALLERGEN_SAFETY.md)
