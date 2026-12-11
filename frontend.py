"""Streamlit chat UI for the local Pizza Delivery Agent API."""

from __future__ import annotations

import os
import re

import requests
import streamlit as st

from src.pizza_bot.agent.payment_card import remove_card_from_message


API_URL = os.environ.get("PIZZA_BOT_API_URL", "http://127.0.0.1:8000").rstrip("/")
MOBILE_PATTERN = re.compile(r"^\+[1-9]\d{7,14}$")


def customer_payload() -> dict:
    """Validate the form and build the customer fields expected by FastAPI."""
    name = st.session_state.customer_name.strip()
    mobile = st.session_state.mobile_e164.strip()
    if not name:
        raise ValueError("Customer name is required.")
    if len(name) > 200:
        raise ValueError("Customer name must be at most 200 characters.")
    if not mobile:
        raise ValueError("Mobile number is required.")
    if not MOBILE_PATTERN.fullmatch(mobile):
        raise ValueError("Enter a mobile number with country code, such as +919876543210.")

    payload = {"customer_name": name, "mobile_e164": mobile}
    address = {
        "line1": st.session_state.address_line1.strip(),
        "city": st.session_state.address_city.strip(),
        "state": st.session_state.address_state.strip(),
        "postal_code": st.session_state.address_postal_code.strip(),
    }
    line2 = st.session_state.address_line2.strip()
    landmark = st.session_state.address_landmark.strip()
    if any(address.values()) or line2 or landmark:
        if not all(address.values()):
            raise ValueError("For an address, enter street address, city, state, and postal code.")
        if line2:
            address["line2"] = line2
        if landmark:
            address["landmark"] = landmark
        payload["address"] = address
    return payload


def post(path: str, payload: dict) -> dict:
    try:
        response = requests.post(f"{API_URL}{path}", json=payload, timeout=120)
        response.raise_for_status()
        return response.json()
    except requests.ConnectionError as exc:
        raise RuntimeError("Could not reach the backend. Start it with `uv run uvicorn main:app --reload`.") from exc
    except requests.Timeout as exc:
        raise RuntimeError("The backend did not respond in time. Please try again.") from exc
    except requests.HTTPError as exc:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        if isinstance(detail, list):
            detail = "; ".join(str(item.get("msg", item)) for item in detail)
        raise RuntimeError(f"Backend error ({response.status_code}): {detail}") from exc
    except ValueError as exc:
        raise RuntimeError("The backend returned an invalid response.") from exc


def save_response(data: dict) -> None:
    st.session_state.customer_id = data["customer_id"]
    st.session_state.thread_id = data["thread_id"]
    st.session_state.approval_actions = data.get("approval_actions", []) if data.get("approval_required") else []
    st.session_state.token_usage = data.get("token_usage")
    if data.get("message"):
        st.session_state.messages.append({"role": "assistant", "content": data["message"]})


st.set_page_config(page_title="Pizza Support", page_icon="🍕")
st.title("🍕 Pizza Support")

for key, default in {
    "customer_id": None,
    "thread_id": None,
    "customer_identity": None,
    "messages": [],
    "approval_actions": [],
    "token_usage": None,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default

with st.sidebar:
    st.header("Your details")
    st.text_input("Customer name *", key="customer_name", max_chars=200)
    st.text_input("Mobile number *", key="mobile_e164", placeholder="+919876543210")
    st.caption("Include the country code, beginning with +.")
    with st.expander("Delivery address (optional)"):
        st.text_input("Street address", key="address_line1")
        st.text_input("Address line 2", key="address_line2")
        st.text_input("City", key="address_city")
        st.text_input("State", key="address_state")
        st.text_input("Postal code", key="address_postal_code")
        st.text_input("Landmark", key="address_landmark")
        st.caption("An address is needed for cart updates and checkout. Complete all four main fields when adding one.")
    if st.button("New conversation"):
        st.session_state.customer_id = None
        st.session_state.thread_id = None
        st.session_state.customer_identity = None
        st.session_state.messages = []
        st.session_state.approval_actions = []
        st.session_state.token_usage = None
        st.rerun()

    if usage := st.session_state.token_usage:
        st.subheader("Token usage (last request)")
        st.write(
            f"Input: {usage['input_tokens']:,} · "
            f"Output: {usage['output_tokens']:,} · "
            f"Total: {usage['total_tokens']:,}"
        )

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.write(message["content"])

if st.session_state.approval_actions:
    st.subheader("Approval required")
    for action in st.session_state.approval_actions:
        st.write(f"**{action['name'].replace('_', ' ').title()}**")
        if action.get("args"):
            st.json(action["args"])
        if cart := action.get("cart"):
            for item in cart.get("items", []):
                st.write(f"{item.get('name', item.get('item_id', 'Item'))} × {item.get('quantity', 0)}")
            if cart.get("total_paise") is not None:
                st.write(f"Total: ₹{cart['total_paise'] / 100:.2f}")
            st.caption("Payment is simulated; no real money is collected.")
    approve_col, reject_col = st.columns(2)
    decision = None
    if approve_col.button("Approve", type="primary"):
        decision = True
    if reject_col.button("Reject"):
        decision = False
    if decision is not None:
        try:
            payload = customer_payload()
            payload.update({
                "customer_id": st.session_state.customer_id,
                "thread_id": st.session_state.thread_id,
                "approve": decision,
            })
            with st.spinner("Processing your decision..."):
                save_response(post("/chat/decision", payload))
            st.rerun()
        except (ValueError, RuntimeError) as exc:
            st.error(str(exc))

message = st.chat_input("Type your message", disabled=bool(st.session_state.approval_actions))
if message is not None:
    try:
        payload = customer_payload()
        identity = (payload["customer_name"], payload["mobile_e164"])
        if st.session_state.customer_identity != identity:
            st.session_state.customer_id = None
            st.session_state.thread_id = None
            st.session_state.messages = []
            st.session_state.token_usage = None
        payload["message"] = message
        if st.session_state.customer_id:
            payload["customer_id"] = st.session_state.customer_id
            payload["thread_id"] = st.session_state.thread_id
        with st.spinner("Getting a reply..."):
            data = post("/chat", payload)
        st.session_state.customer_identity = identity
        display_message, _ = remove_card_from_message(message)
        st.session_state.messages.append({"role": "user", "content": display_message})
        save_response(data)
        st.rerun()
    except (ValueError, RuntimeError) as exc:
        st.error(str(exc))
