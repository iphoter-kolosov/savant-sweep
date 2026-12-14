"""Payment provider callbacks."""
from .orders import Order


def send_receipt(order: Order) -> None:
    print(f"receipt for order {order.id}")


def handle_payment_webhook(event, db):
    order = db.orders[event["order_id"]]
    order.mark_paid(event["amount"])
    send_receipt(order)
    return {"ok": True}
