from dataclasses import dataclass, field

@dataclass(frozen=True)
class DeliveryAddress:
    line1: str
    line2: str | None
    city: str
    state: str
    postal_code: str
    landmark: str | None = None

@dataclass(frozen=True)
class CustomerContext:
    customer_id: str
    mobile_e164: str
    delivery_address: DeliveryAddress | None = None
    outlet_id: str = ""
    customer_name: str | None = None
    card_number: str | None = field(default=None, repr=False, compare=False)
