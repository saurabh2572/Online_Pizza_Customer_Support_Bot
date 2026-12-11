"""Check specialist routing and checkout approval without calling Gemini."""

import unittest

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from src.pizza_bot.agent.main_agent import build_main_agent
from src.pizza_bot.agent.schemas import CustomerContext
from src.pizza_bot.agent.subagents import build_subagents


class ScriptedModel(BaseChatModel):
    responses: list[AIMessage]
    seen: list[list] = Field(default_factory=list)
    index: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        response = self.responses[self.index]
        self.index += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class SubagentTests(unittest.TestCase):
    context = CustomerContext(customer_id="test-customer", mobile_e164="+919876543210")

    def test_specialists_have_distinct_tools(self):
        model = ScriptedModel(responses=[])
        agents = {agent["name"]: agent for agent in build_subagents(model)}
        self.assertEqual(set(agents), {"ordering-agent", "payment-agent", "feedback-agent"})
        self.assertIn("update_cart", [tool.name for tool in agents["ordering-agent"]["tools"]])
        self.assertNotIn("create_checkout", [tool.name for tool in agents["ordering-agent"]["tools"]])
        self.assertEqual(
            [tool.name for tool in agents["feedback-agent"]["tools"]],
            ["get_past_orders", "rate_order"],
        )

    def test_supervisor_delegates_with_dynamic_context(self):
        model = ScriptedModel(responses=[
            AIMessage(content="", tool_calls=[{
                "name": "task",
                "args": {"description": "List menu categories", "subagent_type": "ordering-agent"},
                "id": "task-1",
            }]),
            AIMessage(content="Menu categories available."),
            AIMessage(content="Here are the menu categories."),
        ])
        agent = build_main_agent(model=model)
        result = agent.invoke(
            {"messages": [{"role": "user", "content": "What pizza categories are there?"}]},
            context=self.context,
            config={"configurable": {"thread_id": "routing-test"}},
        )
        self.assertEqual(result["messages"][-1].content, "Here are the menu categories.")
        self.assertEqual(model.index, 3)
        self.assertTrue(any(
            "ordering specialist" in str(message.content)
            for message in model.seen[1] if message.type == "system"
        ))
        self.assertTrue(any(
            "delivery address missing" in str(message.content)
            for message in model.seen[1] if message.type == "system"
        ))

    def test_payment_stops_for_approval_before_checkout(self):
        model = ScriptedModel(responses=[
            AIMessage(content="", tool_calls=[{
                "name": "task",
                "args": {"description": "Complete confirmed dummy checkout",
                         "subagent_type": "payment-agent"},
                "id": "task-pay",
            }]),
            AIMessage(content="", tool_calls=[{
                "name": "create_checkout", "args": {}, "id": "checkout-1",
            }]),
        ])
        agent = build_main_agent(model=model)
        result = agent.invoke(
            {"messages": [{"role": "user", "content": "I confirm the cart and total."}]},
            context=self.context,
            config={"configurable": {"thread_id": "payment-test"}},
        )
        self.assertIn("__interrupt__", result)
        self.assertEqual(model.index, 2)
        self.assertTrue(any(
            "payment specialist" in str(message.content)
            for message in model.seen[1] if message.type == "system"
        ))


if __name__ == "__main__":
    unittest.main()
