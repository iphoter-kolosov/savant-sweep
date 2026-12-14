"""Order model."""
from dataclasses import dataclass, field

SHIPPING_FEE = 5.0
VAT = 1.27


@dataclass
class Order:
    id: int
    owner_id: int
    items: list = field(default_factory=list)  # (sku, unit_price, qty)
    status: str = "pending"
    paid: float = 0.0

    def total(self):
        subtotal = sum(price * qty for _, price, qty in self.items)
        return round(subtotal * VAT, 2) + SHIPPING_FEE

    def mark_paid(self, amount):
        self.paid += amount
        self.status = "paid"
