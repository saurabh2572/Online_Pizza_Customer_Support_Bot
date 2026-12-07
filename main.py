"""The main LangChain agent for a pizza ordering and delivery assistant.

The supplied PDF is a reference menu. Real transactions require an authenticated
CommerceGateway implementation; the default gateway explicitly refuses them.
"""

from dataclasses import dataclass
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware, SummarizationMiddleware
from langchain.tools import ToolRuntime, tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import Field

from .commerce import CommerceGateway, UnconfiguredCommerceGateway
from .menu import get_section, search_menu
from .settings import load_main_prompt, load_settings


@dataclass(frozen=True)
class CustomerContext:
    """Trusted identity supplied by the host application, never by the model."""

    customer_id: str
    outlet_id: str = ""


def build_main_agent(
    model,
    *,
    gateway: CommerceGateway | None = None,
    checkpointer=None,
    store=None,
    summarize_after_messages: int | None = None,
):
    """Build the main agent; invoke with CustomerContext and a thread_id.

    The default in-memory checkpointer and store are for local development.
    Supply database-backed versions in a deployed service.
    """

    commerce = gateway if gateway is not None else UnconfiguredCommerceGateway()
    memory = store if store is not None else InMemoryStore()
    settings = load_settings()
    trigger_messages = (
        summarize_after_messages
        if summarize_after_messages is not None
        else settings.summarization.trigger_messages
    )

    @tool
    def get_reference_menu(
        section: Literal[
            "vegetarian_pizzas", "non_vegetarian_pizzas", "pizza_mania",
            "specialty_crusts", "sides", "desserts_drinks_combos",
        ],
    ) -> dict:
        """Read a section of the supplied PDF reference menu and indicative prices."""
        return get_section(section)

    @tool
    def search_reference_menu(query: str) -> dict:
        """Find a pizza, ingredient, side, dessert or combo in the reference PDF."""
        return search_menu(query)

    @tool
    def get_live_menu(runtime: ToolRuntime[CustomerContext]) -> dict:
        """Get current outlet inventory, item IDs, variants and prices for ordering."""
        return commerce.get_live_menu(runtime.context.customer_id, runtime.context.outlet_id)

    @tool
    def get_live_offers(runtime: ToolRuntime[CustomerContext]) -> dict:
        """Get currently valid outlet offers and combo eligibility."""
        return commerce.get_offers(runtime.context.customer_id, runtime.context.outlet_id)

    @tool
    def get_cart(runtime: ToolRuntime[CustomerContext]) -> dict:
        """Read the customer's live cart and backend-calculated total."""
        return commerce.get_cart(runtime.context.customer_id)

    @tool
    def update_cart(
        item_id: str,
        quantity: int = Field(ge=0, le=20),
        runtime: ToolRuntime[CustomerContext] = None,
    ) -> dict:
        """Set quantity for an exact live-menu item ID; zero removes the item."""
        return commerce.update_cart(runtime.context.customer_id, item_id, quantity)

    @tool
    def create_checkout(runtime: ToolRuntime[CustomerContext]) -> dict:
        """Create a secure payment handoff for the customer-confirmed live cart."""
        return commerce.create_checkout(runtime.context.customer_id)

    @tool
    def track_order(order_id: str, runtime: ToolRuntime[CustomerContext]) -> dict:
        """Get the current delivery status and ETA for the customer's order."""
        return commerce.track_order(runtime.context.customer_id, order_id)

    @tool
    def get_past_orders(runtime: ToolRuntime[CustomerContext]) -> dict:
        """Get the authenticated customer's past orders and items."""
        return commerce.get_past_orders(runtime.context.customer_id)

    @tool
    def rate_order(
        order_id: str,
        rating: int = Field(ge=1, le=5),
        comment: str = "",
        runtime: ToolRuntime[CustomerContext] = None,
    ) -> dict:
        """Submit a one-to-five-star rating for the customer's own order."""
        return commerce.rate_order(runtime.context.customer_id, order_id, rating, comment)

    @tool
    def get_preferences(runtime: ToolRuntime[CustomerContext]) -> dict:
        """Read preferences explicitly saved for the authenticated customer."""
        item = runtime.store.get(("customer_preferences", runtime.context.customer_id), "profile")
        return item.value if item else {}

    @tool
    def remember_preference(
        key: Literal["diet", "spice_level", "favorite_pizza", "crust", "allergy_note"],
        value: str,
        runtime: ToolRuntime[CustomerContext],
    ) -> dict:
        """Save an explicitly requested pizza preference across conversations."""
        if not value.strip() or len(value) > 200:
            return {"saved": False, "message": "Preference must be 1 to 200 characters."}
        namespace = ("customer_preferences", runtime.context.customer_id)
        current = runtime.store.get(namespace, "profile")
        profile = dict(current.value) if current else {}
        profile[key] = value.strip()
        runtime.store.put(namespace, "profile", profile)
        return {"saved": True, "preferences": profile}

    tools = [
        get_reference_menu, search_reference_menu, get_live_menu,
        get_live_offers, get_cart, update_cart, create_checkout,
        track_order, get_past_orders, rate_order, get_preferences,
        remember_preference,
    ]
    middleware = [
        SummarizationMiddleware(
            model=model,
            trigger=("messages", trigger_messages),
            keep=("messages", settings.summarization.keep_messages),
        ),
        HumanInTheLoopMiddleware(
            interrupt_on={
                "create_checkout": {"allowed_decisions": ["approve", "reject"]},
                "remember_preference": {"allowed_decisions": ["approve", "reject"]},
            }
        ),
    ]
    return create_agent(
        model=model,
        tools=tools,
        system_prompt=load_main_prompt(),
        middleware=middleware,
        context_schema=CustomerContext,
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver(),
        store=memory,
        name="pizza_main_agent",
    )
