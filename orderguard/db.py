"""OrderGuard SQLite operational ledger (single source of truth for SKUs, stock, prices, orders, approvals, follow-ups, audit)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "orderguard.db"

SEED_PRODUCTS = [
    ("LW-3PC-001", "Al-Noor 3-Piece Embroidered Lawn Suit (Emerald)", "Unstitched Lawn", 4850, 24, 5),
    ("LW-3PC-002", "Safa Digital Print 3-Piece Lawn Suit (Ivory)", "Unstitched Lawn", 3600, 12, 5),
    ("CH-2PC-003", "Meher Pure Chiffon 2-Piece Formal (Maroon)", "Chiffon Formal", 7200, 3, 5),
    ("KT-WHL-004", "Karachi Cotton Wholesale Bale (10 Suits Assorted)", "Wholesale Bale", 28500, 6, 2),
    ("OR-3PC-005", "Zoya Festive Organza 3-Piece (Champagne)", "Festive Organza", 9500, 0, 3),
]

SEED_CUSTOMERS = [
    ("CUST-101", "Ayesha Boutique", "+92-300-5551010", 60000, 12000, "Repeat retail buyer, prefers COD"),
    ("CUST-102", "Bilal Fabrics Wholesale", "+92-321-5552020", 100000, 88000, "Near credit limit; 1 overdue invoice"),
    ("CUST-103", "Hina Retail", "+92-333-5553030", 30000, 0, "New WhatsApp buyer"),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH, reset: bool = False) -> None:
    conn = get_connection(db_path)
    cur = conn.cursor()
    if reset:
        for table in ("audit_log", "followups", "approval_queue", "orders", "customers", "products"):
            cur.execute(f"DROP TABLE IF EXISTS {table}")

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS products (
            sku TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit_price_pkr INTEGER NOT NULL,
            stock_qty INTEGER NOT NULL,
            reorder_level INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS customers (
            customer_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            credit_limit_pkr INTEGER NOT NULL,
            outstanding_balance_pkr INTEGER NOT NULL,
            notes TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_price_pkr INTEGER NOT NULL,
            discount_pct REAL NOT NULL DEFAULT 0.0,
            total_pkr INTEGER NOT NULL,
            status TEXT NOT NULL,
            payment_status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(customer_id) REFERENCES customers(customer_id),
            FOREIGN KEY(sku) REFERENCES products(sku)
        );

        CREATE TABLE IF NOT EXISTS approval_queue (
            approval_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            action_type TEXT NOT NULL,
            risk_reason TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING',
            owner_note TEXT,
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );

        CREATE TABLE IF NOT EXISTS followups (
            followup_id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            amount_due_pkr INTEGER NOT NULL,
            due_at TEXT NOT NULL,
            channel TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'SCHEDULED',
            message_preview TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trace_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            customer_id TEXT,
            verdict TEXT NOT NULL,
            details_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )

    existing = cur.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if existing == 0:
        cur.executemany(
            "INSERT INTO products (sku, name, category, unit_price_pkr, stock_qty, reorder_level) VALUES (?, ?, ?, ?, ?, ?)",
            SEED_PRODUCTS,
        )
        cur.executemany(
            "INSERT INTO customers (customer_id, name, phone, credit_limit_pkr, outstanding_balance_pkr, notes) VALUES (?, ?, ?, ?, ?, ?)",
            SEED_CUSTOMERS,
        )
        now = utc_now()
        due = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur.execute(
            """
            INSERT INTO orders (order_id, customer_id, sku, qty, unit_price_pkr, discount_pct, total_pkr, status, payment_status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("ORD-9001", "CUST-102", "KT-WHL-004", 2, 28500, 0.0, 57000, "CONFIRMED", "OVERDUE", now),
        )
        cur.execute(
            """
            INSERT INTO followups (followup_id, customer_id, order_id, amount_due_pkr, due_at, channel, status, message_preview, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "FUP-5001",
                "CUST-102",
                "ORD-9001",
                57000,
                due,
                "WhatsApp",
                "SCHEDULED",
                "Assalam-o-Alaikum Bilal Fabrics, reminder for Order ORD-9001 balance PKR 57,000.",
                now,
            ),
        )

    conn.commit()
    conn.close()


def fetch_products(db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM products ORDER BY sku").fetchall()]
    conn.close()
    return rows


def get_product_by_sku(sku: str, db_path: Path | str = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM products WHERE UPPER(sku) = UPPER(?)", (sku.strip(),)).fetchone()
    conn.close()
    return dict(row) if row else None


def search_products(query: str, db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    q = f"%{query.strip().lower()}%"
    conn = get_connection(db_path)
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM products WHERE LOWER(sku) LIKE ? OR LOWER(name) LIKE ? OR LOWER(category) LIKE ? ORDER BY sku",
            (q, q, q),
        ).fetchall()
    ]
    conn.close()
    return rows


def get_customer(customer_id: str, db_path: Path | str = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM customers WHERE customer_id = ?", (customer_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def fetch_customers(db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM customers ORDER BY customer_id").fetchall()]
    conn.close()
    return rows


def get_order(order_id: str, db_path: Path | str = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM orders WHERE UPPER(order_id) = UPPER(?)", (order_id.strip(),)).fetchone()
    conn.close()
    return dict(row) if row else None


def fetch_orders(db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM orders ORDER BY created_at DESC").fetchall()]
    conn.close()
    return rows


def create_order(
    customer_id: str,
    sku: str,
    qty: int,
    discount_pct: float = 0.0,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    conn = get_connection(db_path)
    cur = conn.cursor()
    prod = cur.execute("SELECT * FROM products WHERE UPPER(sku) = UPPER(?)", (sku,)).fetchone()
    if not prod:
        conn.close()
        raise ValueError(f"Unknown SKU: {sku}")
    if prod["stock_qty"] < qty:
        conn.close()
        raise ValueError(f"Insufficient stock for {prod['sku']}: available={prod['stock_qty']}, requested={qty}")

    unit_price = int(prod["unit_price_pkr"])
    gross = unit_price * qty
    total = int(round(gross * (1.0 - discount_pct / 100.0)))
    count = cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    order_id = f"ORD-{9001 + count}"
    now = utc_now()

    cur.execute("UPDATE products SET stock_qty = stock_qty - ? WHERE sku = ?", (qty, prod["sku"]))
    cur.execute(
        "UPDATE customers SET outstanding_balance_pkr = outstanding_balance_pkr + ? WHERE customer_id = ?",
        (total, customer_id),
    )
    cur.execute(
        """
        INSERT INTO orders (order_id, customer_id, sku, qty, unit_price_pkr, discount_pct, total_pkr, status, payment_status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (order_id, customer_id, prod["sku"], qty, unit_price, discount_pct, total, "CONFIRMED", "UNPAID", now),
    )
    conn.commit()
    order = dict(cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
    conn.close()
    return order


def queue_approval(
    customer_id: str,
    action_type: str,
    risk_reason: str,
    payload: dict[str, Any],
    db_path: Path | str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    conn = get_connection(db_path)
    cur = conn.cursor()
    count = cur.execute("SELECT COUNT(*) FROM approval_queue").fetchone()[0]
    approval_id = f"APR-{1001 + count}"
    now = utc_now()
    cur.execute(
        """
        INSERT INTO approval_queue (approval_id, customer_id, action_type, risk_reason, payload_json, status, created_at)
        VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
        """,
        (approval_id, customer_id, action_type, risk_reason, json.dumps(payload), now),
    )
    conn.commit()
    item = dict(cur.execute("SELECT * FROM approval_queue WHERE approval_id = ?", (approval_id,)).fetchone())
    conn.close()
    return item


def fetch_approvals(db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM approval_queue ORDER BY created_at DESC").fetchall()]
    conn.close()
    return rows


def resolve_approval(
    approval_id: str,
    decision: str,
    owner_note: str = "",
    db_path: Path | str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    decision_norm = decision.upper().strip()
    if decision_norm not in ("APPROVED", "REJECTED"):
        raise ValueError("decision must be APPROVED or REJECTED")

    conn = get_connection(db_path)
    cur = conn.cursor()
    row = cur.execute("SELECT * FROM approval_queue WHERE approval_id = ?", (approval_id,)).fetchone()
    if not row:
        conn.close()
        raise ValueError(f"Approval {approval_id} not found")
    if row["status"] != "PENDING":
        conn.close()
        return dict(row)

    now = utc_now()
    cur.execute(
        "UPDATE approval_queue SET status = ?, owner_note = ?, resolved_at = ? WHERE approval_id = ?",
        (decision_norm, owner_note, now, approval_id),
    )
    conn.commit()

    result_order = None
    if decision_norm == "APPROVED":
        payload = json.loads(row["payload_json"])
        action_type = row["action_type"]
        if action_type in ("DISCOUNT_ORDER", "HIGH_VALUE_ORDER", "CREDIT_OVERRIDE_ORDER"):
            sku = payload.get("sku")
            qty = int(payload.get("qty", 1))
            discount_pct = float(payload.get("discount_pct", 0.0))
            prod = cur.execute("SELECT * FROM products WHERE UPPER(sku) = UPPER(?)", (sku,)).fetchone()
            if prod and prod["stock_qty"] >= qty:
                conn.close()
                result_order = create_order(row["customer_id"], sku, qty, discount_pct, db_path=db_path)
                conn = get_connection(db_path)
                cur = conn.cursor()
        elif action_type == "REFUND_REQUEST" and payload.get("order_id"):
            cur.execute("UPDATE orders SET status = 'REFUNDED', payment_status = 'REFUNDED' WHERE order_id = ?", (payload["order_id"],))
            conn.commit()

    updated = dict(cur.execute("SELECT * FROM approval_queue WHERE approval_id = ?", (approval_id,)).fetchone())
    conn.close()
    if result_order:
        updated["executed_order"] = result_order
    return updated


def schedule_followup(
    customer_id: str,
    order_id: str,
    amount_due_pkr: int,
    message_preview: str,
    days_from_now: int = 1,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    conn = get_connection(db_path)
    cur = conn.cursor()
    count = cur.execute("SELECT COUNT(*) FROM followups").fetchone()[0]
    followup_id = f"FUP-{5001 + count}"
    now = utc_now()
    due_at = (datetime.now(timezone.utc) + timedelta(days=days_from_now)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur.execute(
        """
        INSERT INTO followups (followup_id, customer_id, order_id, amount_due_pkr, due_at, channel, status, message_preview, created_at)
        VALUES (?, ?, ?, ?, ?, 'WhatsApp', 'SCHEDULED', ?, ?)
        """,
        (followup_id, customer_id, order_id, amount_due_pkr, due_at, message_preview, now),
    )
    conn.commit()
    item = dict(cur.execute("SELECT * FROM followups WHERE followup_id = ?", (followup_id,)).fetchone())
    conn.close()
    return item


def fetch_followups(db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM followups ORDER BY created_at DESC").fetchall()]
    conn.close()
    return rows


def log_audit(
    trace_id: str,
    event_type: str,
    verdict: str,
    details: dict[str, Any],
    customer_id: str | None = None,
    db_path: Path | str = DEFAULT_DB_PATH,
) -> None:
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO audit_log (trace_id, event_type, customer_id, verdict, details_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (trace_id, event_type, customer_id, verdict, json.dumps(details), utc_now()),
    )
    conn.commit()
    conn.close()


def fetch_audit_log(limit: int = 30, db_path: Path | str = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = [dict(r) for r in conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
    conn.close()
    return rows
