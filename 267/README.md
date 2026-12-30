# Orderly

A lightweight order-management app built with Flask and SQLite. It includes a dashboard, customer directory, product catalog, inventory updates, order creation, order status tracking, and cancellation with inventory restoration.

## Run locally

Requires Python 3.10 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. The SQLite database is created at `instance/orders.db` on first run. A few sample products are added to a new database; add customers before creating orders.

For local development, the application uses a default Flask secret key. Set the `SECRET_KEY` environment variable before deploying. Do not use Flask's development server in production.

## Run tests

```powershell
python -m unittest discover -s tests
```
