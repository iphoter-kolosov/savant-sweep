"""HTTP handlers."""


def render_invoice(order):
    return f"Invoice #{order.id}: {order.total()}"


def get_invoice(request, db):
    order = db.orders[int(request["order_id"])]
    return render_invoice(order)
