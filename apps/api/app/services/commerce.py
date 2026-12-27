import hashlib
import json
import math
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.guardrails import (
    sanitize_description,
    sanitize_dish_text,
    validate_dish_for_user,
)
from app.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderEvent,
    Restaurant,
    User,
)

CONFIRMATION_TTL = timedelta(minutes=10)
HIGH_VALUE_THRESHOLD = 2000
FALLBACK_TRAVEL_MINUTES = {
    "Bengaluru": 30,
    "Mumbai": 35,
    "Delhi": 30,
    "Hyderabad": 30,
    "Chennai": 30,
    "Pune": 25,
}


def get_or_create_cart(db: Session, user: User) -> Cart:
    cart = db.scalar(
        select(Cart)
        .where(Cart.user_id == user.id)
        .options(selectinload(Cart.items).joinedload(CartItem.dish).joinedload(Dish.restaurant))
    )
    if cart is None:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.flush()
    return cart


def cart_hash(cart: Cart, user_id: int) -> str:
    payload = {
        "user_id": user_id,
        "items": sorted(
            ({"dish_id": item.dish_id, "quantity": item.quantity} for item in cart.items),
            key=lambda entry: entry["dish_id"],
        ),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _invalidate_confirmations(db: Session, user_id: int) -> None:
    now = datetime.now(UTC)
    confirmations = db.scalars(
        select(OrderConfirmation).where(
            OrderConfirmation.user_id == user_id,
            OrderConfirmation.consumed_at.is_(None),
        )
    )
    for confirmation in confirmations:
        confirmation.consumed_at = now


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int) -> Cart:
    dish = db.scalar(
        select(Dish)
        .where(Dish.id == dish_id)
        .options(joinedload(Dish.restaurant))
    )
    if dish is None:
        raise LookupError("Dish not found")
    validate_dish_for_user(user, dish)
    if not dish.restaurant.is_open:
        raise ValueError(
            f"{sanitize_dish_text(dish.restaurant.name)} is closed and cannot accept orders"
        )

    cart = get_or_create_cart(db, user)
    item = next((entry for entry in cart.items if entry.dish_id == dish.id), None)
    if item is None:
        cart.items.append(CartItem(dish=dish, quantity=quantity))
    else:
        item.quantity += quantity
    _invalidate_confirmations(db, user.id)
    db.flush()
    return cart


def remove_from_cart(db: Session, user: User, dish_id: str) -> Cart:
    cart = get_or_create_cart(db, user)
    item = next((entry for entry in cart.items if entry.dish_id == dish_id), None)
    if item is None:
        raise LookupError("Cart item not found")
    cart.items.remove(item)
    _invalidate_confirmations(db, user.id)
    db.flush()
    return cart


def set_cart_quantity(db: Session, user: User, dish_id: str, quantity: int) -> Cart:
    if quantity < 1:
        raise ValueError("Cart quantity must be at least 1")
    cart = get_or_create_cart(db, user)
    item = next((entry for entry in cart.items if entry.dish_id == dish_id), None)
    if item is None:
        raise LookupError("Cart item not found")
    validate_dish_for_user(user, item.dish)
    if not item.dish.restaurant.is_open:
        raise ValueError(
            f"{sanitize_dish_text(item.dish.restaurant.name)} is closed and cannot accept orders"
        )
    item.quantity = quantity
    _invalidate_confirmations(db, user.id)
    db.flush()
    return cart


def _travel_minutes(
    user: User,
    restaurant: Restaurant,
    destination_latitude: float | None,
    destination_longitude: float | None,
) -> int:
    latitude = destination_latitude if destination_latitude is not None else user.latitude
    longitude = destination_longitude if destination_longitude is not None else user.longitude
    if latitude is not None and longitude is not None:
        earth_radius_km = 6371.0
        lat1, lat2 = math.radians(latitude), math.radians(restaurant.lat)
        delta_lat = math.radians(restaurant.lat - latitude)
        delta_lng = math.radians(restaurant.lng - longitude)
        haversine = (
            math.sin(delta_lat / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lng / 2) ** 2
        )
        distance_km = 2 * earth_radius_km * math.asin(math.sqrt(min(1.0, haversine)))
        return max(0, math.ceil(distance_km / 25 * 60))
    return FALLBACK_TRAVEL_MINUTES.get(user.city, 30)


def _build_order_preview(
    db: Session,
    user: User,
    destination_latitude: float | None = None,
    destination_longitude: float | None = None,
) -> tuple[Cart, list[dict[str, object]], int, int]:
    cart = get_or_create_cart(db, user)
    if not cart.items:
        raise ValueError("Cart is empty")

    total = 0
    lines: list[dict[str, object]] = []
    delivery_eta = 0
    for item in cart.items:
        dish = item.dish
        restaurant = dish.restaurant
        validate_dish_for_user(user, dish)
        if not restaurant.is_open:
            raise ValueError(
                f"{sanitize_dish_text(restaurant.name)} is closed and cannot accept orders"
            )
        total += dish.price * item.quantity
        travel_minutes = _travel_minutes(
            user, restaurant, destination_latitude, destination_longitude
        )
        delivery_eta = max(delivery_eta, dish.prep_minutes + travel_minutes)
        lines.append(
            {
                "dish_id": dish.id,
                "name": sanitize_dish_text(dish.name),
                "restaurant_id": restaurant.id,
                "restaurant_name": sanitize_dish_text(restaurant.name),
                "quantity": item.quantity,
                "unit_price": dish.price,
                "line_total": dish.price * item.quantity,
            }
        )

    return cart, lines, total, delivery_eta


def preview_order(
    db: Session,
    user: User,
    destination_latitude: float | None = None,
    destination_longitude: float | None = None,
) -> dict[str, object]:
    cart, lines, total, delivery_eta = _build_order_preview(
        db, user, destination_latitude, destination_longitude
    )
    now = datetime.now(UTC)
    confirmation = OrderConfirmation(
        id=str(uuid.uuid4()),
        user_id=user.id,
        cart_hash=cart_hash(cart, user.id),
        expires_at=now + CONFIRMATION_TTL,
        delivery_eta=delivery_eta,
        single_use=True,
    )
    db.add(confirmation)
    db.flush()
    return {
        "items": lines,
        "total": total,
        "delivery_eta": delivery_eta,
        "confirmation_id": confirmation.id,
        "confirmation_expires_at": confirmation.expires_at,
        "requires_high_value_confirmation": total > HIGH_VALUE_THRESHOLD,
    }


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def confirm_order(
    db: Session,
    user: User,
    confirmation_id: str,
    confirm_high_value: bool = False,
) -> Order:
    confirmation = db.scalar(
        select(OrderConfirmation)
        .where(
            OrderConfirmation.id == confirmation_id,
            OrderConfirmation.user_id == user.id,
        )
        .with_for_update()
    )
    if confirmation is None:
        raise LookupError("Confirmation not found")
    now = datetime.now(UTC)
    if confirmation.consumed_at is not None or not confirmation.single_use:
        raise ValueError("Confirmation has already been used or invalidated")
    if _utc(confirmation.expires_at) <= now:
        raise ValueError("Confirmation has expired")

    cart = get_or_create_cart(db, user)
    if not cart.items or cart_hash(cart, user.id) != confirmation.cart_hash:
        confirmation.consumed_at = now
        db.flush()
        raise ValueError("Cart changed after preview; request a new order preview")

    _, lines, total, _delivery_eta = _build_order_preview(
        db,
        user,
        user.latitude,
        user.longitude,
    )
    if total > HIGH_VALUE_THRESHOLD and not confirm_high_value:
        raise ValueError("Orders over 2000 require confirm_high_value=true")

    order = Order(
        user_id=user.id,
        total=total,
        delivery_eta=confirmation.delivery_eta,
        status="PLACED",
        items=lines,
    )
    db.add(order)
    confirmation.consumed_at = now
    db.flush()
    db.add(OrderEvent(order_id=order.id, status="PLACED"))
    for item in list(cart.items):
        cart.items.remove(item)
    db.flush()
    return order


def list_user_orders(db: Session, user: User) -> list[Order]:
    return list(
        db.scalars(
            select(Order)
            .where(Order.user_id == user.id)
            .options(selectinload(Order.events))
            .order_by(Order.id.desc())
        )
    )


def search_restaurants(
    db: Session,
    city: str | None = None,
    cuisine: str | None = None,
    limit: int = 20,
) -> list[dict[str, object]]:
    query = select(Restaurant).order_by(Restaurant.id).limit(limit)
    if city:
        query = query.where(Restaurant.city.ilike(city))
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(cuisine))
    return [restaurant_payload(row) for row in db.scalars(query)]


def track_order(db: Session, user: User, order_id: int) -> dict[str, object]:
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .options(selectinload(Order.events))
    )
    if order is None:
        raise LookupError("Order not found")
    return {
        "id": order.id,
        "total": order.total,
        "delivery_eta": order.delivery_eta,
        "status": order.status,
        "created_at": order.created_at,
        "items": order.items,
        "events": [
            {"status": event.status, "created_at": event.created_at}
            for event in order.events
        ],
    }


def cancel_order(db: Session, user: User, order_id: int) -> dict[str, object]:
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        raise LookupError("Order not found")
    if order.status not in {"PLACED", "ACCEPTED"}:
        raise ValueError(f"Orders in {order.status} status cannot be cancelled")
    order.status = "CANCELLED"
    db.add(OrderEvent(order_id=order.id, status="CANCELLED"))
    db.flush()
    return track_order(db, user, order_id)


def restaurant_payload(restaurant: Restaurant) -> dict[str, object]:
    return {
        "id": restaurant.id,
        "name": sanitize_dish_text(restaurant.name),
        "city": sanitize_dish_text(restaurant.city),
        "cuisine": sanitize_dish_text(restaurant.cuisine),
        "description": sanitize_description(restaurant.description),
        "lat": restaurant.lat,
        "lng": restaurant.lng,
        "rating": restaurant.rating,
        "open_hours": sanitize_dish_text(restaurant.open_hours),
        "is_open": restaurant.is_open,
        "price_band": restaurant.price_band,
    }


def cart_payload(cart: Cart) -> dict[str, object]:
    items: list[dict[str, object]] = []
    for item in cart.items:
        items.append(
            {
                "dish_id": item.dish.id,
                "name": sanitize_dish_text(item.dish.name),
                "restaurant_id": item.dish.restaurant.id,
                "restaurant_name": sanitize_dish_text(item.dish.restaurant.name),
                "quantity": item.quantity,
                "unit_price": item.dish.price,
                "line_total": item.quantity * item.dish.price,
            }
        )
    return {"items": items, "total": sum(int(item["line_total"]) for item in items)}


def menu_payload(db: Session, restaurant_id: str) -> dict[str, object]:
    restaurant = db.execute(
        select(Restaurant)
        .where(Restaurant.id == restaurant_id)
        .options(joinedload(Restaurant.dishes))
    ).unique().scalar_one_or_none()
    if restaurant is None:
        raise LookupError("Restaurant not found")
    dishes = sorted(restaurant.dishes, key=lambda dish: dish.id)
    return {
        "restaurant": restaurant_payload(restaurant),
        "dishes": [
            {
                "id": dish.id,
                "restaurant_id": dish.restaurant_id,
                "name": sanitize_dish_text(dish.name),
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": dish.allergens,
                "price": dish.price,
                "prep_minutes": dish.prep_minutes,
                "rating": dish.rating,
            }
            for dish in dishes
        ],
    }
