import json
import time
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal, get_db
from app.dependencies import get_current_user
from app.models import Order, User
from app.schemas import (
    CartItemRequest,
    CartQuantityRequest,
    ConfirmOrderRequest,
    PreviewOrderRequest,
)
from app.services.commerce import (
    add_to_cart,
    cancel_order,
    cart_payload,
    confirm_order,
    get_or_create_cart,
    list_user_orders,
    menu_payload,
    preview_order,
    remove_from_cart,
    search_restaurants,
    set_cart_quantity,
    track_order,
)
from app.simulator import advance_order

router = APIRouter(prefix="/api", tags=["commerce"])


def _translate_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=409, detail=str(exc))
    raise exc


@router.get("/restaurants")
def list_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    return search_restaurants(db, city, cuisine, limit)


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(
    restaurant_id: str,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return menu_payload(db, restaurant_id)
    except LookupError as exc:
        raise _translate_error(exc) from exc


@router.get("/cart")
def get_cart(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    cart = get_or_create_cart(db, user)
    db.commit()
    return cart_payload(cart)


@router.post("/cart/items")
def add_cart_item(
    payload: CartItemRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        cart = add_to_cart(db, user, payload.dish_id, payload.quantity)
        db.commit()
        return cart_payload(cart)
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc


@router.delete("/cart/items/{dish_id}")
def delete_cart_item(
    dish_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        cart = remove_from_cart(db, user, dish_id)
        db.commit()
        return cart_payload(cart)
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc


@router.patch("/cart/items/{dish_id}")
def update_cart_item_quantity(
    dish_id: str,
    payload: CartQuantityRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        cart = set_cart_quantity(db, user, dish_id, payload.quantity)
        db.commit()
        return cart_payload(cart)
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc


@router.post("/orders/preview")
def order_preview(
    payload: PreviewOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        result = preview_order(
            db,
            user,
            payload.destination_latitude,
            payload.destination_longitude,
        )
        db.commit()
        return result
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc


@router.post("/orders/confirm")
def order_confirm(
    payload: ConfirmOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        order = confirm_order(
            db,
            user,
            payload.confirmation_id,
            payload.confirm_high_value,
        )
        db.commit()
        return {
            "id": order.id,
            "total": order.total,
            "delivery_eta": order.delivery_eta,
            "status": order.status,
            "items": order.items,
        }
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc


@router.get("/orders")
def get_orders(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    return [
        {
            "id": order.id,
            "total": order.total,
            "delivery_eta": order.delivery_eta,
            "status": order.status,
            "items": order.items,
        }
        for order in list_user_orders(db, user)
    ]


@router.get("/orders/{order_id}/track")
def track_order_status(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return track_order(db, user, order_id)
    except LookupError as exc:
        raise _translate_error(exc) from exc


@router.get("/orders/{order_id}/stream")
def stream_order_status(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    owned_order = db.scalar(
        select(Order.id).where(Order.id == order_id, Order.user_id == user.id)
    )
    if owned_order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    user_id = user.id

    def snapshot() -> dict[str, object]:
        with SessionLocal.begin() as session:
            stream_user = session.get(User, user_id)
            if stream_user is None:
                raise LookupError("User not found")
            data = track_order(session, stream_user, order_id)
            latest = data["events"][-1] if data["events"] else {}
            return {
                "id": data["id"],
                "status": data["status"],
                "created_at": latest.get("created_at", data["created_at"]),
                "delivery_eta": data["delivery_eta"],
            }

    def stream() -> Iterator[str]:
        try:
            current = snapshot()
            while True:
                yield (
                    "event: order_status\n"
                    f"data: {json.dumps(current, default=str)}\n\n"
                )
                if current["status"] in {"DELIVERED", "CANCELLED"}:
                    break
                time.sleep(settings.order_simulator_interval_seconds)
                try:
                    with SessionLocal.begin() as session:
                        stream_user = session.get(User, user_id)
                        if stream_user is None:
                            raise LookupError("User not found")
                        advance_order(session, stream_user, order_id)
                except ValueError:
                    # Another tracker may have advanced or cancelled this order.
                    pass
                current = snapshot()
        except LookupError:
            yield "event: error\ndata: {\"message\":\"Order not found\"}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/orders/{order_id}/cancel")
def cancel_order_route(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        result = cancel_order(db, user, order_id)
        db.commit()
        return result
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc


@router.post("/orders/{order_id}/advance")
def advance_order_status(
    order_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        order = advance_order(db, user, order_id)
        db.commit()
        return {"id": order.id, "status": order.status}
    except (LookupError, ValueError) as exc:
        db.rollback()
        raise _translate_error(exc) from exc
