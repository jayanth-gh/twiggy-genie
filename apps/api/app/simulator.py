from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Order, OrderEvent, User

ORDER_STATUSES = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)


def advance_order(db: Session, user: User, order_id: int) -> Order:
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        raise LookupError("Order not found")
    current_index = ORDER_STATUSES.index(order.status)
    if current_index == len(ORDER_STATUSES) - 1:
        raise ValueError("Order is already delivered")
    order.status = ORDER_STATUSES[current_index + 1]
    db.add(OrderEvent(order_id=order.id, status=order.status))
    db.flush()
    return order
