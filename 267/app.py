import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation

from flask import Flask, current_app, flash, g, redirect, render_template, request, url_for


STATUSES = ("Placed", "Processing", "Shipped", "Cancelled")


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "local-development-key"),
        DATABASE=os.path.join(app.instance_path, "orders.db"),
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)
    initialize_database(app)

    @app.teardown_appcontext
    def close_database(_error=None):
        database = g.pop("database", None)
        if database is not None:
            database.close()

    @app.get("/")
    def dashboard():
        database = get_database()
        summary = {
            "orders": database.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
            "customers": database.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
            "products": database.execute("SELECT COUNT(*) FROM products").fetchone()[0],
            "revenue": database.execute(
                "SELECT COALESCE(SUM(total), 0) FROM orders WHERE status != 'Cancelled'"
            ).fetchone()[0],
        }
        recent_orders = database.execute(
            """SELECT orders.id, orders.created_at, orders.status,
                      CAST(orders.total AS REAL) AS total,
                      customers.name AS customer_name
               FROM orders JOIN customers ON customers.id = orders.customer_id
               ORDER BY orders.id DESC LIMIT 8"""
        ).fetchall()
        low_stock = database.execute(
            "SELECT name, stock FROM products WHERE stock <= 5 ORDER BY stock, name LIMIT 5"
        ).fetchall()
        return render_template(
            "dashboard.html", summary=summary, orders=recent_orders, low_stock=low_stock
        )

    @app.get("/orders")
    def orders():
        rows = get_database().execute(
            """SELECT orders.id, orders.created_at, orders.status,
                      CAST(orders.total AS REAL) AS total,
                      customers.name AS customer_name
               FROM orders JOIN customers ON customers.id = orders.customer_id
               ORDER BY orders.id DESC"""
        ).fetchall()
        return render_template("orders.html", orders=rows)

    @app.route("/orders/new", methods=("GET", "POST"))
    def new_order():
        database = get_database()
        customers = database.execute("SELECT id, name FROM customers ORDER BY name").fetchall()
        products = database.execute(
            "SELECT id, name, CAST(price AS REAL) AS price, stock FROM products ORDER BY name"
        ).fetchall()
        if request.method == "POST":
            try:
                customer_id = int(request.form.get("customer_id", ""))
                quantities = {}
                for product_id, quantity in zip(
                    request.form.getlist("product_id"),
                    request.form.getlist("quantity"),
                ):
                    if not product_id and not quantity:
                        continue
                    product_id = int(product_id)
                    quantity = int(quantity)
                    if quantity <= 0:
                        raise ValueError("Enter a quantity greater than zero.")
                    quantities[product_id] = quantities.get(product_id, 0) + quantity
                if not quantities:
                    raise ValueError("Add at least one product to the order.")

                with transaction(database):
                    if not database.execute(
                        "SELECT id FROM customers WHERE id = ?", (customer_id,)
                    ).fetchone():
                        raise ValueError("Select a valid customer.")
                    total = Decimal("0.00")
                    line_items = []
                    for product_id, quantity in quantities.items():
                        product = database.execute(
                            "SELECT name, price, stock FROM products WHERE id = ?",
                            (product_id,),
                        ).fetchone()
                        if product is None:
                            raise ValueError("A selected product is no longer available.")
                        if product["stock"] < quantity:
                            raise ValueError(
                                f"Only {product['stock']} units of {product['name']} are in stock."
                            )
                        price = Decimal(str(product["price"]))
                        total += price * quantity
                        line_items.append((product_id, quantity, str(price)))

                    cursor = database.execute(
                        """INSERT INTO orders (customer_id, status, total, created_at)
                           VALUES (?, 'Placed', ?, ?)""",
                        (customer_id, str(total), datetime.now().strftime("%Y-%m-%d %H:%M")),
                    )
                    for product_id, quantity, price in line_items:
                        database.execute(
                            """INSERT INTO order_items (order_id, product_id, quantity, unit_price)
                               VALUES (?, ?, ?, ?)""",
                            (cursor.lastrowid, product_id, quantity, price),
                        )
                        database.execute(
                            "UPDATE products SET stock = stock - ? WHERE id = ?",
                            (quantity, product_id),
                        )
                flash(f"Order #{cursor.lastrowid} created successfully.", "success")
                return redirect(url_for("orders"))
            except (ValueError, InvalidOperation, sqlite3.IntegrityError) as error:
                flash(str(error) or "Unable to create the order.", "error")

        return render_template("new_order.html", customers=customers, products=products)

    @app.post("/orders/<int:order_id>/status")
    def update_order_status(order_id):
        new_status = request.form.get("status", "")
        if new_status not in STATUSES:
            flash("Choose a valid order status.", "error")
            return redirect(url_for("orders"))

        database = get_database()
        try:
            with transaction(database):
                order = database.execute(
                    "SELECT status FROM orders WHERE id = ?", (order_id,)
                ).fetchone()
                if order is None:
                    flash("Order not found.", "error")
                    return redirect(url_for("orders"))
                if order["status"] == "Cancelled":
                    raise ValueError("Cancelled orders cannot be changed.")
                if new_status == "Cancelled":
                    items = database.execute(
                        "SELECT product_id, quantity FROM order_items WHERE order_id = ?",
                        (order_id,),
                    ).fetchall()
                    for item in items:
                        database.execute(
                            "UPDATE products SET stock = stock + ? WHERE id = ?",
                            (item["quantity"], item["product_id"]),
                        )
                database.execute(
                    "UPDATE orders SET status = ? WHERE id = ?", (new_status, order_id)
                )
            flash(f"Order #{order_id} updated to {new_status.lower()}.", "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("orders"))

    @app.get("/orders/<int:order_id>")
    def order_detail(order_id):
        database = get_database()
        order = database.execute(
            """SELECT orders.id, orders.customer_id, orders.status,
                      CAST(orders.total AS REAL) AS total, orders.created_at,
                      customers.name AS customer_name,
                      customers.email AS customer_email
               FROM orders JOIN customers ON customers.id = orders.customer_id
               WHERE orders.id = ?""",
            (order_id,),
        ).fetchone()
        if order is None:
            return render_template("not_found.html"), 404
        items = database.execute(
            """SELECT products.name, order_items.quantity,
                      CAST(order_items.unit_price AS REAL) AS unit_price
               FROM order_items JOIN products ON products.id = order_items.product_id
               WHERE order_items.order_id = ?""",
            (order_id,),
        ).fetchall()
        return render_template("order_detail.html", order=order, items=items)

    @app.route("/products", methods=("GET", "POST"))
    def products():
        database = get_database()
        if request.method == "POST":
            try:
                name = request.form.get("name", "").strip()
                price = Decimal(request.form.get("price", ""))
                stock = int(request.form.get("stock", ""))
                if not name:
                    raise ValueError("Product name is required.")
                if not price.is_finite() or price <= 0:
                    raise ValueError("Price must be a positive amount.")
                if stock < 0:
                    raise ValueError("Stock cannot be negative.")
                database.execute(
                    "INSERT INTO products (name, price, stock) VALUES (?, ?, ?)",
                    (name, str(price.quantize(Decimal("0.01"))), stock),
                )
                flash(f"{name} added to products.", "success")
                return redirect(url_for("products"))
            except (ValueError, InvalidOperation, sqlite3.IntegrityError) as error:
                flash(str(error) or "Unable to add product.", "error")

        rows = database.execute(
            "SELECT id, name, CAST(price AS REAL) AS price, stock FROM products ORDER BY name"
        ).fetchall()
        return render_template("products.html", products=rows)

    @app.post("/products/<int:product_id>/stock")
    def update_stock(product_id):
        try:
            stock = int(request.form.get("stock", ""))
            if stock < 0:
                raise ValueError("Stock cannot be negative.")
            cursor = get_database().execute(
                "UPDATE products SET stock = ? WHERE id = ?", (stock, product_id)
            )
            if cursor.rowcount == 0:
                flash("Product not found.", "error")
            else:
                flash("Inventory updated.", "success")
        except ValueError as error:
            flash(str(error) or "Enter a valid stock quantity.", "error")
        return redirect(url_for("products"))

    @app.route("/customers", methods=("GET", "POST"))
    def customers():
        database = get_database()
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip()
            if not name or not email or "@" not in email:
                flash("Enter a customer name and a valid email address.", "error")
            else:
                try:
                    database.execute(
                        "INSERT INTO customers (name, email) VALUES (?, ?)", (name, email)
                    )
                    flash(f"{name} added as a customer.", "success")
                    return redirect(url_for("customers"))
                except sqlite3.IntegrityError:
                    flash("That email address is already registered.", "error")
        rows = database.execute(
            """SELECT customers.id, customers.name, customers.email,
                      COUNT(orders.id) AS order_count
               FROM customers LEFT JOIN orders ON orders.customer_id = customers.id
               GROUP BY customers.id ORDER BY customers.name"""
        ).fetchall()
        return render_template("customers.html", customers=rows)

    return app


def get_database():
    if "database" not in g:
        database = sqlite3.connect(
            current_app.config["DATABASE"], isolation_level=None
        )
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA foreign_keys = ON")
        g.database = database
    return g.database


@contextmanager
def transaction(database):
    database.execute("BEGIN IMMEDIATE")
    try:
        yield
    except Exception:
        database.rollback()
        raise
    else:
        database.commit()


def initialize_database(app):
    database = sqlite3.connect(app.config["DATABASE"])
    database.execute("PRAGMA foreign_keys = ON")
    database.executescript(
        """
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            price TEXT NOT NULL,
            stock INTEGER NOT NULL CHECK (stock >= 0)
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            status TEXT NOT NULL CHECK (status IN ('Placed', 'Processing', 'Shipped', 'Cancelled')),
            total TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES orders(id),
            product_id INTEGER NOT NULL REFERENCES products(id),
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            unit_price TEXT NOT NULL
        );
        """
    )
    if database.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
        database.executemany(
            "INSERT INTO products (name, price, stock) VALUES (?, ?, ?)",
            [
                ("Everyday Notebook", "4.50", 30),
                ("Desk Organizer", "18.00", 12),
                ("Wireless Mouse", "24.99", 8),
            ],
        )
    database.close()


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
