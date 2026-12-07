"""Optional Bothost bridge; never accepts a Flowwow API token."""
import asyncio
import html
import hmac
import os
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

REDIRECT = os.environ.get("MCP_REDIRECT_URI", "")
_pending = queue.Queue(maxsize=1)
_lock = threading.Lock()
_active = threading.Event()
_expected_state = ''

class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # OAuth codes must never appear in access logs.

    def do_GET(self):
        parsed = urlsplit(self.path)
        status = 404
        message = "Not found"
        if parsed.path == "/oauth/callback":
            params = parse_qs(parsed.query)
            code = params.get("code", [""])[0]
            state = params.get("state", [""])[0]
            if _active.is_set() and code and state and hmac.compare_digest(state, _expected_state):
                try:
                    _pending.put_nowait((code, state))
                    status, message = 200, "Return to Telegram to check authorization."
                except queue.Full:
                    status, message = 409, "Authorization already pending."
            else:
                status, message = 400, "No active authorization or authorization denied."
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(message.encode())

def start():
    if not REDIRECT:
        return
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("MCP_PORT", "3000"))), Callback)
    threading.Thread(target=server.serve_forever, daemon=True).start()

def launch(send, directory, tool=None, limit=5, shops_provider=None):
    if not REDIRECT:
        send("MCP не настроен: отсутствует MCP_REDIRECT_URI.")
        return
    if not _lock.acquire(blocking=False):
        send("Другая операция MCP уже выполняется.")
        return

    def worker():
        try:
            from flowwow_mcp import DiskStorage, run
            while not _pending.empty():
                _pending.get_nowait()

            async def redirect(url):
                global _expected_state
                _expected_state = parse_qs(urlsplit(url).query).get('state', [''])[0]
                if not _expected_state:
                    raise RuntimeError('Missing OAuth state')
                _active.set()
                send("Откройте страницу Flowwow: " + html.escape(url))

            async def callback():
                return await asyncio.to_thread(_pending.get, True, 180)

            async def execute():
                storage = DiskStorage(directory)
                schema = await run(storage, REDIRECT, redirect, callback)
                _active.clear()
                if tool is None:
                    return "Доступные инструменты: " + ", ".join(schema)
                if tool not in schema:
                    raise RuntimeError("Tool unavailable")
                props = schema[tool].get("properties", {})
                required = schema[tool].get("required", [])
                args = {}
                if "shop_id" in props:
                    shops = await asyncio.to_thread(shops_provider) if shops_provider else {}
                    if len(shops) != 1:
                        return "Для MCP необходим один однозначно определённый магазин."
                    args["shop_id"] = int(next(iter(shops)))
                if "page" in props:
                    args["page"] = 0
                if tool == "audit_product_catalog" and "limit" in props:
                    args["limit"] = 100
                if tool == "find_low_stock_products":
                    candidates = [k for k in props if k in ("threshold", "max_stock", "max_quantity", "stock_threshold", "stock_limit", "max_stock_quantity")]
                    if len(candidates) != 1:
                        return "Инструмент: " + tool + "\nСхема параметров:\n" + __import__("json").dumps(schema[tool], ensure_ascii=False)[:2800]
                    args[candidates[0]] = limit
                if any(k not in args for k in required):
                    return "Инструмент: " + tool + "\nОбязательные параметры: " + ", ".join(required) + "\nСхема параметров:\n" + __import__("json").dumps(schema[tool], ensure_ascii=False)[:2800]
                result = await run(storage, REDIRECT, redirect, callback, tool, args)
                return result

            result = asyncio.run(asyncio.wait_for(execute(), timeout=240))
            if isinstance(result, dict):
                from mcp_format import render
                for message in render(result, tool, limit):
                    send(message)
            else:
                send(html.escape(result))
        except Exception as exc:
            send("MCP: операция не выполнена. Тип ошибки: " + html.escape(type(exc).__name__))
        finally:
            _active.clear()
            _lock.release()

    threading.Thread(target=worker, daemon=True).start()
