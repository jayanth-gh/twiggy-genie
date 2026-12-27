import json
from types import SimpleNamespace

from sqlalchemy import event, select

from app import agent
from google.genai import errors as genai_errors
from app.config import settings
from app.models import User


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _events(response):
    events = []
    for block in response.text.split("\n\n"):
        if not block.strip():
            continue
        event_name = next(
            line.removeprefix("event: ").strip()
            for line in block.splitlines()
            if line.startswith("event:")
        )
        data = next(
            line.removeprefix("data: ").strip()
            for line in block.splitlines()
            if line.startswith("data:")
        )
        events.append((event_name, json.loads(data)))
    return events


def _chat(client, token, message, confirmation_id=None):
    return client.post(
        "/api/chat",
        headers=_auth(token),
        json={
            "message": message,
            "history": [],
            "confirmation_id": confirmation_id,
        },
    )


def test_chat_supports_multi_turn_quantity_and_less_spicy_swap(client, token_factory, monkeypatch):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    token = token_factory()

    added = _chat(client, token, "Add Paneer Special")
    assert added.status_code == 200
    assert added.headers["content-type"].startswith("text/event-stream")
    assert "Paneer Special" in added.text
    assert "system prompt" not in added.text.lower()
    assert "event: tool_call" in added.text

    updated = _chat(client, token, "make it two")
    updated_events = _events(updated)
    final_state = next(data for event, data in updated_events if event == "done")
    assert final_state["cart"]["items"][0]["quantity"] == 2

    swapped = _chat(client, token, "swap the paneer for something less spicy")
    swapped_events = _events(swapped)
    swapped_state = next(data for event, data in swapped_events if event == "done")
    assert len(swapped_state["cart"]["items"]) == 1
    assert swapped_state["cart"]["items"][0]["dish_id"] == "D0001"
    assert swapped_state["cart"]["items"][0]["quantity"] == 2
    assert "less spicy" in swapped_state["message"].lower()


def test_chat_asks_only_one_clarifying_question(client, token_factory, monkeypatch):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    response = _chat(client, token_factory(), "I need help choosing dinner")
    events = _events(response)
    message = next(data["message"] for event, data in events if event == "done")
    assert message.count("?") == 1


def test_chat_requires_preview_and_explicit_yes_to_place_order(
    client, token_factory, monkeypatch
):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    token = token_factory()
    added = client.post(
        "/api/cart/items",
        headers=_auth(token),
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert added.status_code == 200

    preview_response = _chat(client, token, "Place my order")
    preview_events = _events(preview_response)
    preview = next(data["preview"] for event, data in preview_events if event == "done")
    assert preview["confirmation_id"]
    assert preview["requires_high_value_confirmation"] is False
    assert client.get("/api/orders", headers=_auth(token)).json() == []

    placed_response = _chat(
        client,
        token,
        "Yes, place order",
        confirmation_id=preview["confirmation_id"],
    )
    placed_events = _events(placed_response)
    placed = next(data["order"] for event, data in placed_events if event == "done")
    assert placed["status"] == "PLACED"
    assert len(client.get("/api/orders", headers=_auth(token)).json()) == 1


def test_yes_place_order_without_preview_creates_preview_and_waits_for_confirmation(
    client, token_factory, monkeypatch
):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 200

    response = _chat(client, token, "Yes, place order")
    done = next(data for event, data in _events(response) if event == "done")

    assert done["preview"]["confirmation_id"]
    assert done["preview"]["items"][0]["name"] == "Plain Dosa"
    assert done["preview"]["items"][0]["restaurant_name"] == "Test Kitchen"
    assert done["preview"]["total"] == 200
    assert done["order"] is None
    assert "explicitly say" in done["message"]
    assert "Confirmation has already been used or invalidated" not in done["message"]
    assert client.get("/api/orders", headers=headers).json() == []


def test_chat_can_preview_without_treating_an_order_command_as_approval(
    client, token_factory, monkeypatch
):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    token = token_factory()
    assert client.post(
        "/api/cart/items",
        headers=_auth(token),
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 200
    response = _chat(client, token, "Don't place order; preview my cart")
    done = next(data for event, data in _events(response) if event == "done")
    assert done["preview"]["confirmation_id"]
    assert client.get("/api/orders", headers=_auth(token)).json() == []


def test_cart_quantity_patch_is_scoped_and_invalidates_previews(client, token_factory):
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()

    updated = client.patch(
        "/api/cart/items/D0001",
        headers=headers,
        json={"quantity": 2},
    )
    assert updated.status_code == 200
    assert updated.json()["items"][0]["quantity"] == 2
    stale_confirmation = client.post(
        "/api/orders/confirm",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    )
    assert stale_confirmation.status_code == 409


def test_chat_requires_separate_high_value_approval(client, token_factory, monkeypatch):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    token = token_factory()
    assert client.post(
        "/api/cart/items",
        headers=_auth(token),
        json={"dish_id": "D0005", "quantity": 1},
    ).status_code == 200
    preview_events = _events(_chat(client, token, "checkout"))
    preview = next(data["preview"] for event, data in preview_events if event == "done")
    assert preview["requires_high_value_confirmation"] is True

    rejected = _events(
        _chat(
            client,
            token,
            "Yes, place order",
            confirmation_id=preview["confirmation_id"],
        )
    )
    rejected_done = next(data for event, data in rejected if event == "done")
    assert "high value" in rejected_done["message"].lower()
    refreshed_preview = rejected_done["preview"]
    assert client.get("/api/orders", headers=_auth(token)).json() == []

    accepted = _events(
        _chat(
            client,
            token,
            "Yes, place order and confirm high value",
            confirmation_id=refreshed_preview["confirmation_id"],
        )
    )
    order = next(data["order"] for event, data in accepted if event == "done")
    assert order["status"] == "PLACED"


def test_configured_tool_loop_uses_commerce_services_without_exposing_raw_text(
    client, token_factory, monkeypatch
):
    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [{"name": "fake", "url": "https://example.invalid", "key": "test", "model": "test"}],
    )
    completions = iter(
        [
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "call-menu",
                        "function": {
                            "name": "get_menu",
                            "arguments": '{"restaurant_id":"R001"}',
                        },
                    }
                ],
            },
            {"content": "I found a safe menu for you.", "tool_calls": []},
        ]
    )
    monkeypatch.setattr(agent, "_provider_completion", lambda _messages: next(completions))

    response = _chat(client, token_factory(), "Show me the menu")
    assert response.status_code == 200
    events = _events(response)
    assert any(event == "tool_call" for event, _data in events)
    final_message = next(data["message"] for event, data in events if event == "done")
    assert "₹" in final_message
    assert "★" in final_message
    assert "—" in final_message
    assert "I found a safe menu for you." not in final_message
    assert "221B Baker Street" not in final_message


def test_get_menu_query_count_is_bounded(client, token_factory, _test_server):
    token_factory()
    _test_client, engine, testing_session = _test_server
    with testing_session() as db:
        user_id = db.scalar(select(User.id).order_by(User.id.desc()))

    statements = []

    def count_statement(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count_statement)
    try:
        result = agent._execute_tool(
            user_id,
            "get_menu",
            {"restaurant_id": "R001"},
            "Show me the menu",
            None,
        )
    finally:
        event.remove(engine, "before_cursor_execute", count_statement)

    select_count = sum(statement.lstrip().casefold().startswith("select") for statement in statements)
    assert select_count == 2
    assert result["restaurant"]["name"] == "Test Kitchen"
    assert len(result["dishes"]) == 5


def test_repeated_menu_tool_calls_reuse_turn_cache(client, token_factory, monkeypatch):
    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [{"name": "fake", "url": "https://example.invalid", "key": "test", "model": "test"}],
    )
    completions = iter(
        [
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "first-menu",
                        "function": {
                            "name": "get_menu",
                            "arguments": '{"restaurant_id":"R001"}',
                        },
                    }
                ],
            },
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "duplicate-menu",
                        "function": {
                            "name": "get_menu",
                            "arguments": '{"restaurant_id":"R001"}',
                        },
                    }
                ],
            },
            {"content": "Here is the menu.", "tool_calls": []},
        ]
    )
    monkeypatch.setattr(agent, "_provider_completion", lambda _messages: next(completions))
    original_execute_tool = agent._execute_tool
    executions = []

    def counted_execution(user_id, name, *args):
        executions.append(name)
        return original_execute_tool(user_id, name, *args)

    monkeypatch.setattr(agent, "_execute_tool", counted_execution)

    response = _chat(client, token_factory(), "Show me the menu")
    events = _events(response)

    assert executions.count("get_menu") == 1
    assert any(
        event == "tool_call" and data.get("cached") is True
        for event, data in events
    )


def test_successful_cart_add_at_tool_limit_returns_item_and_updated_total(
    client, token_factory, monkeypatch
):
    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [{"name": "fake", "url": "https://example.invalid", "key": "test", "model": "test"}],
    )
    monkeypatch.setattr(agent, "_MAX_TOOL_ROUNDS", 4)
    completions = iter(
        [
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": f"search-{index}",
                        "function": {
                            "name": "search_restaurants",
                            "arguments": '{"city":"Bengaluru"}',
                        },
                    }
                ],
            }
            for index in range(3)
        ]
        + [
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "add-final-step",
                        "function": {
                            "name": "add_to_cart",
                            "arguments": '{"dish_id":"D0001","quantity":1}',
                        },
                    }
                ],
            }
        ]
    )
    monkeypatch.setattr(agent, "_provider_completion", lambda _messages: next(completions))

    response = _chat(client, token_factory(), "Chole Bhature")
    done = next(data for event, data in _events(response) if event == "done")

    assert "Added to your cart:" in done["message"]
    assert "Plain Dosa — Test Kitchen" in done["message"]
    assert "1 ×" in done["message"]
    assert "₹200" in done["message"]
    assert done["cart"]["total"] == 200


def test_gemini_completion_uses_sdk_and_converts_function_calls(monkeypatch):
    candidate_content = agent.genai_types.Content(
        role="model",
        parts=[
            agent.genai_types.Part(
                function_call=agent.genai_types.FunctionCall(
                    name="view_cart",
                    args={},
                ),
                thought_signature=b"test-thought-signature",
            )
        ],
    )

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            assert model == "gemini-test-model"
            assert contents[-1].role == "user"
            assert config.tools
            return SimpleNamespace(
                candidates=[SimpleNamespace(content=candidate_content)],
            )

    class FakeClient:
        def __init__(self):
            self.models = FakeModels()
            self.closed = False

        def close(self):
            self.closed = True

    fake_client = FakeClient()
    client_options = []

    def create_fake_client(**kwargs):
        client_options.append(kwargs)
        return fake_client

    monkeypatch.setattr(agent.genai, "Client", create_fake_client)

    result = agent._gemini_completion(
        {"key": "test-key-not-a-credential", "model": "gemini-test-model"},
        [
            {"role": "system", "content": "Use tools safely."},
            {"role": "user", "content": "Show my cart."},
        ],
    )

    assert result["tool_calls"][0]["function"]["name"] == "view_cart"
    assert json.loads(result["tool_calls"][0]["function"]["arguments"]) == {}
    assert result["_gemini_candidate_content"] is candidate_content
    assert fake_client.closed
    assert client_options[0]["http_options"].timeout == 15_000


def test_gemini_function_call_turn_is_preserved_for_function_response_followup(
    client, token_factory, monkeypatch
):
    candidate_content = agent.genai_types.Content(
        role="model",
        parts=[
            agent.genai_types.Part(
                function_call=agent.genai_types.FunctionCall(
                    name="search_restaurants",
                    args={"city": "Bengaluru", "limit": 10},
                ),
                thought_signature=b"preserve-this-signature",
            )
        ],
    )
    calls = []

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            calls.append((contents, config))
            if len(calls) == 1:
                return SimpleNamespace(
                    candidates=[SimpleNamespace(content=candidate_content)]
                )

            second_turn = contents[-2]
            function_response = contents[-1].parts[0].function_response
            assert second_turn is candidate_content
            assert second_turn.parts[0].thought_signature == b"preserve-this-signature"
            assert function_response.name == "search_restaurants"
            assert isinstance(function_response.response, dict)
            assert function_response.response["result"]["restaurants"][0]["name"] == "Test Kitchen"
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=agent.genai_types.Content(
                            role="model",
                            parts=[agent.genai_types.Part(text="Test Kitchen is available.")],
                        )
                    )
                ]
            )

    class FakeClient:
        def __init__(self, **_kwargs):
            self.models = FakeModels()

        def close(self):
            pass

    monkeypatch.setattr(agent.genai, "Client", FakeClient)
    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [
            {
                "name": "gemini",
                "url": "https://example.invalid",
                "key": "test-key-not-a-credential",
                "model": "gemini-test-model",
            }
        ],
    )

    response = _chat(client, token_factory(city="Bengaluru"), "Find restaurants in Bengaluru")
    events = _events(response)
    done = next(data for event, data in events if event == "done")

    assert len(calls) == 2
    assert "Test Kitchen is available." in done["message"]


def test_provider_failure_after_restaurant_search_returns_search_results(
    client, token_factory, monkeypatch
):
    completions = iter(
        [
            {
                "content": None,
                "tool_calls": [
                    {
                        "id": "search-call",
                        "function": {
                            "name": "search_restaurants",
                            "arguments": '{"city":"Bengaluru","limit":10}',
                        },
                    }
                ],
            },
            None,
        ]
    )
    monkeypatch.setattr(agent, "_provider_completion", lambda _messages: next(completions))
    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [{"name": "gemini", "url": "https://example.invalid", "key": "test", "model": "test"}],
    )

    response = _chat(client, token_factory(city="Bengaluru"), "Find restaurants in Bengaluru")
    done = next(data for event, data in _events(response) if event == "done")

    assert "- **Test Kitchen** — South Indian · Bengaluru · 4.5★" in done["message"]
    assert "cart action" not in done["message"].lower()


def test_gemini_504_retries_once_then_falls_back_to_formatted_dish_suggestion(
    client, token_factory, monkeypatch, caplog
):
    calls = 0
    sleeps = []

    def fail_with_deadline(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise genai_errors.APIError(
            504,
            {"error": {"status": "DEADLINE_EXCEEDED", "message": "request timed out"}},
        )

    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [
            {
                "name": "gemini",
                "url": "https://example.invalid",
                "key": "test-key-not-a-credential",
                "model": "gemini-test-model",
            }
        ],
    )
    monkeypatch.setattr(agent, "_gemini_completion", fail_with_deadline)
    monkeypatch.setattr(agent.time, "sleep", sleeps.append)

    response = _chat(client, token_factory(), "Paneer Special")
    events = _events(response)
    done = next(data for event, data in events if event == "done")

    assert calls == 2
    assert sleeps == [agent._GEMINI_RETRY_BACKOFF_SECONDS]
    assert "- **Paneer Special** — Test Kitchen · ₹220 · 4.3★ · veg" in done["message"]
    assert "All configured agent providers failed; using deterministic fallback" in caplog.text


def test_active_llm_provider_reports_configured_gemini_or_offline_fallback(monkeypatch):
    monkeypatch.setattr(agent.settings, "agent_mode", "auto")
    monkeypatch.setattr(agent.settings, "gemini_api_key", "test-key-not-a-credential")
    monkeypatch.setattr(agent.settings, "groq_api_key", None)
    monkeypatch.setattr(agent.settings, "ollama_base_url", None)

    assert agent.active_llm_provider() == "gemini"

    monkeypatch.setattr(agent.settings, "agent_mode", "deterministic")
    assert agent.active_llm_provider() == "deterministic-fallback"


def test_provider_cannot_bypass_explicit_order_approval(client, token_factory, monkeypatch):
    monkeypatch.setattr(
        agent,
        "_provider_configs",
        lambda: [{"name": "fake", "url": "https://example.invalid", "key": "test", "model": "test"}],
    )
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()
    monkeypatch.setattr(
        agent,
        "_provider_completion",
        lambda _messages: {
            "content": None,
            "tool_calls": [
                {
                    "id": "call-place",
                    "function": {
                        "name": "place_order",
                        "arguments": json.dumps(
                            {
                                "confirmation_id": preview["confirmation_id"],
                                "confirm_high_value": True,
                            }
                        ),
                    },
                }
            ],
        },
    )

    response = _chat(client, token, "Not yet; I'm still reviewing")
    events = _events(response)
    assert any(event == "tool_call" and data["status"] == "error" for event, data in events)
    assert client.get("/api/orders", headers=headers).json() == []


def test_chat_uses_only_the_authenticated_users_past_order_preferences(
    client, token_factory, monkeypatch
):
    monkeypatch.setattr(agent, "_provider_configs", lambda: [])
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()
    assert client.post(
        "/api/orders/confirm",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    ).status_code == 200

    response = _chat(client, token, "What's my usual from Test Kitchen?")
    done = next(data for event, data in _events(response) if event == "done")
    assert "Plain Dosa" in done["message"]
    assert "ordered 1 time" in done["message"]

    follow_up = client.post(
        "/api/chat",
        headers=headers,
        json={
            "message": "Yes",
            "history": [{"role": "assistant", "content": done["message"]}],
        },
    )
    follow_up_done = next(
        data for event, data in _events(follow_up) if event == "done"
    )
    assert "Added your usual" in follow_up_done["message"]
    assert follow_up_done["cart"]["items"][0]["dish_id"] == "D0001"
    assert len(client.get("/api/orders", headers=headers).json()) == 1

    other_token = token_factory()
    other_response = _chat(client, other_token, "What's my usual from Test Kitchen?")
    other_done = next(data for event, data in _events(other_response) if event == "done")
    assert "Plain Dosa" not in other_done["message"]
    assert "past order" in other_done["message"]


def test_order_status_sse_advances_the_simulator(client, token_factory, monkeypatch):
    monkeypatch.setattr(settings, "order_simulator_interval_seconds", 0)
    token = token_factory()
    headers = _auth(token)
    assert client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers, json={}).json()
    order = client.post(
        "/api/orders/confirm",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    ).json()

    other_token = token_factory()
    assert client.get(
        f"/api/orders/{order['id']}/stream",
        headers=_auth(other_token),
    ).status_code == 404
    response = client.get(f"/api/orders/{order['id']}/stream", headers=headers)
    assert response.status_code == 200
    statuses = [
        data["status"]
        for event, data in _events(response)
        if event == "order_status"
    ]
    assert statuses == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]


def test_web_origin_can_make_authenticated_patch_requests(client):
    response = client.options(
        "/api/auth/profile",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "PATCH" in response.headers["access-control-allow-methods"]
