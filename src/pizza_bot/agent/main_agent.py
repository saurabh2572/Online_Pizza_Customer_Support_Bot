"""Supervisor that routes pizza support work to three specialist agents."""

from __future__ import annotations

import os
from pathlib import Path

from deepagents.backends import StateBackend
from deepagents.middleware import SubAgentMiddleware
from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from .prompts import SUPERVISOR_PROMPT, supervisor_dynamic_prompt
from .schemas import CustomerContext
from .subagents import build_subagents


DEFAULT_MODEL = "google_genai:gemini-3.5-flash-lite"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _load_google_api_key() -> None:
    """Load GOOGLE_API_KEY from this project's .env without printing its value."""
    if os.environ.get("GOOGLE_API_KEY"):
        return
    env_path = PROJECT_ROOT / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() == "GOOGLE_API_KEY":
                value = value.strip().strip('"\'')
                if value:
                    os.environ["GOOGLE_API_KEY"] = value
                break
    if not os.environ.get("GOOGLE_API_KEY"):
        raise RuntimeError("Set GOOGLE_API_KEY in the environment or project .env file.")


def build_main_agent(
    model=None,
    *,
    checkpointer=None,
    store=None,
):
    """Build the supervisor; invoke with CustomerContext and a stable thread_id.

    The in-memory checkpointer and store are suitable for local development.
    Supply persistent implementations for a deployed service.
    """
    if model is None:
        model = DEFAULT_MODEL
    if isinstance(model, str) and model.startswith("google_genai:"):
        _load_google_api_key()

    middleware = [
        supervisor_dynamic_prompt,
        SubAgentMiddleware(backend=StateBackend(), subagents=build_subagents(model)),
    ]
    return create_agent(
        model=model,
        tools=[],
        system_prompt=SUPERVISOR_PROMPT,
        middleware=middleware,
        context_schema=CustomerContext,
        checkpointer=checkpointer if checkpointer is not None else InMemorySaver(),
        store=store if store is not None else InMemoryStore(),
        name="pizza_main_agent",
    )
