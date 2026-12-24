# MCP Testing & Client Compatibility

## Connecting with the Official Python MCP SDK

```python
import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as hc:
    async with streamable_http_client("http://localhost:8000/mcp", http_client=hc) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            tools = await session.list_tools()
```

## Automated Test Suites

- `backend/tests/test_mcp_discovery.py`: Protocol negotiation (`2025-11-25`), 8-tool discovery, stateless catalog queries, personalized search auth.
- `backend/tests/test_mcp_auth.py`: Missing, malformed, invalid, expired, revoked tokens, and spoofed `user_id` rejection.
- `backend/tests/test_mcp_cart_and_checkout.py`: Client price rejection, restaurant/dish availability, dietary & fail-closed allergen enforcement, cross-user cart isolation, high-value secondary confirmation (> ₹2,000), replay protection, price change, and expiry.
- `backend/tests/test_mcp_orders_and_concurrency.py`: `track_order`, `cancel_order`, cross-user isolation, invalid state transitions, concurrent `add_to_cart` optimistic locking, and concurrent `place_order` single-execution guarantee.

## Known Limitations

- External MCP clients must relay the explicit `confirmation_token` / `secondary_confirmation_token` returned by TrustLedger; no out-of-band OAuth device-approval UI is implemented in Phase 08.
- No external payment gateway or notification provider is configured.

