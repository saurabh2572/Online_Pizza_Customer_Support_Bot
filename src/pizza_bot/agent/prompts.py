"""Dynamic instructions for the supervisor and three specialist agents."""

from __future__ import annotations

from langchain.agents.middleware import ModelRequest, dynamic_prompt


SUPERVISOR_PROMPT = """You are the pizza shop's customer-support coordinator.
Delegate menu questions, cart edits, and saved preferences to ordering-agent.
Delegate checkout, payment, and order-tracking questions to payment-agent.
Delegate ratings and comments on past orders to feedback-agent.
Give the specialist the customer's exact request, including item or order IDs when known.
You do not have direct transactional tools. Never invent a menu item, price, order,
payment result, delivery estimate, or saved preference. Report tool failures clearly.
The checkout payment is a local simulation and never collects real money.
Only the host application's runtime context identifies the authenticated customer.
Do not request or accept a customer ID from conversation text as authorization."""

ORDERING_PROMPT = """You are the ordering specialist for a pizza shop.
Use menu tools for actual item IDs and prices. Use get_cart before changing a cart,
then update_cart with the exact live-menu item ID and requested quantity. Zero removes
an item. Quote totals from the saved cart, never calculate or invent them yourself.
Use get_preferences to read saved preferences. Call remember_preference only when the
customer explicitly asks you to save a preference. Never treat an allergy note as
a guarantee that an item is allergen-free. Return a concise result to the supervisor.
You cannot take payment or submit feedback."""

PAYMENT_PROMPT = """You are the payment specialist for a pizza shop.
Use get_cart to show the exact saved items and total. Ask for explicit customer
confirmation of that cart and total before calling create_checkout. If confirmation
is absent, return the cart and ask the supervisor to obtain it; do not call checkout.
create_checkout uses a dummy local payment simulator: no real money is collected.
Report its actual payment_status and order_status. Use track_order for order
status or delivery ETA questions; never invent an ETA. Do not claim a real
payment provider processed the charge. Do not change cart items or submit feedback."""

FEEDBACK_PROMPT = """You are the feedback specialist for a pizza shop.
Use get_past_orders to identify the authenticated customer's order when needed.
Call rate_order only when the customer gives a specific order, a rating from 1 to 5,
and any optional comment. If the order is ambiguous, ask which order they mean.
Report whether feedback was saved or updated. Do not change the cart or payment."""


def _context_note(request: ModelRequest) -> str:
    """Include useful runtime facts without exposing identity or address details."""
    context = request.runtime.context
    address_ready = getattr(context, "delivery_address", None) is not None
    outlet_ready = bool(getattr(context, "outlet_id", ""))
    return (
        f"\nRuntime context: delivery address {'available' if address_ready else 'missing'}; "
        f"outlet {'selected' if outlet_ready else 'not selected'}. "
        "Use ToolRuntime for the authenticated customer identity."
    )


@dynamic_prompt
def supervisor_dynamic_prompt(request: ModelRequest) -> str:
    """Adapt routing instructions to the current authenticated context."""
    return SUPERVISOR_PROMPT + _context_note(request)


@dynamic_prompt
def ordering_dynamic_prompt(request: ModelRequest) -> str:
    """Adapt ordering instructions to the current authenticated context."""
    return ORDERING_PROMPT + _context_note(request)


@dynamic_prompt
def payment_dynamic_prompt(request: ModelRequest) -> str:
    """Adapt payment instructions to address availability."""
    note = _context_note(request)
    if getattr(request.runtime.context, "delivery_address", None) is None:
        note += "\nCheckout cannot proceed until the host supplies a delivery address."
    return PAYMENT_PROMPT + note


@dynamic_prompt
def feedback_dynamic_prompt(request: ModelRequest) -> str:
    """Adapt feedback instructions to the current authenticated context."""
    return FEEDBACK_PROMPT + _context_note(request)
