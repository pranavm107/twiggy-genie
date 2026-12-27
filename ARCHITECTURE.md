# Twiggy Genie — System Architecture

This document describes the implemented architecture of **Twiggy Genie** (commit `b20dd41`) across the React frontend, FastAPI commerce backend, Streamable HTTP MCP server, Genie AI orchestrator, TrustLedger authorization engine, and PostgreSQL database.

---

## 1. Architecture Overview

Twiggy Genie is structured as a **modular monolith** in FastAPI backed by PostgreSQL, paired with a React 19 + TypeScript SPA:
- **Web Interface (`frontend/src/`):** Auth/profile management, restaurant & dish discovery, cart & TrustLedger checkout, Genie streaming chat (`GeniePage` + `LiveCartPanel`), and live SSE order tracking (`LiveOrderTracker`).
- **REST & SSE Backend (`backend/app/api/v1/`):** Serves customer APIs, `/api/eval/token`, and SSE order/conversation streams.
- **MCP Server (`backend/app/mcp/`):** Stateless Streamable HTTP endpoint at `/mcp` exposing 8 flat-schema tools backed by the exact same domain services and TrustLedger engine.
- **Genie Agent (`backend/app/agent/`):** Zero-cost multi-provider LLM orchestrator (`Gemini -> Groq -> OpenRouter :free -> Ollama -> Deterministic Fallback`) with strict tool allowlisting (`BLOCKED_GENIE_TOOLS`) and deterministic backend `"yes"` confirmation.
- **TrustLedger (`backend/app/services/trustledger_service.py`, `transaction_authorization_service.py`):** Authoritative server-side safety, pricing, version/expiry-bound `confirmation_id` issuance, replay protection, and >₹2,000 secondary confirmation.

---

## 2. Architecture Diagram

```mermaid
flowchart LR
    U["User (Browser / React 19)"] -->|"REST + SSE"| API["FastAPI Backend (/api/v1/*)"]
    MCPClient["External MCP Client"] -->|"Streamable HTTP + Bearer JWT (/mcp)"| MCP["MCPServer (8 Flat Tools)"]
    API --> Auth["JWT Auth & Profile Isolation"]
    MCP --> Auth
    API --> Genie["Genie Orchestrator & Conversation Service"]
    Genie -->|"Allowlisted Tools (No place_order)"| Reg["Genie Tool Registry"]
    Genie -->|"Zero-Cost Router"| LLM["Gemini / Groq / OpenRouter :free / Ollama / Fallback"]
    Reg --> Domain["Discovery, Cart & Lifecycle Services"]
    MCP --> Domain
    API --> Domain
    Domain --> TL["TrustLedger & Transaction Authorization"]
    TL -->|"SELECT FOR UPDATE + Atomic Order"| DB["PostgreSQL (Neon / Local)"]
    Domain --> DB
    Sim["Order Simulator & SSE Stream"] --> DB
    Sim -->|"Order Lifecycle SSE"| U
```

---

## 3. Request and Order Execution Flow

1. **User submits a request:** Customer sends a natural-language request in `GeniePage` (`POST /api/v1/conversations/{id}/stream`).
2. **Genie interprets the request:** `orchestrator.py` injects the authoritative DB `UserProfile` (city, diet, Jain, allergens, budget) and historical preference memory (`preference_memory_service.py`).
3. **Relevant tools are selected:** The LLM selects from `ALLOWED_GENIE_TOOLS` (`search_dishes`, `search_restaurants`, `get_menu`, `add_to_cart`, `update_cart_item`, `remove_from_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order`). `place_order` is in `BLOCKED_GENIE_TOOLS`.
4. **Backend validates the request:** Discovery and cart services enforce open restaurant (`operating_status == "open"`), availability, diet/Jain rules, and fail-closed allergen verification (`allergen_metadata_status == "verified_complete"` + `absent_verified`).
5. **User reviews the order preview:** `preview_order` creates an `OrderPreview` (`15 min` TTL) and `TransactionAuthorization` (`10 min` TTL) and renders `OrderConfirmationCard` in the UI.
6. **Explicit user confirmation is obtained:** Either the customer clicks the UI confirmation button (`approve` -> `confirm`), OR sends an exact `"yes"`/`"confirm"` reply in chat (`_try_deterministic_chat_confirmation` in `conversation_service.py`), which resolves the `authorization_id` from the immediately preceding assistant `preview_data`.
7. **TrustLedger validates authorization:** `confirm_primary_authorization()` locks the authorization row (`SELECT ... FOR UPDATE`), verifies user ownership, expiry, `cart_version`, `profile_version`, and re-runs `validate_transaction_safety()`.
   - **High-Value Orders (> ₹2,000 / `200,000` paise):** `confirm_primary_authorization` transitions to `pending_secondary` without placing an order; the user must explicitly complete secondary confirmation (`confirm-secondary` in UI, or `secondary_confirmation_id` + `confirm_high_value=true` in MCP).
8. **Backend executes the order atomically:** `_execute_order_atomically()` creates `Order` + `OrderItem` snapshots, marks the authorization `consumed` (preventing replay), marks the cart `checked_out`, and writes immutable `trustledger_audit_events`.
9. **Order state is persisted:** Initial `order_lifecycle_events` row is appended and `notification_outbox` is enqueued.
10. **Tracking updates are delivered through SSE:** `order_simulator.py` advances simulated order states and `GET /api/v1/orders/{id}/stream` streams updates to `LiveOrderTracker`.

---

## 4. Data Model

```mermaid
erDiagram
    USERS ||--|| USER_PROFILES : has
    USERS ||--o{ CARTS : owns
    USERS ||--o{ TRANSACTION_AUTHORIZATIONS : owns
    USERS ||--o{ ORDERS : places
    CUISINES ||--o{ RESTAURANTS : categorizes
    RESTAURANTS ||--o{ DISHES : serves
    RESTAURANTS ||--o{ CARTS : scopes
    RESTAURANTS ||--o{ ORDERS : fulfills
    DISHES ||--o{ DISH_ALLERGENS : declares
    ALLERGENS ||--o{ DISH_ALLERGENS : referenced_by
    CARTS ||--o{ CART_ITEMS : contains
    DISHES ||--o{ CART_ITEMS : references
    CARTS ||--o{ ORDER_PREVIEWS : generates
    CARTS ||--o{ TRANSACTION_AUTHORIZATIONS : binds
    ORDER_PREVIEWS ||--o{ TRANSACTION_AUTHORIZATIONS : authorizes
    TRANSACTION_AUTHORIZATIONS ||--o| ORDERS : executes
    ORDERS ||--o{ ORDER_ITEMS : contains
    DISHES ||--o{ ORDER_ITEMS : snapshots
    ORDERS ||--o{ ORDER_LIFECYCLE_EVENTS : logs
```

- **Primary & Foreign Keys:** `users`, `carts`, `cart_items`, `order_previews`, `transaction_authorizations`, `orders`, `order_items`, `order_lifecycle_events` use `UUID` primary keys; `restaurants` (`R001`–`R120`), `dishes` (`D0001`–`D3000`), `cuisines`, and `allergens` preserve competition string IDs or integer lookups with explicit `ON DELETE CASCADE` / `RESTRICT` foreign keys.
- **Unique Constraints & Indexes:** Composite PK `(dish_id, allergen_id)` on `dish_allergens`; unique `email` on `users`; unique `idempotency_key` on `transaction_authorizations`; GIN `pg_trgm` and `tsvector` indexes on `restaurants` and `dishes`; composite indexes on `(city, cuisine_id, is_open)` and `(restaurant_id, veg_type, price_paise)`.
- **User Isolation:** Every cart, preview, authorization, conversation, and order query filters by `user_id == current_user.id`.
- **Monetary Storage:** All prices, subtotals, charges, budgets, and thresholds (`HIGH_VALUE_THRESHOLD_PAISE = 200_000`) are stored as integer **paise** (`100` paise = ₹1).
- **Timestamps & Immutability:** All timestamps are timezone-aware UTC (`DateTime(timezone=True)`). `trustledger_audit_events` and `order_lifecycle_events` are protected by PostgreSQL immutability triggers.
- **Allergen Verification Metadata:** `dishes.allergen_metadata_status` (`verified_complete`, `partial`, `unverified`), `allergen_verification_source`, `allergen_verified_at`, and `dish_allergens.status` (`present_declared`, `present_verified`, `absent_verified`, `unknown`).

---

## 5. AI and MCP Architecture

- **LLM Integration & Fallback (`backend/app/agent/`):** `ZeroCostRouter` tries `gemini-3.5-flash-lite`, `openai/gpt-oss-20b` (Groq), `openrouter/free`, and `Ollama` in order, failing over immediately on HTTP 429 or provider errors (`PaidProviderBlockedError` blocks paid providers when `LLM_ALLOW_PAID=false`). On exhaustion or exceeding `agent_max_tool_calls_per_turn=5`, `orchestrator.py` delegates to `run_deterministic_fallback(..., history=history)`.
- **Tool Registration & Validation:** `tool_registry.py` exposes `ALLOWED_GENIE_TOOLS` to the LLM and blocks `BLOCKED_GENIE_TOOLS` (`place_order`, `approve_transaction`, `confirm_primary_authorization`, `confirm_secondary_authorization`).
- **MCP Server (`backend/app/mcp/`):** Stateless Streamable HTTP (`mcp==2.4.1`) mounted at `/mcp` with Bearer JWT authentication (`authenticate_mcp_user`). Exposes exact 8 tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) with `_enforce_strict_tool_schemas()` (`additionalProperties: false`).

---

## 6. Security Architecture

- **JWT & Refresh Tokens:** Short-lived HS256 access tokens (`Authorization: Bearer`) paired with rotated HttpOnly refresh cookies (`refresh_tokens` table with `token_version` revocation).
- **User Isolation & Ownership:** All cart, order, conversation, and transaction endpoints verify `record.user_id == current_user.id`.
- **Fail-Closed Allergen & Dietary Guardrails:** `discovery_repo.py` and `cart_service.py` require `allergen_metadata_status == "verified_complete"` and `absent_verified` links for every normalized restricted allergen; `875` empty-array dishes remain `unverified`.
- **Cart Version, Expiry & Replay Protection:** `OrderPreview` (`15 min` TTL) and `TransactionAuthorization` (`10 min` TTL) bind to `(cart_version, profile_version)`. Cart/profile mutations revoke pending authorizations. `place_order` consumes authorizations atomically under `SELECT ... FOR UPDATE`.
- **High-Value Secondary Confirmation:** Orders > ₹2,000 require `pending_secondary` approval (`confirm-secondary` or `secondary_confirmation_id` + `confirm_high_value=true`).
- **Secret Management:** `safety.py` redacts token/secret keys from tool outputs and persisted messages; `.env.migrations` is isolated from runtime `.env`.

---

## 7. Architecture Trade-offs

| Decision | Alternative | Reason for current choice | Trade-off |
|---|---|---|---|
| **FastAPI** | Node.js backend | Strong Pydantic v2 validation, native Python MCP SDK (`mcp==2.4.1`), clean SQLAlchemy integration | Python GIL / worker sizing for CPU-heavy tasks |
| **PostgreSQL** | NoSQL database | ACID transactions (`SELECT FOR UPDATE`), relational integrity, `pg_trgm` + `tsvector` search | Requires Alembic schema migrations |
| **Modular monolith** | Microservices | Shared domain services across REST, MCP, and Genie with atomic DB transactions | Single deployment unit scaling boundary |
| **TrustLedger** | Direct LLM execution | Deterministic authorization, replay protection, and fail-closed safety | Extra preview/confirmation step in checkout |
| **SSE** | WebSockets | Lightweight unidirectional order-status and Genie token streaming with `Last-Event-ID` | One-way server-to-client updates (mutations use POST) |
| **Integer paise** | Floating-point prices | Exact arithmetic without IEEE-754 rounding errors | Requires `/ 100` formatting in UI |

---

## 8. Deployment Architecture

- **Production Components:**
  - **Frontend:** Vercel (`https://twiggy-genie-flame-tau.vercel.app/`), `frontend/vercel.json`.
  - **Backend & MCP:** Render (`https://twiggy-genie-api-va5h.onrender.com/`), `render.yaml`.
  - **Database:** Neon PostgreSQL (`pg_version: 18`), pooled runtime + unpooled migration endpoints.
- **Simulated Integrations:** Haversine delivery ETA (`MAPS_PROVIDER=simulated`) and background order lifecycle progression (`ORDER_SIMULATOR_ENABLED=true`).
- **Disabled Integrations:** `PAYMENT_PROVIDER=disabled`, `EMAIL_PROVIDER=disabled`, `WHATSAPP_PROVIDER=disabled`.
- **Local Development Services:** `docker-compose.yml` (`postgres` on port `5433`, `backend`, `worker`, `frontend`) and isolated `twiggy_genie_test` database for Pytest and `evaluate_intents.py`.

---

## 9. Scalability and Future Architecture (Planned)

- Redis-backed distributed rate limiting and multi-worker SSE pub/sub.
- Real restaurant POS webhooks, live courier GPS tracking, and Razorpay payment capture.
- Voice ordering, Hinglish/multilingual NLU, and shared group-order carts.
