"""Pizza Delivery Agent supervisor for ordering, payment, and feedback."""

from __future__ import annotations

import os
from pathlib import Path

from deepagents.backends import StateBackend
from deepagents.middleware import SubAgentMiddleware
from langchain.agents import create_agent
from langchain.agents.middleware import SummarizationMiddleware
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from .prompts import SUPERVISOR_PROMPT, supervisor_dynamic_prompt
from .schemas import CustomerContext
from .scope_guardrail import pizza_scope_guardrail
from .subagents import build_subagents


DEFAULT_MODEL = "google_genai:gemini-3.5-flash-lite"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ENV_KEYS = {
    "GOOGLE_API_KEY",
    "LANGSMITH_TRACING",
    "LANGSMITH_API_KEY",
    "LANGSMITH_PROJECT",
    "LANGSMITH_ENDPOINT",
    "LANGSMITH_WORKSPACE_ID",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_API_KEY",
    "LANGCHAIN_PROJECT",
    "LANGCHAIN_ENDPOINT",
}


def _load_project_environment() -> None:
    """Load model and tracing settings before constructing the agent graph."""
    env_path = PROJECT_ROOT / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            key = key.strip()
            if separator and key in PROJECT_ENV_KEYS and key not in os.environ:
                value = value.strip().strip('"\'')
                if value:
                    os.environ[key] = value

    legacy_names = {
        "LANGSMITH_API_KEY": "LANGCHAIN_API_KEY",
        "LANGSMITH_PROJECT": "LANGCHAIN_PROJECT",
        "LANGSMITH_ENDPOINT": "LANGCHAIN_ENDPOINT",
        "LANGSMITH_TRACING": "LANGCHAIN_TRACING_V2",
    }
    for current, legacy in legacy_names.items():
        if current not in os.environ and os.environ.get(legacy):
            os.environ[current] = os.environ[legacy]
    if "LANGSMITH_TRACING" not in os.environ and os.environ.get("LANGSMITH_API_KEY"):
        os.environ["LANGSMITH_TRACING"] = "true"
    if "LANGSMITH_TRACING" in os.environ:
        os.environ["LANGCHAIN_TRACING_V2"] = os.environ["LANGSMITH_TRACING"]
    if "LANGSMITH_PROJECT" not in os.environ:
        os.environ["LANGSMITH_PROJECT"] = "pizza-delivery-agent"


def build_pizza_delivery_agent(
    model=None,
    *,
    checkpointer=None,
    store=None,
    scope_classifier=None,
):
    """Build the supervisor; invoke with CustomerContext and a stable thread_id.

    The default in-memory checkpointer and store are for local development.
    Supply persistent implementations in production.
    """
    model = DEFAULT_MODEL if model is None else model
    _load_project_environment()
    if isinstance(model, str) and model.startswith("google_genai:"):
        if not os.environ.get("GOOGLE_API_KEY"):
            raise RuntimeError("Set GOOGLE_API_KEY in the environment or project .env file.")

    return create_agent(
        model=model,
        tools=[],
        system_prompt=SUPERVISOR_PROMPT,
        middleware=[
            pizza_scope_guardrail(model, classifier=scope_classifier),
            supervisor_dynamic_prompt,
            SummarizationMiddleware(
                model=model,
                trigger=("messages", 4),
                keep=("messages", 2),
            ),
            SubAgentMiddleware(backend=StateBackend(), subagents=build_subagents(model)),
        ],
        context_schema=CustomerContext,
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver(),
        store=store if store is not None else InMemoryStore(),
        name="pizza_delivery_agent",
    )


# Keep callers using the earlier builder working.
build_main_agent = build_pizza_delivery_agent

# Deployable graph for apps that import the agent object directly.
pizza_delivery_agent = build_pizza_delivery_agent()
