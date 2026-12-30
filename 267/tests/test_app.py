import os
import tempfile
import unittest

from app import create_app


class OrderManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test",
                "DATABASE": os.path.join(self.temp_dir.name, "test.db"),
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            from app import get_database

            database = get_database()
            database.execute(
                "INSERT INTO customers (name, email) VALUES (?, ?)",
                ("Test Customer", "test@example.com"),
            )
            database.execute(
                "INSERT INTO products (name, price, stock) VALUES (?, ?, ?)",
                ("Test Product", "12.50", 5),
            )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_creating_order_decrements_stock_and_cancellation_restores_it(self):
        response = self.client.post(
            "/orders/new",
            data={
                "customer_id": "1",
                "product_id": ["1"],
                "quantity": ["2"],
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            from app import get_database

            database = get_database()
            self.assertEqual(
                database.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0],
                3,
            )
        self.client.post("/orders/1/status", data={"status": "Cancelled"})
        with self.app.app_context():
            from app import get_database

            database = get_database()
            self.assertEqual(
                database.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0],
                5,
            )

    def test_insufficient_stock_does_not_create_order_or_change_stock(self):
        response = self.client.post(
            "/orders/new",
            data={
                "customer_id": "1",
                "product_id": ["1"],
                "quantity": ["6"],
            },
            follow_redirects=True,
        )
        self.assertIn(b"Only 5 units", response.data)
        with self.app.app_context():
            from app import get_database

            database = get_database()
            self.assertEqual(database.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 0)
            self.assertEqual(
                database.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0],
                5,
            )

    def test_cancelled_order_cannot_be_cancelled_twice(self):
        self.client.post(
            "/orders/new",
            data={
                "customer_id": "1",
                "product_id": ["1"],
                "quantity": ["2"],
            },
        )
        self.client.post("/orders/1/status", data={"status": "Cancelled"})
        response = self.client.post(
            "/orders/1/status", data={"status": "Cancelled"}, follow_redirects=True
        )
        self.assertIn(b"Cancelled orders cannot be changed", response.data)
        with self.app.app_context():
            from app import get_database

            database = get_database()
            self.assertEqual(
                database.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0],
                5,
            )

    def test_pages_render_with_database_values(self):
        self.client.post(
            "/orders/new",
            data={
                "customer_id": "1",
                "product_id": ["1"],
                "quantity": ["2"],
            },
        )
        for path in ("/", "/orders", "/orders/new", "/products", "/customers"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        detail = self.client.get("/orders/1")
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b"$25.00", detail.data)


if __name__ == "__main__":
    unittest.main()
