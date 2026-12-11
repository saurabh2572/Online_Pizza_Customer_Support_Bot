"""Exercise API validation, customer continuity, and approval handling offline."""

from contextlib import closing
from pathlib import Path
from shutil import copy2
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import main
from src.pizza_bot.agent.schemas import CustomerContext
from src.pizza_bot.tools.menu import DEFAULT_DB


class FakeAgent:
    def __init__(self):
        self.calls = []
        self.interrupt = SimpleNamespace(
            id="approval-1",
            value={"action_requests": [{"name": "remember_preference", "args": {"key": "crust"}}]},
        )

    def invoke(self, payload, *, context, config):
        self.calls.append((payload, context, config))
        if len(self.calls) == 1:
            return {"__interrupt__": [self.interrupt], "messages": []}
        return {"messages": [AIMessage(content="Saved.")]}

    def get_state(self, config):
        return SimpleNamespace(tasks=[SimpleNamespace(interrupts=[self.interrupt])])


class ApiTests(unittest.TestCase):
    def test_chat_returns_usage_from_model_calls(self):
        class UsageAgent:
            def invoke(self, payload, *, context, config):
                config["callbacks"][0].usage_metadata.update({
                    "supervisor": {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14},
                    "specialist": {"input_tokens": 6, "output_tokens": 3, "total_tokens": 9},
                })
                return {"messages": [AIMessage(content="Ready.")]}

        context = CustomerContext(customer_id=str(uuid4()), mobile_e164="+919876543210")
        with patch.object(main, "_context", return_value=context), \
             patch.object(main, "_check_thread"), \
             patch.object(main, "_agent", return_value=UsageAgent()):
            response = main.chat(main.ChatRequest(
                customer_name="Test Customer", mobile_e164="+919876543210", message="Hello",
            ))
        self.assertEqual(response["token_usage"], {
            "input_tokens": 16, "output_tokens": 7, "total_tokens": 23,
        })

    def test_chat_and_approval_with_optional_address(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "test.sqlite3"
            copy2(DEFAULT_DB, db)
            with closing(sqlite3.connect(db)) as connection:
                connection.execute("DELETE FROM customer_feedback")
                connection.execute("DELETE FROM online_orders")
                connection.execute("DELETE FROM customers")
                connection.commit()
            fake = FakeAgent()
            with patch.object(main, "DEFAULT_DB", db), patch.object(main, "_agent", return_value=fake):
                client = TestClient(main.app)
                body = {
                    "customer_name": "Test Customer",
                    "mobile_e164": "+919876543210",
                    "message": "Remember thin crust",
                }
                response = client.post("/chat", json=body)
                self.assertEqual(response.status_code, 200, response.text)
                data = response.json()
                self.assertTrue(data["approval_required"])
                self.assertEqual(data["approval_actions"][0]["name"], "remember_preference")
                self.assertIsNone(fake.calls[0][1].delivery_address)
                self.assertEqual(fake.calls[0][2]["metadata"]["thread_id"], data["thread_id"])
                denied = client.post("/chat/decision", json={
                    **body, "customer_id": str(uuid4()),
                    "thread_id": data["thread_id"], "approve": True,
                })
                self.assertEqual(denied.status_code, 409)
                approved = client.post("/chat/decision", json={
                    **body, "customer_id": data["customer_id"],
                    "thread_id": data["thread_id"], "approve": True,
                })
                self.assertEqual(approved.status_code, 200, approved.text)
                self.assertEqual(approved.json()["message"], "Saved.")

    def test_required_fields_and_address_validation(self):
        client = TestClient(main.app)
        self.assertEqual(client.get("/health").json(), {"status": "ok"})
        self.assertEqual(client.post("/chat", json={"message": "Hi"}).status_code, 422)
        self.assertEqual(client.post("/chat", json={
            "customer_name": "Test", "mobile_e164": "123", "message": "Hi",
        }).status_code, 422)
        self.assertEqual(client.post("/chat", json={
            "customer_name": "Test", "mobile_e164": "+919876543210",
            "message": "Hi", "address": {"line1": "1 Main Street"},
        }).status_code, 422)


if __name__ == "__main__":
    unittest.main()
