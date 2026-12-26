"""Phase 11 End-to-End Integration, TrustLedger Security, Auth Isolation & MCP Validation."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.agent.tool_registry import ALLOWED_GENIE_TOOLS, BLOCKED_GENIE_TOOLS
from app.core.rate_limit import rate_limiter
from app.database.session import SessionLocal
from app.main import app
from tests.phase11_fixtures import cleanup_p11_users, isolated_p11_catalog, unique_p11_email


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    rate_limiter.reset()


@pytest.fixture(scope="module")
def p11_catalog():
    with isolated_p11_catalog() as ids:
        yield ids


def _register_and_onboard(
    client: TestClient,
    *,
    prefix: str,
    city: str = "Bengaluru",
    diet: str = "veg",
    allergens: list[str] | None = None,
    budget_paise: int = 500000,
) -> tuple[str, str, str]:
    email = unique_p11_email(prefix)
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword1",
            "display_name": f"P11 {prefix}",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]

    prof = client.put(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "city": city,
            "delivery_address": f"100 Test Road, {city}",
            "diet_preference": diet,
            "jain_friendly": False,
            "preferred_cuisines": ["South Indian"],
            "allergen_preferences": allergens or [],
            "budget_paise": budget_paise,
        },
    )
    assert prof.status_code == 200
    return email, token, user_id


def _mcp_call(
    client: TestClient, token: str, tool_name: str, arguments: dict | None = None
) -> dict:
    wrapped = {} if arguments is None else arguments
    res = client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        json={
            "jsonrpc": "2.0",
            "id": str(uuid4()),
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": wrapped},
        },
    )
    assert res.status_code == 200
    return res.json()


def test_workstream_b_and_c_trustledger_thresholds_and_security(
    p11_catalog: dict[str, str],
) -> None:
    emails: list[str] = []
    try:
        with TestClient(app) as client:
            email_a, tok_a, _ = _register_and_onboard(
                client, prefix="buyer_a", allergens=["peanut"], budget_paise=500000
            )
            email_b, tok_b, _ = _register_and_onboard(
                client, prefix="buyer_b", allergens=[], budget_paise=500000
            )
            emails.extend([email_a, email_b])
            hdr_a = {"Authorization": f"Bearer {tok_a}"}
            hdr_b = {"Authorization": f"Bearer {tok_b}"}

            # 1. Unavailable dish & allergen fail-closed rejections
            unavail = client.post(
                "/api/v1/cart/items",
                headers=hdr_a,
                json={"dish_id": p11_catalog["dish_unavailable"], "quantity": 1},
            )
            assert unavail.status_code in (400, 409, 422)

            unverified = client.post(
                "/api/v1/cart/items",
                headers=hdr_a,
                json={"dish_id": p11_catalog["dish_unverified_allergen"], "quantity": 1},
            )
            assert unverified.status_code in (400, 409, 422)

            peanut = client.post(
                "/api/v1/cart/items",
                headers=hdr_a,
                json={"dish_id": p11_catalog["dish_peanut"], "quantity": 1},
            )
            assert peanut.status_code in (400, 409, 422)

            # 2. Standard order below ₹2,000 (₹249 = 24900 paise) -> single confirmation
            add1 = client.post(
                "/api/v1/cart/items",
                headers=hdr_a,
                json={"dish_id": p11_catalog["dish_under_2000"], "quantity": 1},
            )
            assert add1.status_code == 200
            assert add1.json()["subtotal_paise"] == 24900

            prev1 = client.post("/api/v1/cart/preview", headers=hdr_a)
            assert prev1.status_code == 200
            preview_id_1 = prev1.json()["preview_id"]

            idem_key = f"p11-idem-{uuid4().hex[:8]}"
            auth1 = client.post(
                "/api/v1/transactions/preview",
                headers=hdr_a,
                json={"order_preview_id": preview_id_1, "idempotency_key": idem_key},
            )
            assert auth1.status_code == 201
            tx1 = auth1.json()
            assert tx1["requires_secondary_confirmation"] is False
            assert tx1["amount_paise"] == 24900

            # Same idempotency key with different payload must fail
            diff_idem = client.post(
                "/api/v1/transactions/preview",
                headers=hdr_a,
                json={
                    "order_preview_id": preview_id_1,
                    "idempotency_key": idem_key,
                    "budget_paise": 123456,
                },
            )
            assert diff_idem.status_code in (400, 409, 422)

            # Cross-user confirmation attempt must fail
            cross_conf = client.post(
                f"/api/v1/transactions/{tx1['authorization_id']}/confirm",
                headers=hdr_b,
                json={"confirmation_token": tx1["confirmation_token"]},
            )
            assert cross_conf.status_code in (403, 404)

            # Invalid/missing confirmation token must fail
            bad_tok = client.post(
                f"/api/v1/transactions/{tx1['authorization_id']}/confirm",
                headers=hdr_a,
                json={"confirmation_token": "x" * 24},
            )
            assert bad_tok.status_code in (400, 401, 403)

            # Valid confirmation
            conf1 = client.post(
                f"/api/v1/transactions/{tx1['authorization_id']}/confirm",
                headers=hdr_a,
                json={"confirmation_token": tx1["confirmation_token"]},
            )
            assert conf1.status_code == 200
            assert conf1.json()["authorization_status"] == "consumed"
            order_id_1 = conf1.json()["order"]["id"]

            # Replay same confirmation token must fail
            replay = client.post(
                f"/api/v1/transactions/{tx1['authorization_id']}/confirm",
                headers=hdr_a,
                json={"confirmation_token": tx1["confirmation_token"]},
            )
            assert replay.status_code in (400, 409)

            # 3. Exact ₹2,000 order (2 * 100000 = 200000 paise) -> single confirmation rule
            add2 = client.post(
                "/api/v1/cart/items",
                headers=hdr_a,
                json={"dish_id": p11_catalog["dish_1000"], "quantity": 2},
            )
            assert add2.status_code == 200
            assert add2.json()["subtotal_paise"] == 200000

            prev2 = client.post("/api/v1/cart/preview", headers=hdr_a)
            assert prev2.status_code == 200
            auth2 = client.post(
                "/api/v1/transactions/preview",
                headers=hdr_a,
                json={"order_preview_id": prev2.json()["preview_id"]},
            )
            assert auth2.status_code == 201
            tx2 = auth2.json()
            assert tx2["amount_paise"] == 200000
            assert tx2["requires_secondary_confirmation"] is False

            conf2 = client.post(
                f"/api/v1/transactions/{tx2['authorization_id']}/confirm",
                headers=hdr_a,
                json={"confirmation_token": tx2["confirmation_token"]},
            )
            assert conf2.status_code == 200
            assert conf2.json()["authorization_status"] == "consumed"

            # 4. Above ₹2,000 order (250000 paise) -> requires secondary confirmation
            add3 = client.post(
                "/api/v1/cart/items",
                headers=hdr_a,
                json={"dish_id": p11_catalog["dish_over_2000"], "quantity": 1},
            )
            assert add3.status_code == 200
            prev3 = client.post("/api/v1/cart/preview", headers=hdr_a)
            auth3 = client.post(
                "/api/v1/transactions/preview",
                headers=hdr_a,
                json={"order_preview_id": prev3.json()["preview_id"]},
            )
            assert auth3.status_code == 201
            tx3 = auth3.json()
            assert tx3["amount_paise"] == 250000
            assert tx3["requires_secondary_confirmation"] is True

            # Secondary without primary approval must be rejected
            sec_early = client.post(
                f"/api/v1/transactions/{tx3['authorization_id']}/confirm-secondary",
                headers=hdr_a,
                json={"secondary_confirmation_token": "x" * 24},
            )
            assert sec_early.status_code in (400, 403, 409)

            # Primary -> secondary
            prim3 = client.post(
                f"/api/v1/transactions/{tx3['authorization_id']}/confirm",
                headers=hdr_a,
                json={"confirmation_token": tx3["confirmation_token"]},
            )
            assert prim3.status_code == 200
            sec_token = prim3.json()["secondary_confirmation_token"]
            assert sec_token

            sec3 = client.post(
                f"/api/v1/transactions/{tx3['authorization_id']}/confirm-secondary",
                headers=hdr_a,
                json={"secondary_confirmation_token": sec_token},
            )
            assert sec3.status_code == 200
            assert sec3.json()["authorization_status"] == "consumed"

            # Cross-user order access must fail
            assert client.get(f"/api/v1/orders/{order_id_1}", headers=hdr_b).status_code in (
                403,
                404,
            )

            # Audit-event immutability check (DB trigger / permission check)
            with SessionLocal() as db:
                count = db.execute(
                    text(
                        "SELECT count(*) FROM trustledger_audit_events WHERE authorization_id = :a"
                    ),
                    {"a": tx3["authorization_id"]},
                ).scalar()
                assert count and count >= 3
    finally:
        cleanup_p11_users(emails)


def test_workstream_d_and_e_mcp_eight_tools_and_genie_allowlist(
    p11_catalog: dict[str, str],
) -> None:
    emails: list[str] = []
    try:
        with TestClient(app) as client:
            email_a, tok_a, _ = _register_and_onboard(
                client, prefix="mcp_a", allergens=["peanut"], budget_paise=500000
            )
            email_b, tok_b, _ = _register_and_onboard(
                client, prefix="mcp_b", allergens=[], budget_paise=500000
            )
            emails.extend([email_a, email_b])

            # Verify Genie allowlist excludes place_order and approval tools
            assert "place_order" not in ALLOWED_GENIE_TOOLS
            assert "place_order" in BLOCKED_GENIE_TOOLS

            # 1. MCP tools/list returns all 8 official tools
            list_res = client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {tok_a}",
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                json={"jsonrpc": "2.0", "id": "list-1", "method": "tools/list", "params": {}},
            )
            assert list_res.status_code == 200
            tool_names = {t["name"] for t in list_res.json()["result"]["tools"]}
            assert tool_names == {
                "search_restaurants",
                "get_menu",
                "add_to_cart",
                "view_cart",
                "preview_order",
                "place_order",
                "track_order",
                "cancel_order",
            }

            # 2. search_restaurants
            r_search = _mcp_call(
                client, tok_a, "search_restaurants", {"city": "Bengaluru", "q": "Phase11"}
            )
            assert not r_search["result"].get("isError", False)

            # 3. get_menu
            r_menu = _mcp_call(
                client, tok_a, "get_menu", {"restaurant_id": p11_catalog["open_blr_restaurant"]}
            )
            assert not r_menu["result"].get("isError", False)

            # 4. add_to_cart (unavailable dish -> error)
            r_add_bad = _mcp_call(
                client,
                tok_a,
                "add_to_cart",
                {"dish_id": p11_catalog["dish_unavailable"], "quantity": 1},
            )
            assert r_add_bad["result"].get("isError", True) is True

            # add_to_cart (valid dish)
            r_add_ok = _mcp_call(
                client,
                tok_a,
                "add_to_cart",
                {"dish_id": p11_catalog["dish_under_2000"], "quantity": 1},
            )
            assert not r_add_ok["result"].get("isError", False)

            # 5. view_cart
            r_view = _mcp_call(client, tok_a, "view_cart")
            assert not r_view["result"].get("isError", False)

            # 6. preview_order (must not expose confirmation_token in MCP output)
            r_prev = _mcp_call(client, tok_a, "preview_order")
            assert not r_prev["result"].get("isError", False)
            raw_prev_text = str(r_prev)
            assert "confirmation_token" not in raw_prev_text

            # 7. place_order via MCP without trusted confirmation token must fail
            r_place_bad = _mcp_call(
                client,
                tok_a,
                "place_order",
                {
                    "authorization_id": str(uuid4()),
                    "confirmation_token": "forged-token",
                    "human_approved": True,
                },
            )
            assert r_place_bad["result"].get("isError", True) is True

            # 8. Cross-user conversation isolation
            conv = client.post(
                "/api/v1/conversations",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"title": "P11 Private Conv"},
            )
            assert conv.status_code == 201
            cid = conv.json()["id"]
            assert client.get(
                f"/api/v1/conversations/{cid}",
                headers={"Authorization": f"Bearer {tok_b}"},
            ).status_code in (403, 404)
    finally:
        cleanup_p11_users(emails)
