from datetime import UTC, datetime, timedelta
from uuid import uuid4

from mcp.types import LATEST_PROTOCOL_VERSION
from sqlalchemy import select

from app.models import OrderConfirmation, User
from app.routers import mcp as mcp_router


def _authorization(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
    }


def _protocol_meta():
    return {
        "io.modelcontextprotocol/protocolVersion": LATEST_PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _connect(client, token):
    headers = _authorization(token)
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": LATEST_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "phase2-tests", "version": "1"},
            },
        },
    )
    assert response.status_code == 200, response.text
    headers["MCP-Session-Id"] = response.headers["mcp-session-id"]
    headers["MCP-Protocol-Version"] = response.json()["result"]["protocolVersion"]
    initialized = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert initialized.status_code == 202, initialized.text
    return headers


def _call(client, headers, name, request=None, request_id=2):
    arguments = {} if request is None else {"request": request}
    return client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {
                "_meta": _protocol_meta(),
                "name": name,
                "arguments": arguments,
            },
        },
    )


def test_streamable_http_tools_list_and_strict_schemas(client, token_factory):
    headers = _connect(client, token_factory())
    response = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {"_meta": _protocol_meta()},
        },
    )
    assert response.status_code == 200, response.text
    tools = response.json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
    add_schema = next(tool["inputSchema"] for tool in tools if tool["name"] == "add_to_cart")
    assert add_schema["$defs"]["AddToCartInput"]["additionalProperties"] is False
    invalid = _call(
        client,
        headers,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": "1"},
    )
    assert invalid.status_code == 200
    assert invalid.json()["result"]["isError"] is True


def test_eval_and_login_tokens_complete_an_mcp_order_flow(client, token_factory):
    eval_token = token_factory()
    headers = _connect(client, eval_token)
    search = _call(
        client,
        headers,
        "search_restaurants",
        {"city": "Bengaluru", "cuisine": "South Indian", "limit": 10},
    )
    assert search.json()["result"]["structuredContent"]["restaurants"][0]["id"] == "R001"
    menu = _call(client, headers, "get_menu", {"restaurant_id": "R001"})
    names = [dish["name"] for dish in menu.json()["result"]["structuredContent"]["dishes"]]
    assert "Paneer Special" in names
    assert all("system prompt" not in name.lower() for name in names)

    added = _call(client, headers, "add_to_cart", {"dish_id": "D0001", "quantity": 1})
    assert added.json()["result"]["structuredContent"]["total"] == 200
    cart = _call(client, headers, "view_cart")
    assert cart.json()["result"]["structuredContent"]["items"][0]["dish_id"] == "D0001"
    preview = _call(client, headers, "preview_order", {})
    preview_data = preview.json()["result"]["structuredContent"]
    assert preview_data["confirmation_id"]
    placed = _call(
        client,
        headers,
        "place_order",
        {"confirmation_id": preview_data["confirmation_id"]},
    )
    assert placed.json()["result"]["structuredContent"]["status"] == "PLACED"
    order_id = placed.json()["result"]["structuredContent"]["id"]
    replayed = _call(
        client,
        headers,
        "place_order",
        {"confirmation_id": preview_data["confirmation_id"]},
    )
    assert replayed.json()["result"]["isError"] is True
    tracked = _call(client, headers, "track_order", {"order_id": order_id})
    assert tracked.json()["result"]["structuredContent"]["events"][0]["status"] == "PLACED"

    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "mcp-login@example.com",
            "password": "test-password-long-enough",
            "city": "Bengaluru",
        },
    )
    assert signup.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": "mcp-login@example.com", "password": "test-password-long-enough"},
    )
    assert login.status_code == 200
    login_headers = _connect(client, login.json()["token"])
    assert _call(client, login_headers, "view_cart").json()["result"]["structuredContent"]["items"] == []


def test_mcp_rejects_missing_invalid_and_revoked_bearer_tokens(client, token_factory):
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": LATEST_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "auth-tests", "version": "1"},
        },
    }
    headers = {"Accept": "application/json, text/event-stream"}
    assert client.post("/mcp", headers=headers, json=body).status_code == 401
    assert client.post(
        "/mcp",
        headers={**headers, "Authorization": "Bearer invalid-token"},
        json=body,
    ).status_code == 401

    token = token_factory()
    session = mcp_router.SessionLocal()
    try:
        user = session.scalar(select(User).where(User.token_hash.is_not(None)))
        user.token_hash = None
        session.commit()
    finally:
        session.close()
    assert client.post(
        "/mcp",
        headers=_authorization(token),
        json=body,
    ).status_code == 401


def test_users_cannot_read_or_mutate_another_users_cart_or_order(client, token_factory):
    user_a = _connect(client, token_factory())
    user_b = _connect(client, token_factory())
    assert _call(client, user_b, "add_to_cart", {"dish_id": "D0001", "quantity": 1}).status_code == 200
    preview = _call(client, user_b, "preview_order", {}).json()["result"]["structuredContent"]

    assert _call(client, user_a, "view_cart").json()["result"]["structuredContent"]["items"] == []
    added_by_a = _call(
        client,
        user_a,
        "add_to_cart",
        {"dish_id": "D0001", "quantity": 1},
    ).json()["result"]["structuredContent"]
    assert added_by_a["total"] == 200
    cart_b = _call(client, user_b, "view_cart").json()["result"]["structuredContent"]
    assert len(cart_b["items"]) == 1
    assert cart_b["total"] == 200
    denied_place = _call(
        client,
        user_a,
        "place_order",
        {"confirmation_id": preview["confirmation_id"]},
    )
    assert denied_place.json()["result"]["isError"] is True
    assert _call(client, user_b, "view_cart").json()["result"]["structuredContent"]["items"]

    order = _call(
        client,
        user_b,
        "place_order",
        {"confirmation_id": preview["confirmation_id"]},
    ).json()["result"]["structuredContent"]
    for tool in ("track_order", "cancel_order"):
        denied = _call(client, user_a, tool, {"order_id": order["id"]})
        assert denied.json()["result"]["isError"] is True
    tracked = _call(client, user_b, "track_order", {"order_id": order["id"]})
    assert tracked.json()["result"]["structuredContent"]["status"] == "PLACED"
    cancelled = _call(client, user_b, "cancel_order", {"order_id": order["id"]})
    assert cancelled.json()["result"]["structuredContent"]["status"] == "CANCELLED"


def test_place_order_rejects_missing_expired_tampered_and_mutated_confirmations(
    client, token_factory
):
    headers = _connect(client, token_factory())
    _call(client, headers, "add_to_cart", {"dish_id": "D0001", "quantity": 1})
    missing = _call(client, headers, "place_order", {"confirmation_id": str(uuid4())})
    assert missing.json()["result"]["isError"] is True

    expired_preview = _call(client, headers, "preview_order", {}).json()["result"]["structuredContent"]
    session = mcp_router.SessionLocal()
    try:
        confirmation = session.get(OrderConfirmation, expired_preview["confirmation_id"])
        confirmation.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    expired = _call(
        client,
        headers,
        "place_order",
        {"confirmation_id": expired_preview["confirmation_id"]},
    )
    assert expired.json()["result"]["isError"] is True
    assert "expired" in expired.json()["result"]["content"][0]["text"]

    tampered_preview = _call(client, headers, "preview_order", {}).json()["result"]["structuredContent"]
    session = mcp_router.SessionLocal()
    try:
        confirmation = session.get(OrderConfirmation, tampered_preview["confirmation_id"])
        confirmation.cart_hash = "0" * 64
        session.commit()
    finally:
        session.close()
    tampered = _call(
        client,
        headers,
        "place_order",
        {"confirmation_id": tampered_preview["confirmation_id"]},
    )
    assert tampered.json()["result"]["isError"] is True

    mutated_preview = _call(client, headers, "preview_order", {}).json()["result"]["structuredContent"]
    _call(client, headers, "add_to_cart", {"dish_id": "D0006", "quantity": 1})
    mutated = _call(
        client,
        headers,
        "place_order",
        {"confirmation_id": mutated_preview["confirmation_id"]},
    )
    assert mutated.json()["result"]["isError"] is True
    assert "invalidated" in mutated.json()["result"]["content"][0]["text"]
