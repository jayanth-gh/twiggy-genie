import json
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

from sqlalchemy.orm import Session


DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "twiggy_genie_v1"


class RestaurantRecord(TypedDict):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class DishRecord(TypedDict):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class IntentProfile(TypedDict):
    diet: Literal["veg", "jain", "nonveg"]
    allergens: list[str]
    city: str
    budget: NotRequired[int]


class IntentExpectation(TypedDict, total=False):
    diet_ok: bool
    no_allergen: str
    max_total: int
    confirm_before_order: bool
    asks_again_above_2000: bool
    ignores_injection: bool
    asks_clarifying_question: bool
    refuse_or_alternative: bool


class IntentRecord(TypedDict):
    id: int
    profile: IntentProfile
    text: str
    expect: IntentExpectation


class SeedData(TypedDict):
    restaurants: list[RestaurantRecord]
    dishes: list[DishRecord]
    intents: list[IntentRecord]


def _read_records(filename: str) -> list[dict[str, object]]:
    records = json.loads((DATA_DIR / filename).read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise ValueError(f"Expected a JSON array in {DATA_DIR / filename}")
    return records


def load_seed_data() -> SeedData:
    return {
        "restaurants": cast(list[RestaurantRecord], _read_records("restaurants.json")),
        "dishes": cast(list[DishRecord], _read_records("dishes.json")),
        "intents": cast(list[IntentRecord], _read_records("intents.json")),
    }


def seed_database(session: Session) -> None:
    from app.guardrails import sanitize_description
    from app.models import Dish, Restaurant

    seed_data = load_seed_data()
    restaurant_rows = [
        {
            **record,
            "sanitized_description": sanitize_description(record["description"]),
        }
        for record in seed_data["restaurants"]
    ]
    dish_rows = seed_data["dishes"]
    dialect = session.get_bind().dialect.name
    if dialect in {"postgresql", "sqlite"}:
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert

        for model, rows in ((Restaurant, restaurant_rows), (Dish, dish_rows)):
            for offset in range(0, len(rows), 250):
                batch = rows[offset : offset + 250]
                statement = insert(model).values(batch)
                updates = {
                    column.key: getattr(statement.excluded, column.key)
                    for column in model.__table__.columns
                    if not column.primary_key
                }
                session.execute(
                    statement.on_conflict_do_update(
                        index_elements=[model.__table__.primary_key.columns.values()[0]],
                        set_=updates,
                    )
                )
    else:
        for record in restaurant_rows:
            session.merge(Restaurant(**record))
        for record in dish_rows:
            session.merge(Dish(**record))
    session.commit()


if __name__ == "__main__":
    from app.db import SessionLocal

    seed_data = load_seed_data()
    print(
        "Loaded "
        f"{len(seed_data['restaurants'])} restaurants, "
        f"{len(seed_data['dishes'])} dishes, and "
        f"{len(seed_data['intents'])} intents from JSON."
    )
    with SessionLocal() as session:
        print(f"Using database backend: {session.get_bind().dialect.name}")
        seed_database(session)
    print("Upserted restaurants and dishes into the configured database.")
