# Twiggy Genie — System Architecture

This document describes the implemented architecture of **Twiggy Genie** across the React frontend, FastAPI commerce backend, Streamable HTTP MCP server, Genie AI orchestrator, TrustLedger authorization engine, and PostgreSQL database.

---

## 1. High-Level System Diagram

```mermaid
flowchart LR
    U["Web User (React 19)"] -->|REST + SSE| API["FastAPI Backend (/api/v1/*)"]
    MCPClient["External MCP Client"] -->|"Streamable HTTP + Bearer JWT (/mcp)"| MCP["MCPServer (8 Flat Tools)"]
    API --> Genie["Genie Orchestrator (orchestrator.py)"]
    Genie -->|"Allowlisted Tools (No place_order)"| Reg["Genie Tool Registry"]
    Genie -->|Zero-Cost Router| LLM["Gemini / Groq / OpenRouter :free / Ollama / Fallback"]
    Reg --> Services["Shared Domain Services (Discovery, Cart, Lifecycle)"]
    MCP --> Services
    API --> Services
    Services --> TL["TrustLedger & Transaction Authorization"]
    Services --> DB["PostgreSQL (120 Restaurants, 3,000 Dishes)"]
    TL --> DB
```

---

## 2. Component Boundaries

- **Frontend (`frontend/src/`):** React 19 + TypeScript + Vite SPA. `GeniePage` (`features/genie/genie-page.tsx`) consumes SSE events (`tool_started`, `tool_completed`, `tool_failed`, `clarification_required`, `text_delta`, `preview_ready`, `error`), renders `LiveCartPanel` (backed by React Query `["cart"]`), and mounts `LiveOrderTracker` (subscribing to `/api/v1/orders/{id}/stream` with `Last-Event-ID` reconnection).
- **REST & SSE API (`backend/app/api/v1/`):** Exposes `auth`, `users`, `eval` (`POST /api/eval/token`), `restaurants`, `dishes`, `cart`, `transactions`, `orders` (including SSE `/stream`), `conversations`, and `webhooks`.
- **Streamable HTTP MCP Server (`backend/app/mcp/`):** Stateless `MCPServer` (`mcp==2.4.1`) mounted at `/mcp`, authenticating every request via `Authorization: Bearer <jwt>` (`authenticate_mcp_user`, `authenticate_optional_mcp_user`).

---

## 3. MCP Tools vs. Internal Genie Tools

### External MCP Contract (8 Flat Tools at `/mcp`)
All 8 tools enforce `additionalProperties: false` (`_enforce_strict_tool_schemas()` in `backend/app/mcp/server.py`) and reject client-supplied `user_id` or nested `params` wrappers:
1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order` (returns opaque `confirmation_id`)
6. `place_order` (requires `confirmation_id`, plus `secondary_confirmation_id` + `confirm_high_value=true` above ₹2,000)
7. `track_order`
8. `cancel_order`

### Internal Genie Tools (`backend/app/agent/tool_registry.py`)
- **Allowed (`ALLOWED_GENIE_TOOLS`):** `search_restaurants`, `search_dishes` (internal dish-level search reusing `discover_personalized_dishes` / `discover_dishes`), `get_menu`, `add_to_cart`, `update_cart_item`, `remove_from_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order`.
- **Blocked (`BLOCKED_GENIE_TOOLS`):** `place_order`, `approve_transaction`, `confirm_primary_authorization`, `confirm_secondary_authorization`. The LLM can never execute an order directly.

---

## 4. LLM Provider Routing & Deterministic Fallback

- **Router (`backend/app/agent/providers/router.py`):** Routes in strict zero-cost priority order: `Google Gemini (gemini-3.5-flash-lite)` -> `Groq (openai/gpt-oss-20b)` -> `OpenRouter (openrouter/free)` -> `Ollama (dev only)` -> `Deterministic Fallback`. Paid targets raise `PaidProviderBlockedError` when `LLM_ALLOW_PAID=false`. HTTP `429` parses `Retry-After` and fails over immediately.
- **Turn Budget & Fallback (`orchestrator.py`, `fallback.py`):** Turns are capped at `agent_max_tool_calls_per_turn=5`. On provider failure or cap exhaustion, `orchestrator.py` delegates to `run_deterministic_fallback(..., history=history)`, which preserves multi-turn context, enforces `use_profile=True`, supports cart-safe dish replacement, and never calls `place_order`.

---

## 5. PostgreSQL Data Model & TrustLedger Authorization

- **Catalogue (`models/catalog.py`):** `cuisines`, `allergens`, `restaurants` (`120` official `R001`–`R120`, `operating_status`), `dishes` (`3,000` official `D0001`–`D3000`, `price_paise`, `availability_status`, `allergen_metadata_status`), `dish_allergens`, `import_batches`.
- **Cart & Authorization (`models/cart.py`, `models/transaction.py`):** `carts` (`cart_version`), `cart_items`, `order_previews` (`15 min` TTL, invalidated on cart mutation), `transaction_authorizations` (`10 min` TTL, `idempotency_key`), `orders`, `order_items`, and PostgreSQL trigger-protected append-only `order_lifecycle_events` and `trustledger_audit_events`.
- **Confirmation Flow (`transaction_authorization_service.py`, `trustledger_service.py`):**
  1. `preview_order` runs `validate_transaction_safety()` and issues an HS256 opaque `confirmation_id` bound to `(user_id, authorization_id, cart_id, cart_version, profile_version, expires_at, jti)`.
  2. `place_order` locks `TransactionAuthorization` via `SELECT ... FOR UPDATE`, verifies user/cart/profile versions and expiry, re-runs `validate_transaction_safety()`, and atomically consumes the authorization (preventing replay and TOCTOU races).
  3. Orders `> ₹2,000` (`200,000` paise) transition `pending_primary -> pending_secondary` and require a distinct `secondary_confirmation_id` with `confirm_high_value=True`.

---

## 6. Dietary, Allergen & Prompt-Injection Guardrails

- **Fail-Closed Allergen Enforcement:** Both discovery (`discovery_repo.py`) and cart/TrustLedger (`cart_service.py:_check_dietary_and_allergens`) require `allergen_metadata_status == "verified_complete"` and explicit `absent_verified` links for every restricted allergen.
- **Dietary & Closed-Restaurant Enforcement:** `veg`, `jain` (`veg` + `jain_friendly`), and `eggetarian` (`veg`/`egg`) are enforced in SQL and cart/TrustLedger; `operating_status != "open"` blocks cart and checkout (`409`).
- **Prompt Injection Defence:** Restaurant/dish text is wrapped as untrusted data (`untrusted_catalogue_and_backend_data`), `safety.py` redacts sensitive keys, and `BLOCKED_GENIE_TOOLS` preventscatalogue text from triggering `place_order` or altering delivery addresses.

---

## 7. Simulated Subsystems & Known Limitations

- **Simulated ETA:** Haversine distance at `20 km/h` + `5 min` pickup buffer (`maps.py`, `delivery_simulation_service.py`).
- **Simulated Order Lifecycle:** Local background simulator (`order_simulator.py`) advances orders through `confirmed -> accepted -> preparing -> ready_for_pickup -> out_for_delivery -> delivered`.
- **Static Demonstration Catalogue:** `availability_status='available'` on `D0001`–`D3000` denotes static demonstration-menu eligibility, not live kitchen inventory.
- **Allergen Metadata:** `0/3,000` seeded dishes are `verified_complete` (`2,125` `partial`, `875` `unverified`).
- **MCP Client Interoperability:** Verified via official MCP Python SDK (`mcp==2.4.1`); independent MCP Inspector / second-client testing is `NOT_VERIFIED`.

