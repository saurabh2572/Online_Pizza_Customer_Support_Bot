"""Run the Pizza Delivery Agent in a local terminal.

Example:
    python run_agent.py --customer-id UUID --mobile +919876543210

This is a local development runner. The host must supply an authenticated
customer ID and mobile number for real customer data.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
import os
import re
import sqlite3
from uuid import UUID, uuid4

from langgraph.types import Command

from src.pizza_bot.agent.schemas import CustomerContext, DeliveryAddress
from src.pizza_bot.agent.payment_card import remove_card_from_message
from src.pizza_bot.tools.cart import get_cart_from_db
from src.pizza_bot.tools.menu import DEFAULT_DB


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chat with the Pizza Delivery Agent")
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--customer-id", help="Customer UUID (existing or new)")
    identity.add_argument(
        "--create-local-customer",
        metavar="NAME",
        help="Use a new UUID and this name; save the customer on the first cart update",
    )
    parser.add_argument("--customer-name", help="Name required when --customer-id is new")
    parser.add_argument("--mobile", required=True, help="Customer E.164 mobile number")
    parser.add_argument("--thread-id", default=None, help="Conversation ID (random if omitted)")
    parser.add_argument("--outlet-id", default="", help="Selected outlet ID")
    parser.add_argument("--address-line1", help="Delivery street address")
    parser.add_argument("--address-line2", default=None)
    parser.add_argument("--city")
    parser.add_argument("--state")
    parser.add_argument("--postal-code")
    parser.add_argument("--landmark", default=None)
    parser.add_argument("--message", help="Send one message and exit; omit for interactive chat")
    args = parser.parse_args(argv)
    address_fields = (args.address_line1, args.city, args.state, args.postal_code)
    if any(address_fields) and not all(address_fields):
        parser.error("--address-line1, --city, --state and --postal-code must be given together")
    return args


def customer_context(
    args: argparse.Namespace, customer_id: str | None = None, customer_name: str | None = None
) -> CustomerContext:
    address = None
    if args.address_line1:
        address = DeliveryAddress(
            line1=args.address_line1,
            line2=args.address_line2,
            city=args.city,
            state=args.state,
            postal_code=args.postal_code,
            landmark=args.landmark,
        )
    return CustomerContext(
        customer_id=customer_id or args.customer_id,
        mobile_e164=args.mobile,
        delivery_address=address,
        outlet_id=args.outlet_id,
        customer_name=customer_name,
    )


def prepare_customer(args: argparse.Namespace) -> CustomerContext:
    """Check identity and carry new-customer details to the cart tool."""
    if not re.fullmatch(r"\+[1-9]\d{7,14}", args.mobile):
        raise ValueError("--mobile must be an E.164 number such as +919876543210.")
    if not DEFAULT_DB.is_file():
        raise ValueError(f"Local database not found: {DEFAULT_DB}")
    supplied_name = args.customer_name or args.create_local_customer or ""
    supplied_name = supplied_name.strip()
    if supplied_name and len(supplied_name) > 200:
        raise ValueError("Customer name must be at most 200 characters.")
    customer_id = str(uuid4()) if args.create_local_customer is not None else args.customer_id
    try:
        if str(UUID(customer_id)) != customer_id:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError("--customer-id must be a UUID.") from None
    try:
        with closing(sqlite3.connect(DEFAULT_DB.as_uri() + "?mode=ro", uri=True)) as connection:
            row = connection.execute(
                "SELECT customer_name, mobile_e164 FROM customers WHERE id = ?",
                (customer_id,),
            ).fetchone()
            if row is not None and row[1] != args.mobile:
                raise ValueError("Customer ID and mobile number do not match.")
            if row is None:
                existing = connection.execute(
                    "SELECT 1 FROM customers WHERE mobile_e164 = ?", (args.mobile,)
                ).fetchone()
                if existing:
                    raise ValueError("Mobile number belongs to another customer ID.")
            name = (row[0] or "").strip() if row else supplied_name
            if not name:
                raise ValueError("New customer needs --customer-name or --create-local-customer NAME.")
    except sqlite3.Error as exc:
        raise ValueError(f"Could not prepare local customer: {exc}") from exc
    if row is None:
        print(f"New local customer ID: {customer_id}. The customer row will be saved with the first cart item.")
    return customer_context(args, customer_id, name)


def _response_text(content) -> str:
    """Print Gemini text blocks without signatures or other metadata."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [block.get("text", "") for block in content
                 if isinstance(block, dict) and block.get("type") == "text"]
        return "\n".join(part for part in parts if part)
    return str(content)


def _show_cart(customer_id: str, output: Callable[[str], None]) -> bool:
    cart = get_cart_from_db(customer_id)
    if not cart.get("found") or not cart.get("items"):
        output("No payable cart draft is available. Checkout will be rejected.")
        return False
    output("Current cart:")
    for item in cart["items"]:
        name = item.get("name", item.get("item_id", "Item"))
        quantity = item.get("quantity", 0)
        line_paise = item.get("line_total_paise", 0)
        output(f"  {name} x {quantity}: ₹{line_paise / 100:.2f}")
    output(f"Total: ₹{cart['total_paise'] / 100:.2f}")
    output("Payment is simulated; no real money is collected.")
    return True


def _review_interrupt(
    interrupt,
    context: CustomerContext,
    input_fn: Callable[[str], str],
    output: Callable[[str], None],
) -> dict:
    requests = interrupt.value.get("action_requests", [])
    if not requests:
        raise RuntimeError("Approval interrupt has no action requests.")
    decisions = []
    for action in requests:
        name = action["name"]
        output(f"Approval requested: {name} {action.get('args', {})}")
        can_approve = name != "create_checkout" or _show_cart(context.customer_id, output)
        answer = input_fn("Approve? [y/N] ").strip().casefold() if can_approve else "n"
        if answer in {"y", "yes"}:
            decisions.append({"type": "approve"})
        else:
            decisions.append({"type": "reject", "message": "Customer declined approval."})
    return {"decisions": decisions}


def send_message(
    agent,
    context: CustomerContext,
    config: dict,
    message: str,
    *,
    input_fn: Callable[[str], str] = input,
    output: Callable[[str], None] = print,
) -> dict:
    """Send a turn and resolve any approval interrupts in the same thread."""
    safe_message, card_number = remove_card_from_message(message)
    if card_number is not None:
        context = replace(context, card_number=card_number)
    result = agent.invoke(
        {"messages": [{"role": "user", "content": safe_message}]},
        context=context,
        config=config,
    )
    while interrupts := result.get("__interrupt__", ()):
        reviews = {
            interrupt.id: _review_interrupt(interrupt, context, input_fn, output)
            for interrupt in interrupts
        }
        resume = next(iter(reviews.values())) if len(reviews) == 1 else reviews
        result = agent.invoke(Command(resume=resume), context=context, config=config)
    response = _response_text(result["messages"][-1].content)
    output(f"Agent> {response}")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        context = prepare_customer(args)
    except ValueError as exc:
        print(f"Setup error: {exc}")
        return 2
    thread_id = args.thread_id or str(uuid4())
    config = {
        "configurable": {"thread_id": thread_id},
        "run_name": "pizza_delivery_agent",
        "tags": ["pizza-delivery", "local-cli"],
        "metadata": {"thread_id": thread_id},
    }

    # Import after parsing so --help works without initializing the model.
    from src.pizza_bot.agent.main_agent import pizza_delivery_agent

    if os.environ.get("LANGSMITH_TRACING", "").casefold() == "true":
        print(f"LangSmith tracing enabled for project: {os.environ['LANGSMITH_PROJECT']}")

    if args.message:
        send_message(pizza_delivery_agent, context, config, args.message)
        return 0

    print(f"Pizza Delivery Agent ready. Thread: {thread_id}. Type /quit to exit.")
    if context.delivery_address is None:
        print("Cart and checkout need a delivery address. Restart with --address-line1, "
              "--city, --state and --postal-code to use them.")
    while True:
        try:
            message = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            return 0
        if message.casefold() in {"/quit", "/exit"}:
            print("Goodbye.")
            return 0
        if not message:
            continue
        try:
            safe_message, card_number = remove_card_from_message(message)
            if card_number is not None:
                context = replace(context, card_number=card_number)
            result = send_message(pizza_delivery_agent, context, config, safe_message)
            if any(getattr(item, "name", None) == "create_checkout"
                   for item in result.get("messages", [])):
                context = replace(context, card_number=None)
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            return 0
        except Exception as exc:
            print(f"Agent error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
