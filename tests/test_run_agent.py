"""Check local customer setup and readable terminal output."""

from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copy2
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from run_agent import _response_text, parse_args, prepare_customer
from src.pizza_bot.tools.cart import update_cart_in_db
from src.pizza_bot.agent.schemas import CustomerContext, DeliveryAddress
from src.pizza_bot.tools.menu import DEFAULT_DB


def copy_clean_db(path: Path) -> None:
    """Copy the menu schema and items without any real customer data."""
    copy2(DEFAULT_DB, path)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DELETE FROM customer_feedback")
        connection.execute("DELETE FROM online_orders")
        connection.execute("DELETE FROM customers")
        connection.commit()


class RunnerTests(unittest.TestCase):
    def test_register_and_reuse_customer(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "test.sqlite3"
            copy_clean_db(db)
            with patch("run_agent.DEFAULT_DB", db):
                args = parse_args([
                    "--create-local-customer", "Test Customer",
                    "--mobile", "+919876543210",
                    "--address-line1", "12 Main Street",
                    "--city", "Delhi", "--state", "Delhi", "--postal-code", "110001",
                ])
                with redirect_stdout(StringIO()):
                    context = prepare_customer(args)
                self.assertEqual(context.delivery_address.city, "Delhi")
                with closing(sqlite3.connect(db)) as connection:
                    count_before = connection.execute(
                        "SELECT count(*) FROM customers WHERE id = ?", (context.customer_id,)
                    ).fetchone()[0]
                    margherita_medium = connection.execute(
                        "SELECT id FROM live_menu WHERE name = 'Margherita' AND size = 'Medium'"
                    ).fetchone()[0]
                self.assertEqual(count_before, 0)
                failed = update_cart_in_db(context, "missing-item", 1, db)
                self.assertFalse(failed["updated"])
                with closing(sqlite3.connect(db)) as connection:
                    self.assertEqual(connection.execute(
                        "SELECT count(*) FROM customers WHERE id = ?", (context.customer_id,)
                    ).fetchone()[0], 0)
                cart = update_cart_in_db(context, margherita_medium, 1, db)
                self.assertTrue(cart["updated"], cart)
                self.assertEqual(cart["items"][0]["name"], "Margherita")
                with closing(sqlite3.connect(db)) as connection:
                    row = connection.execute(
                        "SELECT customer_name FROM customers WHERE id = ? AND mobile_e164 = ?",
                        (context.customer_id, context.mobile_e164),
                    ).fetchone()
                self.assertEqual(row[0], "Test Customer")
                with self.assertRaisesRegex(ValueError, "belongs to another customer"):
                    prepare_customer(args)
                existing = parse_args([
                    "--customer-id", context.customer_id, "--mobile", context.mobile_e164,
                ])
                self.assertEqual(prepare_customer(existing).customer_id, context.customer_id)

    def test_missing_customer_and_text_blocks(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "test.sqlite3"
            copy_clean_db(db)
            with patch("run_agent.DEFAULT_DB", db):
                args = parse_args(["--customer-id", str(uuid4()), "--mobile", "+919876543210"])
                with self.assertRaisesRegex(ValueError, "New customer needs"):
                    prepare_customer(args)
        content = [{"type": "text", "text": "Please add an address", "extras": {"signature": "hidden"}}]
        self.assertEqual(_response_text(content), "Please add an address")

    def test_tool_can_create_customer_from_supplied_name(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / "test.sqlite3"
            copy_clean_db(db)
            with closing(sqlite3.connect(db)) as connection:
                item_id = connection.execute(
                    "SELECT id FROM live_menu WHERE name = 'Margherita' AND size = 'Medium'"
                ).fetchone()[0]
            context = CustomerContext(
                str(uuid4()), "+919876543210",
                DeliveryAddress("12 Main Street", None, "Delhi", "Delhi", "110001"),
            )
            missing_name = update_cart_in_db(context, item_id, 1, db)
            self.assertFalse(missing_name["updated"])
            result = update_cart_in_db(context, item_id, 1, db, customer_name="New Customer")
            self.assertTrue(result["updated"], result)
            with closing(sqlite3.connect(db)) as connection:
                name = connection.execute(
                    "SELECT customer_name FROM customers WHERE id = ?", (context.customer_id,)
                ).fetchone()[0]
            self.assertEqual(name, "New Customer")


if __name__ == "__main__":
    unittest.main()
