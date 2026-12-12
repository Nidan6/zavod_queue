"""Бізнес-логіка та робота з базою даних SQLite для системи Zavod Queue."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Generator, List, Optional

DEFAULT_DB_PATH = "zavod_queue.db"

STATUS_PENDING = "pending"
STATUS_READY = "ready"
STATUS_ISSUED = "issued"

STATUS_LABELS = {
    STATUS_PENDING: "Очікує",
    STATUS_READY: "Готово",
    STATUS_ISSUED: "Видано",
}

ALLOWED_TRANSITIONS = {
    STATUS_PENDING: {STATUS_READY},
    STATUS_READY: {STATUS_ISSUED},
    STATUS_ISSUED: set(),
}

VALID_PAYMENT_METHODS = {"cash", "payroll"}

DEFAULT_MENU = [
    ("Борщ український з пампушками", 85.0, 1),
    ("Котлета по-київськи з пюре", 120.0, 1),
    ("Гречка з курячою відбивною", 95.0, 1),
    ("Салат овочевий сезонний", 55.0, 1),
    ("Компот із сухофруктів", 25.0, 1),
    ("Сирники зі сметаною (закінчились)", 75.0, 0),
]


class ValidationError(ValueError):
    """Помилка валідації вхідних даних або бізнес-правил."""


@contextmanager
def get_db(db_path: str = DEFAULT_DB_PATH) -> Generator[sqlite3.Connection, None, None]:
    """Контекстний менеджер для безпечної роботи з SQLite-з'єднанням."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    """Створює таблиці БД та заповнює базове меню, якщо воно порожнє."""
    with get_db(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS menu_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                price REAL NOT NULL CHECK (price >= 0),
                is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1))
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_number INTEGER NOT NULL UNIQUE,
                badge_id TEXT NOT NULL,
                payment_method TEXT NOT NULL CHECK (payment_method IN ('cash', 'payroll')),
                status TEXT NOT NULL DEFAULT 'pending',
                total_amount REAL NOT NULL CHECK (total_amount >= 0),
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                menu_item_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                unit_price REAL NOT NULL CHECK (unit_price >= 0),
                FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
                FOREIGN KEY (menu_item_id) REFERENCES menu_items(id)
            );
            """
        )

        count = conn.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0]
        if count == 0:
            conn.executemany(
                "INSERT INTO menu_items (name, price, is_available) VALUES (?, ?, ?)",
                DEFAULT_MENU,
            )


def list_menu(db_path: str = DEFAULT_DB_PATH, only_available: bool = False) -> List[Dict[str, Any]]:
    """Повертає список страв меню."""
    query = "SELECT id, name, price, is_available FROM menu_items"
    if only_available:
        query += " WHERE is_available = 1"
    query += " ORDER BY id ASC"

    with get_db(db_path) as conn:
        rows = conn.execute(query).fetchall()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "price": float(row["price"]),
            "is_available": bool(row["is_available"]),
        }
        for row in rows
    ]


def _next_ticket_number(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MAX(ticket_number) AS max_ticket FROM orders").fetchone()
    max_ticket = row["max_ticket"]
    return 101 if max_ticket is None else int(max_ticket) + 1


def create_order(
    badge_id: str,
    payment_method: str,
    items: List[Dict[str, Any]],
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    clean_badge = (badge_id or "").strip()
    if payment_method not in VALID_PAYMENT_METHODS:
        raise ValidationError("Непідтримуваний спосіб оплати. Дозволено: 'cash' або 'payroll'.")

    if payment_method == "payroll" and not clean_badge:
        raise ValidationError("Для списання із зарплати обов'язково вкажіть номер перепустки.")

    if not clean_badge:
        clean_badge = "ГІСТЬ"

    if not items or not isinstance(items, list):
        raise ValidationError("Замовлення має містити щонайменше одну страву.")

    validated_items: List[Dict[str, Any]] = []
    total_amount = 0.0

    with get_db(db_path) as conn:
        for entry in items:
            if not isinstance(entry, dict):
                raise ValidationError("Некоректний формат позиції замовлення.")

            menu_item_id = entry.get("menu_item_id")
            quantity = entry.get("quantity")

            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                raise ValidationError("Кількість порцій має бути додатним цілим числом.")

            row = conn.execute(
                "SELECT id, name, price, is_available FROM menu_items WHERE id = ?",
                (menu_item_id,),
            ).fetchone()
            if row is None:
                raise ValidationError(f"Страву з ID={menu_item_id} не знайдено в меню.")
            if not row["is_available"]:
                raise ValidationError(f"Страва «{row['name']}» наразі недоступна для замовлення.")

            unit_price = float(row["price"])
            total_amount += unit_price * quantity
            validated_items.append(
                {
                    "menu_item_id": row["id"],
                    "name": row["name"],
                    "quantity": quantity,
                    "unit_price": unit_price,
                }
            )

        ticket_number = _next_ticket_number(conn)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor = conn.execute(
            """
            INSERT INTO orders (ticket_number, badge_id, payment_method, status, total_amount, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ticket_number, clean_badge, payment_method, STATUS_PENDING, round(total_amount, 2), created_at),
        )
        order_id = int(cursor.lastrowid)

        conn.executemany(
            """
            INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price)
            VALUES (?, ?, ?, ?)
            """,
            [
                (order_id, item["menu_item_id"], item["quantity"], item["unit_price"])
                for item in validated_items
            ],
        )

    return {
        "id": order_id,
        "ticket_number": ticket_number,
        "ticket_code": f"#{ticket_number}",
        "badge_id": clean_badge,
        "payment_method": payment_method,
        "status": STATUS_PENDING,
        "status_label": STATUS_LABELS[STATUS_PENDING],
        "total_amount": round(total_amount, 2),
        "created_at": created_at,
        "items": validated_items,
    }


def list_orders(
    db_path: str = DEFAULT_DB_PATH,
    status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Повертає список замовлень із деталізацією страв для панелі касира."""
    query = "SELECT * FROM orders"
    params: List[Any] = []
    if status:
        query += " WHERE status = ?"
        params.append(status)
    query += " ORDER BY ticket_number DESC"

    with get_db(db_path) as conn:
        order_rows = conn.execute(query, params).fetchall()
        result: List[Dict[str, Any]] = []
        for row in order_rows:
            item_rows = conn.execute(
                """
                SELECT oi.menu_item_id, m.name, oi.quantity, oi.unit_price
                FROM order_items oi
                JOIN menu_items m ON m.id = oi.menu_item_id
                WHERE oi.order_id = ?
                """,
                (row["id"],),
            ).fetchall()
            result.append(
                {
                    "id": row["id"],
                    "ticket_number": row["ticket_number"],
                    "ticket_code": f"#{row['ticket_number']}",
                    "badge_id": row["badge_id"],
                    "payment_method": row["payment_method"],
                    "status": row["status"],
                    "status_label": STATUS_LABELS.get(row["status"], row["status"]),
                    "total_amount": float(row["total_amount"]),
                    "created_at": row["created_at"],
                    "items": [
                        {
                            "menu_item_id": ir["menu_item_id"],
                            "name": ir["name"],
                            "quantity": ir["quantity"],
                            "unit_price": float(ir["unit_price"]),
                        }
                        for ir in item_rows
                    ],
                }
            )
    return result


def update_order_status(
    order_id: int,
    new_status: str,
    db_path: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    """Змінює статус замовлення з перевіркою допустимого переходу."""
    if new_status not in STATUS_LABELS:
        raise ValidationError(f"Невідомий статус замовлення: {new_status}")

    with get_db(db_path) as conn:
        row = conn.execute(
            "SELECT id, ticket_number, status FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        if row is None:
            raise ValidationError(f"Замовлення з ID={order_id} не знайдено.")

        current_status = row["status"]
        if new_status not in ALLOWED_TRANSITIONS.get(current_status, set()):
            raise ValidationError(
                f"Недозволений перехід статусу: '{current_status}' → '{new_status}'."
            )

        conn.execute(
            "UPDATE orders SET status = ? WHERE id = ?",
            (new_status, order_id),
        )

    return {
        "id": order_id,
        "ticket_number": row["ticket_number"],
        "ticket_code": f"#{row['ticket_number']}",
        "previous_status": current_status,
        "status": new_status,
        "status_label": STATUS_LABELS[new_status],
    }


def get_payroll_report(db_path: str = DEFAULT_DB_PATH) -> Dict[str, Any]:
    """Формує звіт списань із зарплати для бухгалтерії за номерами перепусток."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                badge_id,
                COUNT(*) AS orders_count,
                ROUND(SUM(total_amount), 2) AS total_deduction
            FROM orders
            WHERE payment_method = 'payroll'
            GROUP BY badge_id
            ORDER BY badge_id ASC
            """
        ).fetchall()

    entries = [
        {
            "badge_id": row["badge_id"],
            "orders_count": int(row["orders_count"]),
            "total_deduction": float(row["total_deduction"]),
        }
        for row in rows
    ]
    grand_total = round(sum(e["total_deduction"] for e in entries), 2)
    return {
        "entries": entries,
        "employees_count": len(entries),
        "grand_total": grand_total,
    }
