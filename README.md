# Online_Pizza_Customer_Support_Bot

The supervisor delegates to three specialists:

- **Ordering:** menu lookup, cart changes, and saved preferences.
- **Payment:** cart review, order tracking, and a local dummy checkout. No real payment is collected. Checkout pauses for human approval.
- **Feedback:** past orders and ratings.

Set `GOOGLE_API_KEY` in `.env` or the process environment. The default model is
`google_genai:gemini-3.5-flash-lite`. Build the agent with
`src.pizza_bot.agent.main_agent.build_main_agent()`, then invoke it with a trusted
`CustomerContext` and a stable `thread_id`:

```python
from src.pizza_bot.agent.main_agent import build_main_agent
from src.pizza_bot.agent.schemas import CustomerContext

agent = build_main_agent()
result = agent.invoke(
    {"messages": [{"role": "user", "content": "Show me the pizza menu"}]},
    context=CustomerContext(customer_id="customer-uuid", mobile_e164="+919876543210"),
    config={"configurable": {"thread_id": "conversation-uuid"}},
)
```

The host application must authenticate the customer and supply their real context.
Cart checkout requires a saved customer record and delivery address. Use persistent
checkpointer and store implementations in a deployed service.
