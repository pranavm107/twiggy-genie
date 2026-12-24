# MCP Server Architecture

## Overview

Twiggy Genie exposes an official Model Context Protocol (MCP) server using the Python `mcp` SDK (`2.4.1`, `MCPServer`) over **Stateless Streamable HTTP** mounted at `/mcp` inside the existing FastAPI backend (`backend/app/main.py`).

## Design Principles

- **Zero Domain Duplication**: Every MCP tool delegates directly to the existing FastAPI domain services (`discovery_service`, `cart_service`, `transaction_authorization_service`, `order_lifecycle_service`) using short-lived `SessionLocal()` database sessions (`backend/app/mcp/context.py`).
- **Stateless HTTP (`stateless_http=True`, `json_response=True`)**: No in-memory MCP session state is required across commerce calls. Authentication and authorization are evaluated per request.
- **No Separate Schema**: MCP reuses the existing PostgreSQL tables (`users`, `carts`, `order_previews`, `transaction_authorizations`, `orders`, `order_lifecycle_events`, `notification_outbox`) via `twiggy_app`.
- **Lifespan Management**: FastAPI's `lifespan` manages `mcp_server.session_manager.run()`, ensuring clean startup and shutdown in Uvicorn/Docker.

## Tool-to-Service Mapping

| MCP Tool | Reused Backend Service Function(s) |
| --- | --- |
| `search_restaurants` | `discovery_service.discover_restaurants` / `discover_personalized_restaurants` |
| `get_menu` | `discovery_service.get_restaurant_menu` |
| `add_to_cart` | `cart_service.add_item_to_cart` |
| `view_cart` | `cart_service.get_active_cart` |
| `preview_order` | `cart_service.generate_order_preview` + `transaction_authorization_service.create_transaction_authorization` |
| `place_order` | `transaction_authorization_service.confirm_primary_authorization` / `confirm_secondary_authorization` (`_execute_order_atomically`) |
| `track_order` | `order_lifecycle_service.get_customer_order_detail` |
| `cancel_order` | `order_lifecycle_service.cancel_customer_order` |

## Runtime & Docker

- Local URL: `http://localhost:8000/mcp`
- Docker: Runs inside `twiggy-backend` (`docker compose up -d --build backend`) using `DATABASE_URL` (`twiggy_app`). `MIGRATION_DATABASE_URL` is never present in runtime containers.

