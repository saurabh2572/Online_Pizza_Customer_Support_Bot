"""Project entry point for the pizza customer-support agent.

Import ``build_main_agent`` and invoke the result with a trusted
``CustomerContext`` plus a stable ``thread_id``. For example::

    agent = build_main_agent()
    result = agent.invoke(
        {"messages": [{"role": "user", "content": "Show me the pizza menu"}]},
        context=CustomerContext(customer_id="...", mobile_e164="+91..."),
        config={"configurable": {"thread_id": "customer-conversation-id"}},
    )
"""

from src.pizza_bot.agent.main_agent import build_main_agent
from src.pizza_bot.agent.schemas import CustomerContext, DeliveryAddress

__all__ = ["build_main_agent", "CustomerContext", "DeliveryAddress"]
