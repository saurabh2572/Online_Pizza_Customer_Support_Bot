"""Check specialist routing and checkout approval without calling Gemini."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ["LANGSMITH_TRACING"] = "false"  # Offline tests must not upload trace data.
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain.agents.middleware import (
    HumanInTheLoopMiddleware, PIIMiddleware, SummarizationMiddleware, ToolRetryMiddleware,
)
from pydantic import Field

from src.pizza_bot.agent.main_agent import (
    _load_project_environment,
    build_main_agent,
    build_pizza_delivery_agent,
)
from src.pizza_bot.agent.schemas import CustomerContext
from src.pizza_bot.agent.scope_guardrail import OUT_OF_SCOPE_REPLY, ScopeDecision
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


class ScopeClassifier:
    def __init__(self, in_scope: bool):
        self.in_scope = in_scope
        self.calls = []

    def invoke(self, messages, *, config):
        self.calls.append((messages, config))
        return ScopeDecision(in_scope=self.in_scope)


class SubagentTests(unittest.TestCase):
    context = CustomerContext(customer_id="test-customer", mobile_e164="+919876543210")

    def test_legacy_langsmith_settings_are_loaded_without_overriding_current_values(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text(
                "GOOGLE_API_KEY=fake-google\n"
                "LANGCHAIN_TRACING_V2=true\n"
                "LANGCHAIN_API_KEY=fake-langsmith\n"
                "LANGCHAIN_PROJECT=pizza-project\n"
                "LANGCHAIN_ENDPOINT=https://example.invalid\n",
                encoding="utf-8",
            )
            with patch("src.pizza_bot.agent.main_agent.PROJECT_ROOT", root):
                with patch.dict(os.environ, {}, clear=True):
                    _load_project_environment()
                    self.assertEqual(os.environ["LANGSMITH_TRACING"], "true")
                    self.assertEqual(os.environ["LANGSMITH_PROJECT"], "pizza-project")
                    self.assertEqual(os.environ["LANGSMITH_ENDPOINT"], "https://example.invalid")
                    self.assertEqual(os.environ["LANGSMITH_API_KEY"], "fake-langsmith")
                    self.assertEqual(os.environ["GOOGLE_API_KEY"], "fake-google")
                with patch.dict(os.environ, {"LANGSMITH_TRACING": "false"}, clear=True):
                    _load_project_environment()
                    self.assertEqual(os.environ["LANGSMITH_TRACING"], "false")
                    self.assertEqual(os.environ["LANGCHAIN_TRACING_V2"], "false")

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
        self.assertTrue(any(isinstance(item, ToolRetryMiddleware)
                            for item in agents["ordering-agent"]["middleware"]))
        payment_middleware = agents["payment-agent"]["middleware"]
        self.assertTrue(any(isinstance(item, PIIMiddleware) for item in payment_middleware))
        self.assertTrue(any(isinstance(item, HumanInTheLoopMiddleware)
                            for item in payment_middleware))

    def test_supervisor_only_has_summarization(self):
        model = ScriptedModel(responses=[])
        with patch("src.pizza_bot.agent.main_agent.create_agent") as create_agent:
            build_pizza_delivery_agent(model=model, scope_classifier=ScopeClassifier(True))
        middleware = create_agent.call_args.kwargs["middleware"]
        self.assertEqual(middleware[0].name, "check_pizza_scope")
        self.assertTrue(any(isinstance(item, SummarizationMiddleware) for item in middleware))
        self.assertFalse(any(isinstance(item, PIIMiddleware) for item in middleware))
        agents = build_subagents(model)
        self.assertFalse(any(isinstance(item, SummarizationMiddleware)
                             for agent in agents for item in agent["middleware"]))

    def test_supervisor_rejects_off_topic_question_without_model_call(self):
        model = ScriptedModel(responses=[])
        classifier = ScopeClassifier(False)
        agent = build_pizza_delivery_agent(model=model, scope_classifier=classifier)
        result = agent.invoke(
            {"messages": [{"role": "user", "content": "Who is Chief Minister of Uttar Pradesh?"}]},
            context=self.context,
            config={"configurable": {"thread_id": "off-topic-test"}},
        )
        self.assertEqual(result["messages"][-1].content, OUT_OF_SCOPE_REPLY)
        self.assertEqual(model.index, 0)
        self.assertEqual(len(classifier.calls), 1)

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
        classifier = ScopeClassifier(True)
        agent = build_pizza_delivery_agent(model=model, scope_classifier=classifier)
        self.assertEqual(agent.name, "pizza_delivery_agent")
        result = agent.invoke(
            {"messages": [{"role": "user", "content": "What pizza categories are there?"}]},
            context=self.context,
            config={"configurable": {"thread_id": "routing-test"}},
        )
        self.assertEqual(result["messages"][-1].content, "Here are the menu categories.")
        self.assertEqual(model.index, 3)
        self.assertEqual(len(classifier.calls), 1)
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
        agent = build_main_agent(model=model, scope_classifier=ScopeClassifier(True))
        result = agent.invoke(
            {"messages": [{"role": "user", "content": "I confirm the cart and total."}]},
            context=self.context,
            config={"configurable": {"thread_id": "payment-test"}},
        )
        self.assertIn("__interrupt__", result)
        state = agent.get_state({"configurable": {"thread_id": "payment-test"}})
        self.assertTrue(any(task.interrupts for task in state.tasks))
        self.assertEqual(model.index, 2)
        self.assertTrue(any(
            "payment specialist" in str(message.content)
            for message in model.seen[1] if message.type == "system"
        ))


if __name__ == "__main__":
    unittest.main()
