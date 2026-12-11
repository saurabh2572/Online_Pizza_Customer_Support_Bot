"""Check card isolation and the dummy checkout path without an external model."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path
from shutil import copy2
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from src.pizza_bot.agent.payment_card import remove_card_from_message, valid_card_number
from src.pizza_bot.agent.schemas import CustomerContext, DeliveryAddress
from src.pizza_bot.tools.cart import update_cart_in_db
from src.pizza_bot.tools.checkout import create_checkout_in_db
from src.pizza_bot.tools.menu import DEFAULT_DB
import main


class PaymentCardTests(unittest.TestCase):
    def test_api_sends_only_sanitized_text_to_agent(self):
        class RecordingAgent:
            def invoke(self, payload, *, context, config):
                self.payload = payload
                self.context = context
                return {"messages": []}

        agent = RecordingAgent()
        context = CustomerContext(str(uuid4()), "+919876543210")
        request = main.ChatRequest(
            customer_name="Test", mobile_e164=context.mobile_e164,
            message="Use 4111 1111 1111 1111 at checkout",
        )
        with patch.object(main, "_context", return_value=context), patch.object(main, "_agent", return_value=agent):
            response = main.chat(request)
        self.assertEqual(agent.payload["messages"][0]["content"],
                         "Use [CARD_RECEIVED_IN_SESSION] at checkout")
        self.assertEqual(agent.context.card_number, "4111111111111111")
        with main._thread_lock:
            main._thread_cards.pop(response["thread_id"], None)
            main._thread_customers.pop(response["thread_id"], None)

    def test_card_is_removed_before_agent_invocation(self):
        message, card = remove_card_from_message("Pay with 4111 1111 1111 1111 please")
        self.assertEqual(message, "Pay with [CARD_RECEIVED_IN_SESSION] please")
        self.assertEqual(card, "4111111111111111")
        self.assertFalse(valid_card_number("4111111111111112"))
        self.assertEqual(remove_card_from_message("4111111111111112"),
                         ("[INVALID_CARD_NUMBER]", None))

    def test_checkout_requires_card_and_does_not_store_it(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "orders.sqlite3"
            copy2(DEFAULT_DB, db)
            with closing(sqlite3.connect(db)) as connection:
                connection.execute("DELETE FROM customer_feedback")
                connection.execute("DELETE FROM online_orders")
                connection.execute("DELETE FROM customers")
                connection.commit()
                item_id = connection.execute(
                    "SELECT id FROM live_menu WHERE name = 'Margherita' AND size = 'Medium'"
                ).fetchone()[0]
            context = CustomerContext(
                str(uuid4()), "+919876543210",
                DeliveryAddress("12 Main Street", None, "Delhi", "Delhi", "110001"),
                customer_name="Test Customer",
            )
            self.assertTrue(update_cart_in_db(context, item_id, 1, db)["updated"])
            self.assertFalse(create_checkout_in_db(context, db)["checkout_created"])
            paid = create_checkout_in_db(replace(context, card_number="4111111111111111"), db)
            self.assertTrue(paid["checkout_created"], paid)
            with closing(sqlite3.connect(db)) as connection:
                rows = connection.execute("SELECT * FROM online_orders").fetchall()
            self.assertNotIn("4111111111111111", str(rows))
            self.assertNotIn("4111111111111111", str(paid))


if __name__ == "__main__":
    unittest.main()
