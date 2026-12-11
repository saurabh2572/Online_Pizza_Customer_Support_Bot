"""Local FastAPI backend for the Pizza Delivery Agent.

Run with ``uvicorn main:app --reload``. Add real authentication before
exposing customer data publicly.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import sqlite3
from threading import Lock
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langgraph.types import Command
from pydantic import BaseModel, Field, StringConstraints, field_validator

from src.pizza_bot.agent.schemas import CustomerContext, DeliveryAddress
from src.pizza_bot.agent.payment_card import remove_card_from_message
from src.pizza_bot.tools.cart import get_cart_from_db
from src.pizza_bot.tools.menu import DEFAULT_DB


NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Mobile = Annotated[str, StringConstraints(pattern=r"^\+[1-9]\d{7,14}$")]


class Address(BaseModel):
    line1: NonEmpty
    city: NonEmpty
    state: NonEmpty
    postal_code: NonEmpty
    line2: str | None = None
    landmark: str | None = None


class CustomerRequest(BaseModel):
    customer_name: Annotated[NonEmpty, Field(max_length=200)]
    mobile_e164: Mobile
    address: Address | None = None
    customer_id: UUID | None = None
    thread_id: UUID | None = None


class ChatRequest(CustomerRequest):
    message: NonEmpty


class DecisionRequest(CustomerRequest):
    approve: bool

    @field_validator("thread_id")
    @classmethod
    def require_thread_id(cls, value: UUID | None) -> UUID:
        if value is None:
            raise ValueError("thread_id is required to resume approval")
        return value


app = FastAPI(title="Pizza Delivery Agent API")
_thread_customers: dict[str, str] = {}
_thread_cards: dict[str, str] = {}
_approval_totals: dict[str, int] = {}
_thread_lock = Lock()


def _agent():
    # Viewing OpenAPI should not initialize the model or require its API key.
    from src.pizza_bot.agent.main_agent import pizza_delivery_agent

    return pizza_delivery_agent


def _context(request: CustomerRequest) -> CustomerContext:
    if not DEFAULT_DB.is_file():
        raise HTTPException(503, "Ordering database is unavailable.")
    try:
        with closing(sqlite3.connect(DEFAULT_DB.as_uri() + "?mode=ro", uri=True)) as connection:
            row = connection.execute(
                "SELECT id FROM customers WHERE mobile_e164 = ?",
                (request.mobile_e164,),
            ).fetchone()
    except sqlite3.Error as exc:
        raise HTTPException(503, "Could not read customer records.") from exc
    if row is not None:
        customer_id = row[0]
        if request.customer_id is not None and str(request.customer_id) != customer_id:
            raise HTTPException(409, "Customer ID does not match the mobile number.")
    else:
        customer_id = str(request.customer_id or uuid4())
    address = DeliveryAddress(**request.address.model_dump()) if request.address else None
    return CustomerContext(
        customer_id=customer_id,
        mobile_e164=request.mobile_e164,
        customer_name=request.customer_name,
        delivery_address=address,
    )


def _config(thread_id: str) -> dict:
    return {
        "configurable": {"thread_id": thread_id},
        "run_name": "pizza_delivery_agent",
        "tags": ["pizza-delivery", "fastapi"],
        "metadata": {"thread_id": thread_id},
    }


def _check_thread(thread_id: str, customer_id: str) -> None:
    """Keep one in-memory conversation bound to its initial customer."""
    with _thread_lock:
        previous = _thread_customers.setdefault(thread_id, customer_id)
        if previous != customer_id:
            raise HTTPException(409, "Conversation belongs to another customer ID.")


def _interrupts(result: dict) -> list:
    return list(result.get("__interrupt__", ()))


def _response(result: dict, customer_id: str, thread_id: str,
              token_usage: dict | None = None) -> dict:
    from run_agent import _response_text

    interrupts = _interrupts(result)
    actions = [
        {"name": action["name"], "args": action.get("args", {})}
        for interrupt in interrupts
        for action in interrupt.value.get("action_requests", [])
    ]
    for action in actions:
        if action["name"] == "create_checkout":
            cart = get_cart_from_db(customer_id)
            action["cart"] = {
                "items": cart.get("items", []),
                "total_paise": cart.get("total_paise"),
            }
            if cart.get("found") and cart.get("items"):
                with _thread_lock:
                    _approval_totals[thread_id] = cart["total_paise"]
    messages = result.get("messages", [])
    return {
        "customer_id": customer_id,
        "thread_id": thread_id,
        "message": _response_text(messages[-1].content) if messages and not interrupts else None,
        "approval_required": bool(interrupts),
        "approval_actions": actions,
        "token_usage": token_usage,
    }


def _token_usage(callback: UsageMetadataCallbackHandler) -> dict | None:
    """Sum reported model usage across supervisor and specialist calls."""
    by_model = callback.usage_metadata
    if not by_model:
        return None
    return {
        key: sum(counts.get(key, 0) for counts in by_model.values())
        for key in ("input_tokens", "output_tokens", "total_tokens")
    }


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/chat")
def chat(request: ChatRequest) -> dict:
    """Send a turn. Reuse returned IDs for the next turn or approval."""
    context = _context(request)
    thread_id = str(request.thread_id or uuid4())
    _check_thread(thread_id, context.customer_id)
    safe_message, card_number = remove_card_from_message(request.message)
    with _thread_lock:
        if card_number is not None:
            _thread_cards[thread_id] = card_number
        context = replace(context, card_number=_thread_cards.get(thread_id))
    usage_callback = UsageMetadataCallbackHandler()
    config = _config(thread_id)
    config["callbacks"] = [usage_callback]
    result = _agent().invoke(
        {"messages": [{"role": "user", "content": safe_message}]},
        context=context,
        config=config,
    )
    return _response(result, context.customer_id, thread_id, _token_usage(usage_callback))


@app.post("/chat/decision")
def decide(request: DecisionRequest) -> dict:
    """Approve or reject pending actions; checkout requires a nonempty cart."""
    context = _context(request)
    thread_id = str(request.thread_id)
    with _thread_lock:
        if _thread_customers.get(thread_id) != context.customer_id:
            raise HTTPException(409, "Conversation does not belong to this customer ID.")
        context = replace(context, card_number=_thread_cards.get(thread_id))
    agent = _agent()
    config = _config(thread_id)
    usage_callback = UsageMetadataCallbackHandler()
    config["callbacks"] = [usage_callback]
    state = agent.get_state(config)
    interrupts = [interrupt for task in state.tasks for interrupt in task.interrupts]
    if not interrupts:
        raise HTTPException(409, "No approval is pending for this thread.")
    actions = [
        action for interrupt in interrupts
        for action in interrupt.value.get("action_requests", [])
    ]
    if request.approve and any(action["name"] == "create_checkout" for action in actions):
        if not context.card_number:
            raise HTTPException(409, "Card number is no longer available in this session.")
        cart = get_cart_from_db(context.customer_id)
        if not cart.get("found") or not cart.get("items"):
            raise HTTPException(409, "A nonempty cart is required before checkout.")
        with _thread_lock:
            approved_total = _approval_totals.get(thread_id)
        if approved_total is None or cart["total_paise"] != approved_total:
            raise HTTPException(409, "Cart total changed; request checkout again.")
    decision = {"type": "approve"} if request.approve else {
        "type": "reject", "message": "Customer declined approval."
    }
    reviews = {
        interrupt.id: {"decisions": [decision for _ in interrupt.value.get("action_requests", [])]}
        for interrupt in interrupts
    }
    resume = next(iter(reviews.values())) if len(reviews) == 1 else reviews
    result = agent.invoke(Command(resume=resume), context=context, config=config)
    if any(action["name"] == "create_checkout" for action in actions):
        with _thread_lock:
            _thread_cards.pop(thread_id, None)
            _approval_totals.pop(thread_id, None)
    return _response(result, context.customer_id, thread_id, _token_usage(usage_callback))
