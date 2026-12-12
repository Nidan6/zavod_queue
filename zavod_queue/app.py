from __future__ import annotations

import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict
from urllib.parse import parse_qs, urlparse

import service

import threading
import webbrowser

BASE_DIR = Path(__file__).resolve().parent
STATIC_INDEX = BASE_DIR / "static" / "index.html"
DB_PATH = os.environ.get("ZAVOD_QUEUE_DB", str(BASE_DIR / service.DEFAULT_DB_PATH))


class ZavodQueueHandler(BaseHTTPRequestHandler):

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_bytes: bytes, status: int = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise service.ValidationError("Некоректний JSON у тілі запиту.") from exc
        if not isinstance(data, dict):
            raise service.ValidationError("Тіло запиту має бути JSON-об'єктом.")
        return data

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            if STATIC_INDEX.exists():
                self._send_html(STATIC_INDEX.read_bytes())
            else:
                self._send_json({"error": "Файл інтерфейсу не знайдено."}, HTTPStatus.NOT_FOUND)
            return

        if path == "/api/menu":
            only_available = params.get("available", ["0"])[0] in ("1", "true", "yes")
            self._send_json({"items": service.list_menu(DB_PATH, only_available=only_available)})
            return

        if path == "/api/orders":
            status_filter = params.get("status", [None])[0]
            self._send_json({"orders": service.list_orders(DB_PATH, status=status_filter)})
            return

        if path == "/api/reports/payroll":
            self._send_json(service.get_payroll_report(DB_PATH))
            return

        self._send_json({"error": "Маршрут не знайдено."}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/orders":
                data = self._read_json_body()
                order = service.create_order(
                    badge_id=str(data.get("badge_id", "")),
                    payment_method=str(data.get("payment_method", "payroll")),
                    items=data.get("items", []),
                    db_path=DB_PATH,
                )
                self._send_json(order, HTTPStatus.CREATED)
                return

            if path.startswith("/api/orders/") and path.endswith("/status"):
                parts = path.strip("/").split("/")
                if len(parts) != 4 or not parts[2].isdigit():
                    self._send_json({"error": "Некоректний ID замовлення."}, HTTPStatus.BAD_REQUEST)
                    return
                order_id = int(parts[2])
                data = self._read_json_body()
                updated = service.update_order_status(
                    order_id=order_id,
                    new_status=str(data.get("status", "")),
                    db_path=DB_PATH,
                )
                self._send_json(updated)
                return

            self._send_json({"error": "Маршрут не знайдено."}, HTTPStatus.NOT_FOUND)
        except service.ValidationError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # pragma: no cover
            self._send_json({"error": f"Внутрішня помилка сервера: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        print(f"[Zavod Queue] {self.address_string()} - {format % args}")


def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    service.init_db(DB_PATH)
    server = ThreadingHTTPServer((host, port), ZavodQueueHandler)
    url = f"http://{host}:{port}"
    print(f"Zavod Queue запущено: {url}")
    threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер зупинено.")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
