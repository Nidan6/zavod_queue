"""Автоматизовані тести для бізнес-логіки Zavod Queue (unittest)."""

from __future__ import annotations

import os
import tempfile
import unittest

import service


class TestZavodQueueService(unittest.TestCase):
    """Перевірка основних 5 функцій, крайових випадків та регресійних виправлень."""

    def setUp(self) -> None:
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        service.init_db(self.db_path)

    def tearDown(self) -> None:
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_01_list_menu_filters_available_items(self) -> None:
        all_items = service.list_menu(self.db_path, only_available=False)
        available_items = service.list_menu(self.db_path, only_available=True)

        self.assertEqual(len(all_items), 6)
        self.assertEqual(len(available_items), 5)
        self.assertTrue(all(item["is_available"] for item in available_items))

    def test_02_create_order_generates_sequential_tickets(self) -> None:
        order1 = service.create_order(
            badge_id="EMP-101",
            payment_method="payroll",
            items=[{"menu_item_id": 1, "quantity": 1}, {"menu_item_id": 5, "quantity": 2}],
            db_path=self.db_path,
        )
        order2 = service.create_order(
            badge_id="",
            payment_method="cash",
            items=[{"menu_item_id": 2, "quantity": 1}],
            db_path=self.db_path,
        )

        self.assertEqual(order1["ticket_code"], "#101")
        self.assertAlmostEqual(order1["total_amount"], 135.0)
        self.assertEqual(order1["status"], service.STATUS_PENDING)

        self.assertEqual(order2["ticket_code"], "#102")
        self.assertEqual(order2["badge_id"], "ГІСТЬ")
        self.assertAlmostEqual(order2["total_amount"], 120.0)

    def test_03_payroll_requires_badge_id(self) -> None:
        with self.assertRaises(service.ValidationError):
            service.create_order(
                badge_id="   ",
                payment_method="payroll",
                items=[{"menu_item_id": 1, "quantity": 1}],
                db_path=self.db_path,
            )

    def test_04_regression_rejects_non_positive_quantity_and_unavailable_dish(self) -> None:
        """Регресійний тест виправленої помилки ШІ: quantity <= 0 та is_available = 0."""
        with self.assertRaises(service.ValidationError):
            service.create_order(
                badge_id="EMP-202",
                payment_method="payroll",
                items=[{"menu_item_id": 1, "quantity": 0}],
                db_path=self.db_path,
            )

        with self.assertRaises(service.ValidationError):
            service.create_order(
                badge_id="EMP-202",
                payment_method="payroll",
                items=[{"menu_item_id": 1, "quantity": -2}],
                db_path=self.db_path,
            )

        # ID=6 у базовому меню має is_available = 0 (страва закінчилась)
        with self.assertRaises(service.ValidationError):
            service.create_order(
                badge_id="EMP-202",
                payment_method="payroll",
                items=[{"menu_item_id": 6, "quantity": 1}],
                db_path=self.db_path,
            )

    def test_05_cashier_status_transitions_and_guard(self) -> None:
        order = service.create_order(
            badge_id="EMP-303",
            payment_method="cash",
            items=[{"menu_item_id": 3, "quantity": 1}],
            db_path=self.db_path,
        )

        # Спроба перестрибнути одразу в 'issued' має бути заблокована
        with self.assertRaises(service.ValidationError):
            service.update_order_status(order["id"], service.STATUS_ISSUED, db_path=self.db_path)

        ready = service.update_order_status(order["id"], service.STATUS_READY, db_path=self.db_path)
        self.assertEqual(ready["status"], service.STATUS_READY)

        issued = service.update_order_status(order["id"], service.STATUS_ISSUED, db_path=self.db_path)
        self.assertEqual(issued["status"], service.STATUS_ISSUED)

    def test_06_payroll_report_aggregates_only_payroll_orders(self) -> None:
        service.create_order(
            badge_id="EMP-101",
            payment_method="payroll",
            items=[{"menu_item_id": 1, "quantity": 1}],  # 85.0
            db_path=self.db_path,
        )
        service.create_order(
            badge_id="EMP-101",
            payment_method="payroll",
            items=[{"menu_item_id": 4, "quantity": 1}],  # 55.0
            db_path=self.db_path,
        )
        service.create_order(
            badge_id="EMP-505",
            payment_method="cash",
            items=[{"menu_item_id": 2, "quantity": 1}],  # готівка не входить у звіт
            db_path=self.db_path,
        )

        report = service.get_payroll_report(self.db_path)
        self.assertEqual(report["employees_count"], 1)
        self.assertAlmostEqual(report["grand_total"], 140.0)
        self.assertEqual(report["entries"][0]["badge_id"], "EMP-101")
        self.assertEqual(report["entries"][0]["orders_count"], 2)


if __name__ == "__main__":
    unittest.main()
