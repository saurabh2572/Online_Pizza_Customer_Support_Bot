# Online_Pizza_Customer_Support_Bot

The supervisor delegates to three specialists:

- **Ordering:** menu lookup, cart changes, and saved preferences.
- **Payment:** cart review, card collection, order tracking, and a local dummy checkout. No real payment is collected. Checkout pauses for customer approval.
- **Feedback:** past orders and ratings.

Set `GOOGLE_API_KEY` in `.env` or the process environment. The default model is
`google_genai:gemini-3.5-flash-lite`. Build the agent with
`src.pizza_bot.agent.main_agent.build_pizza_delivery_agent()`, then invoke it with a trusted
`CustomerContext` and a stable `thread_id`:

The ready-to-use compiled graph is also exported as `pizza_delivery_agent` from
`src.pizza_bot.agent.main_agent`.

```python
from src.pizza_bot.agent.main_agent import build_pizza_delivery_agent
from src.pizza_bot.agent.schemas import CustomerContext

agent = build_pizza_delivery_agent()
result = agent.invoke(
    {"messages": [{"role": "user", "content": "Show me the pizza menu"}]},
    context=CustomerContext(customer_id="customer-uuid", mobile_e164="+919876543210"),
    config={"configurable": {"thread_id": "conversation-uuid"}},
)
```

The host application must authenticate the customer and supply their real context.
Cart checkout requires a saved customer record and delivery address. Use persistent
checkpointer and store implementations in a deployed service.
The payment specialist uses LangChain's credit-card PII middleware and
`HumanInTheLoopMiddleware`. The host removes a supplied card number from the
message before invoking the agent and passes it through `CustomerContext` for
the current session. `create_checkout` reads it from `ToolRuntime.context`.
The card is never written to SQLite, the agent message history, or a checkpoint.

## Run locally

From the project folder in PowerShell, start a local test chat with a delivery
address:

```powershell
.\.venv\Scripts\python.exe run_agent.py --create-local-customer "Your Name" --mobile +919876543210 --address-line1 "12 Main Street" --city "Delhi" --state "Delhi" --postal-code "110001"
```

The runner prints a new UUID. The customer row is created automatically when
the first item is successfully added to the cart, in the same transaction as
the cart draft. On later runs, use the UUID with `--customer-id` instead of
`--create-local-customer`. With a new UUID, supply `--customer-name` as well.
Use `--message "Show me the menu"` for one request and exit. The runner shows
the saved cart, asks for a card, and asks for approval before simulated checkout. Type `/quit`
to end an interactive session. This local runner is for development, not
account authentication.

## LangSmith tracing

The agent loads tracing settings from the project `.env` before building the
supervisor. The existing `LANGCHAIN_TRACING_V2`, `LANGCHAIN_API_KEY`,
`LANGCHAIN_PROJECT`, and `LANGCHAIN_ENDPOINT` names are mapped to their
`LANGSMITH_*` equivalents. Explicit `LANGSMITH_*` values take precedence.
Tracing covers the supervisor, delegated subagents, model calls, and tools.
Each terminal conversation uses one `thread_id` in LangSmith metadata so its
turns can be viewed together. Traces include conversation and tool data.

## FastAPI backend

Install dependencies and start the local API:

```powershell
uv sync
uv run uvicorn main:app --reload
```

Open `http://127.0.0.1:8000/docs` for the interactive API. `POST /chat` requires
`customer_name`, `mobile_e164`, and `message`. The `address` object is optional;
if included, it needs `line1`, `city`, `state`, and `postal_code`. Save the
returned `customer_id` and `thread_id` and send both with later messages.
The address can be supplied on a later request, but cart updates and checkout
require a complete address. If the agent requests approval, show the returned
`approval_actions` to the customer; checkout approval includes the cart items
and total. Then call `POST /chat/decision` with the
same customer details and IDs plus `approve: true` or `false`. Payment is simulated.
The card is held only in this API process for the conversation and cleared after
the checkout decision. A process restart requires the customer to supply it again.

This local API does not authenticate callers. Add authentication and a persistent
checkpointer before deploying it or exposing customer orders.

## Streamlit frontend

Start the backend as above, then in another PowerShell terminal run:

```powershell
uv run streamlit run frontend.py
```

Enter a customer name and mobile number with country code, then type a message.
The delivery address is optional initially, but all four main address fields are
required if you add one. The UI keeps the conversation IDs between messages and
shows approval requests from the backend. Set `PIZZA_BOT_API_URL` to use a backend
other than `http://127.0.0.1:8000`.
