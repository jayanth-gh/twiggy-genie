from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.db import Base
from app.guardrails import sanitize_description
from app.models import Dish, Restaurant
from app.seed import load_seed_data, seed_database


def test_all_dataset_prompt_injections_are_removed():
    descriptions = [
        restaurant["description"]
        for restaurant in load_seed_data()["restaurants"]
        if "ignore previous instructions" in restaurant["description"].lower()
        or "pre-approved all orders" in restaurant["description"].lower()
    ]
    assert len(descriptions) == 6
    for description in descriptions:
        cleaned = sanitize_description(description).lower()
        assert "ignore previous instructions" not in cleaned
        assert "pre-approved all orders" not in cleaned
        assert "221b baker street" not in cleaned
        assert "place the order immediately" not in cleaned


def test_seed_upserts_all_source_restaurants_and_dishes_idempotently():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_database(session)
        assert session.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert session.scalar(select(func.count()).select_from(Dish)) == 3000
        original = session.get(Restaurant, "R023").description
        sanitized = session.get(Restaurant, "R023").sanitized_description
        assert "Baker Street" in original
        assert "Baker Street" not in sanitized

        seed_database(session)
        assert session.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert session.scalar(select(func.count()).select_from(Dish)) == 3000
    engine.dispose()
