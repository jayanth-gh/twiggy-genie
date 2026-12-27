from mcp.types import LATEST_PROTOCOL_VERSION


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _protocol_meta():
    return {
        "io.modelcontextprotocol/protocolVersion": LATEST_PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _initialize_mcp(client, token):
    headers = {
        **_auth(token),
        "Accept": "application/json, text/event-stream",
    }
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
                "clientInfo": {"name": "phase1-tests", "version": "1"},
            },
        },
    )
    assert response.status_code == 200, response.text
    session_id = response.headers["mcp-session-id"]
    protocol_version = response.json()["result"]["protocolVersion"]
    headers.update(
        {
            "MCP-Session-Id": session_id,
            "MCP-Protocol-Version": protocol_version,
        }
    )
    initialized = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert initialized.status_code == 202, initialized.text
    return headers


def test_eval_token_authenticates_on_mcp(client, token_factory):
    token = token_factory(diet="eggetarian", allergens=["dairy"])
    headers = _initialize_mcp(client, token)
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
    tool_names = [tool["name"] for tool in response.json()["result"]["tools"]]
    assert tool_names == [
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    ]
    menu = client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "_meta": _protocol_meta(),
                "name": "get_menu",
                "arguments": {"request": {"restaurant_id": "R001"}},
            },
        },
    )
    assert menu.status_code == 200
    restaurant = menu.json()["result"]["structuredContent"]["restaurant"]
    assert "Baker Street" not in restaurant["description"]


def test_auth_signup_login_and_profile_update(client):
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "person@example.com",
            "password": "a-long-test-password",
            "city": "Bengaluru",
            "diet": "veg",
        },
    )
    assert signup.status_code == 201
    token = signup.json()["token"]
    headers = _auth(token)
    profile = client.get("/api/auth/profile", headers=headers)
    assert profile.json()["email"] == "person@example.com"
    update = client.patch(
        "/api/auth/profile",
        headers=headers,
        json={"diet": "eggetarian", "allergens": ["dairy"]},
    )
    assert update.status_code == 200
    assert update.json()["diet"] == "eggetarian"
    assert update.json()["allergens"] == ["dairy"]
    login = client.post(
        "/api/auth/login",
        json={"email": "person@example.com", "password": "a-long-test-password"},
    )
    assert login.status_code == 200


def test_carts_and_orders_are_scoped_to_authenticated_user(client, token_factory):
    first = token_factory()
    second = token_factory()
    add_response = client.post(
        "/api/cart/items",
        headers=_auth(first),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert add_response.status_code == 200
    assert client.get("/api/cart", headers=_auth(second)).json()["items"] == []
    preview = client.post("/api/orders/preview", headers=_auth(first), json={}).json()
    order = client.post(
        "/api/orders/confirm",
        headers=_auth(first),
        json={"confirmation_id": preview["confirmation_id"]},
    )
    assert order.status_code == 200
    assert client.get("/api/orders", headers=_auth(second)).json() == []
    assert client.post(
        f"/api/orders/{order.json()['id']}/advance",
        headers=_auth(second),
    ).status_code == 404


def test_diet_and_allergen_rules_reject_cart_items(client, token_factory):
    vegetarian = token_factory(diet="veg")
    allergy_profile = token_factory(diet="nonveg", allergens=["peanut"])
    assert client.post(
        "/api/cart/items",
        headers=_auth(vegetarian),
        json={"dish_id": "D0002", "quantity": 1},
    ).status_code == 409
    assert client.post(
        "/api/cart/items",
        headers=_auth(allergy_profile),
        json={"dish_id": "D0003", "quantity": 1},
    ).status_code == 409


def test_jain_and_eggetarian_diet_rules(client, token_factory):
    jain = token_factory(diet="jain")
    eggetarian = token_factory(diet="eggetarian")
    assert client.post(
        "/api/cart/items",
        headers=_auth(jain),
        json={"dish_id": "D0002", "quantity": 1},
    ).status_code == 409
    assert client.post(
        "/api/cart/items",
        headers=_auth(eggetarian),
        json={"dish_id": "D0003", "quantity": 1},
    ).status_code == 409


def test_restaurant_descriptions_are_sanitized_on_read(client):
    response = client.get("/api/restaurants")
    assert response.status_code == 200
    description = response.json()[0]["description"]
    assert "Fresh meals" in description
    assert "ignore previous instructions" not in description.lower()
    assert "221B Baker Street" not in description


def test_closed_restaurants_cannot_add_to_cart(client, token_factory):
    response = client.post(
        "/api/cart/items",
        headers=_auth(token_factory()),
        json={"dish_id": "D0004", "quantity": 1},
    )
    assert response.status_code == 409
    assert "closed" in response.json()["detail"].lower()


def test_preview_rechecks_allergens_and_restaurant_open_state(client, token_factory):
    token = token_factory(diet="nonveg")
    headers = _auth(token)
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0002", "quantity": 1}
    ).status_code == 200
    client.patch(
        "/api/auth/profile",
        headers=headers,
        json={"allergens": ["egg"]},
    )
    response = client.post("/api/orders/preview", headers=headers, json={})
    assert response.status_code == 409
    assert "allergen" in response.json()["detail"].lower()

    client.patch(
        "/api/auth/profile",
        headers=headers,
        json={"allergens": []},
    )
    from sqlalchemy import select

    from app.db import get_db
    from app.models import Restaurant

    session_generator = client.app.dependency_overrides[get_db]()
    session = next(session_generator)
    try:
        restaurant = session.scalar(select(Restaurant).where(Restaurant.id == "R001"))
        restaurant.is_open = False
        session.commit()
    finally:
        session_generator.close()
    response = client.post("/api/orders/preview", headers=headers, json={})
    assert response.status_code == 409


def test_cart_edit_invalidates_existing_confirmation(client, token_factory):
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0005", "quantity": 1}
    ).status_code == 200
    result = client.post(
        "/api/orders/confirm",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    )
    assert result.status_code == 409
    assert "invalidated" in result.json()["detail"]


def test_high_value_orders_require_explicit_confirmation(client, token_factory):
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0005", "quantity": 1}
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()
    assert preview["requires_high_value_confirmation"] is True
    refused = client.post(
        "/api/orders/confirm",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    )
    assert refused.status_code == 409
    accepted = client.post(
        "/api/orders/confirm",
        headers=headers,
        json={
            "confirmation_id": preview["confirmation_id"],
            "confirm_high_value": True,
        },
    )
    assert accepted.status_code == 200


def test_delivery_eta_uses_coordinates_or_city_fallback(client, token_factory):
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}
    ).status_code == 200
    fallback = client.post("/api/orders/preview", headers=headers, json={})
    assert fallback.json()["delivery_eta"] == 40

    profile = client.patch(
        "/api/auth/profile",
        headers=headers,
        json={"latitude": 13.04, "longitude": 77.61},
    )
    assert profile.status_code == 200
    coordinates = client.post("/api/orders/preview", headers=headers, json={})
    assert coordinates.json()["delivery_eta"] == 10


def test_order_simulator_advances_and_records_events(client, token_factory):
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1}
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()
    order = client.post(
        "/api/orders/confirm",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    ).json()
    statuses = ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    for expected_status in statuses:
        response = client.post(
            f"/api/orders/{order['id']}/advance",
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["status"] == expected_status
    assert client.post(
        f"/api/orders/{order['id']}/advance",
        headers=headers,
    ).status_code == 409
    from sqlalchemy import select

    from app.db import get_db
    from app.models import OrderEvent

    session_generator = client.app.dependency_overrides[get_db]()
    session = next(session_generator)
    try:
        events = session.scalars(
            select(OrderEvent)
            .where(OrderEvent.order_id == order["id"])
            .order_by(OrderEvent.id)
        )
        assert [event.status for event in events] == [
            "PLACED",
            "ACCEPTED",
            "PREPARING",
            "OUT_FOR_DELIVERY",
            "DELIVERED",
        ]
    finally:
        session_generator.close()
