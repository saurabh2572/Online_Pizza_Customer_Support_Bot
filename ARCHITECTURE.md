# Low Level Architecture: Online Pizza Customer Support Bot

This document describes the implementation in this repository. The application is a local pizza support assistant with a Streamlit UI, a FastAPI backend, a terminal runner, a supervisor agent, three specialist agents, and one SQLite database. Checkout simulates payment; it does not contact a payment provider.

## Component diagram

```mermaid
flowchart LR
    U[Customer] --> UI[Streamlit<br/>frontend.py]
    U --> CLI[Terminal<br/>run_agent.py]
    UI -->|HTTP JSON| API[FastAPI<br/>main.py]
    API --> CTX[CustomerContext<br/>schemas.py]
    CLI --> CTX
    CTX --> SUP[Supervisor<br/>main_agent.py]
    SUP -->|delegate| ORD[Ordering agent]
    SUP -->|delegate| PAY[Payment agent]
    SUP -->|delegate| FB[Feedback agent]
    ORD --> MT[Menu, cart,<br/>preferences tools]
    PAY --> PT[Cart, checkout,<br/>orders tools]
    FB --> FT[Orders, feedback tools]
    MT --> DB[(SQLite<br/>live_menu.sqlite3)]
    PT --> DB
    FT --> DB
    SUP --> MODEL[Google Gemini model]
    ORD --> MODEL
    PAY --> MODEL
    FB --> MODEL
    SUP --> MEM[InMemorySaver +<br/>InMemoryStore]
```

The API and CLI are alternative hosts for the same compiled agent. The UI calls the API. `src/pizza_bot/api/routes.py` is present, but the running FastAPI application and routes are defined in `main.py`.

## Entry points and contracts

| Component | Input | Responsibility | Output |
| --- | --- | --- | --- |
| `frontend.py` | Name, E.164 mobile number, optional address, message or approval | Keeps conversation IDs in Streamlit session state; calls API; displays cart and approval actions | Chat response and approval controls |
| `main.py` `POST /chat` | `customer_name`, `mobile_e164`, `message`; optional `address`, `customer_id`, `thread_id` | Validates request, resolves customer from SQLite by mobile, binds thread to customer, extracts card from message, invokes agent | `customer_id`, `thread_id`, `message`, `approval_required`, `approval_actions` |
| `main.py` `POST /chat/decision` | Customer fields, required `thread_id`, `approve` | Verifies pending interrupt; for checkout verifies card, nonempty cart, and unchanged total; resumes graph | Same response shape as `/chat` |
| `main.py` `GET /health` | None | Process health check | `{"status":"ok"}` |
| `run_agent.py` | CLI identity, mobile, address, message | Local interactive or single turn runner; handles approval interrupts | Terminal response |

The API's address object requires `line1`, `city`, `state`, and `postal_code` when supplied. The host builds a frozen `CustomerContext` containing customer ID, mobile, name, optional `DeliveryAddress`, outlet ID, and an optional session card number. A stable `thread_id` identifies the agent conversation.

## Agent composition

`build_pizza_delivery_agent()` in `src/pizza_bot/agent/main_agent.py` builds a LangChain agent with no direct transactional tools. `SubAgentMiddleware` exposes three specialists from `subagents.py`. Dynamic prompts in `prompts.py` add runtime facts about address and card availability. The default model is `google_genai:gemini-3.5-flash-lite` and requires `GOOGLE_API_KEY`.

| Specialist | Tools available | Approval boundary |
| --- | --- | --- |
| Ordering | `get_reference_menu`, `search_reference_menu`, `get_cart`, `update_cart`, `get_preferences`, `remember_preference` | `remember_preference` is interruptible for approve or reject |
| Payment | `get_cart`, `create_checkout`, `get_past_orders`, `track_order` | `HumanInTheLoopMiddleware` interrupts `create_checkout` for approve or reject |
| Feedback | `get_past_orders`, `rate_order` | No tool interrupt configured |

Tools obtain customer identity from `ToolRuntime[CustomerContext]`. The model supplies business arguments such as an item ID or rating, but does not supply an authoritative customer ID. `PIIMiddleware` masks credit card data for the supervisor and payment specialist.

## Data model

All four tables live in `database/tables/live_menu.sqlite3`. Schema definitions are in `database/tables/001_live_menu.sql` and `database/src/create_*_table.py`.

```mermaid
erDiagram
    customers ||--o{ online_orders : customer_id
    customers ||--o{ customer_feedback : customer_id
    online_orders ||--o| customer_feedback : order_id
    live_menu ||..o{ online_orders : "item snapshots in order_items_json"

    live_menu {
        text id PK
        text sku UK
        text name
        text category
        text row_type
        text size
        numeric price_rupees
    }
    customers {
        text id PK
        text mobile_e164 UK
        text customer_name
        text diet_type
        text preferences_json
    }
    online_orders {
        text id PK
        text customer_id
        text customer_mobile
        text order_items_json
        integer total_paise
        text payment_status
        text order_status
        text payment_reference
    }
    customer_feedback {
        text id PK
        text customer_id FK
        text order_id FK
        integer rating
        text feedback_text
    }
```

`online_orders.customer_id` is used as a logical customer relationship; the table schema does not declare a foreign key for it. `order_items_json` stores item names, sizes, quantities, and prices captured when the cart is updated. The menu price is stored in rupees; cart and order totals are stored in paise. A cart is an `online_orders` row with `order_status='pending_payment'`, `payment_status='pending'`, `payment_method='unselected'`, and no payment reference or idempotency key. Placed orders remain in the same table.

## Main flows

### Menu and cart

1. The UI or CLI submits a customer message; the host constructs `CustomerContext` and invokes the supervisor with a `thread_id`.
2. The supervisor delegates menu and cart requests to the ordering specialist.
3. Menu tools read `live_menu`. `update_cart` validates item ID and quantity (0–20), requires a customer name and complete delivery address, and uses `BEGIN IMMEDIATE` to serialize SQLite writes.
4. `update_cart` creates the customer record on the first successful cart update, then creates or updates one pending order draft. It reprices every item from `live_menu` and saves the item snapshot and total.

### Checkout and approval

```mermaid
sequenceDiagram
    actor Customer
    participant Host as UI / FastAPI host
    participant Agent as Supervisor / payment agent
    participant DB as SQLite
    Customer->>Host: Checkout request and card
    Host->>Host: Validate card; replace number in message
    Host->>Agent: Safe message + CustomerContext(card_number)
    Agent->>DB: get_cart
    Agent->>Agent: create_checkout triggers interrupt
    Agent-->>Host: Approval action
    Host->>DB: Read cart items and total
    Host-->>Customer: Show cart and request approval
    Customer->>Host: Approve or reject
    Host->>Host: Verify thread, card, cart, unchanged total
    Host->>Agent: Resume interrupt with decision
    opt Approved
        Agent->>DB: BEGIN IMMEDIATE; recheck draft
        Agent->>Agent: Simulate payment
        Agent->>DB: Mark order paid and placed
    end
    Agent-->>Host: Result
    Host->>Host: Clear session card and approved total
    Host-->>Customer: Response
```

The host removes a valid card number from conversation text before invoking the agent. The API holds the number in a process local dictionary keyed by thread and passes it through `CustomerContext`; it is cleared after the checkout decision. `create_checkout_in_db()` validates the card again, requires exactly one pending draft, simulates payment, and atomically changes the order to `payment_status='paid'` and `order_status='placed'`. No real charge occurs.

### Order tracking, preferences, and feedback

- `get_past_orders` and `track_order` read placed orders scoped to the context customer ID.
- `get_preferences` reads `customers.preferences_json` and `diet_type`; `remember_preference` updates those fields after an approval interrupt.
- `rate_order` inserts or updates one feedback row per customer and placed order, with a rating from 1 to 5 and an optional comment.

## Runtime state and boundaries

- The agent uses `InMemorySaver` for conversation checkpoints and `InMemoryStore` for agent store values by default. The SQLite database holds menu, customers, order drafts, placed orders, and feedback.
- The API keeps thread-to-customer bindings, card numbers, and approval totals in process memory. Restarting the process loses these values and the default conversation checkpoint.
- The local API and CLI do not authenticate callers. The application relies on its host to provide a trusted customer context before deployment.
- LangSmith tracing can be enabled through environment variables; trace data can include conversation and tool data.
- The menu source PDF is imported by `database/src/create_menu_table.py`; runtime menu queries use SQLite rather than the PDF.
