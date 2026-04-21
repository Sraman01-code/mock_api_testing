#!/usr/bin/env python3
"""Zero-dependency offline REST API for local API client testing."""

from __future__ import annotations

import argparse
import json
import re
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


TOKEN = "offline-demo-token"
MAX_BODY_BYTES = 1_048_576


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def seed() -> dict:
    return {
        "started_at": now(),
        "users": [
            {"id": 1, "name": "Ava Admin", "email": "admin@example.com", "password": "password123", "role": "admin", "active": True, "created_at": "2026-01-10T09:00:00Z"},
            {"id": 2, "name": "Demo User", "email": "demo@example.com", "password": "password123", "role": "user", "active": True, "created_at": "2026-01-12T11:30:00Z"},
        ],
        "products": [
            {"id": 1, "sku": "NB-13-PRO", "name": "Notebook Pro 13", "price": 1299.00, "stock": 12, "tags": ["hardware", "laptop"], "created_at": "2026-02-01T10:15:00Z"},
            {"id": 2, "sku": "KB-MECH-01", "name": "Mechanical Keyboard", "price": 149.99, "stock": 42, "tags": ["hardware", "accessory"], "created_at": "2026-02-02T14:20:00Z"},
            {"id": 3, "sku": "API-SUB-BASIC", "name": "Basic API Plan", "price": 29.00, "stock": 999, "tags": ["software", "subscription"], "created_at": "2026-02-03T08:45:00Z"},
        ],
        "orders": [
            {"id": 1, "user_id": 2, "items": [{"product_id": 2, "quantity": 1, "unit_price": 149.99}], "total": 149.99, "status": "paid", "created_at": "2026-03-05T16:00:00Z"}
        ],
        "next_ids": {"users": 3, "products": 4, "orders": 2},
    }


DB = seed()


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def public_user(user: dict) -> dict:
    clean = dict(user)
    clean.pop("password", None)
    return clean


def find(collection: str, item_id: int) -> dict | None:
    return next((item for item in DB[collection] if item["id"] == item_id), None)


def next_id(collection: str) -> int:
    value = DB["next_ids"][collection]
    DB["next_ids"][collection] += 1
    return value


def first(query: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    values = query.get(key)
    return values[0] if values else default


def as_bool(value: str) -> bool | None:
    lowered = value.lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    return None


def page(items: list[dict], query: dict[str, list[str]]) -> dict:
    try:
        limit = min(max(int(first(query, "limit", str(len(items))) or 0), 0), 100)
        offset = max(int(first(query, "offset", "0") or 0), 0)
    except ValueError:
        raise ApiError(400, "invalid_pagination", "limit and offset must be integers")
    total = len(items)
    rows = items[offset : offset + limit]
    return {"data": rows, "meta": {"total": total, "limit": limit, "offset": offset, "count": len(rows)}}


class Handler(BaseHTTPRequestHandler):
    server_version = "OfflineMockAPI/1.0"

    def do_OPTIONS(self) -> None:
        self.request_id = self.headers.get("X-Request-Id", str(uuid.uuid4()))
        self.send_response(204)
        self.cors()
        self.send_header("X-Request-Id", self.request_id)
        self.end_headers()

    def do_GET(self) -> None:
        self.dispatch()

    def do_POST(self) -> None:
        self.dispatch()

    def do_PUT(self) -> None:
        self.dispatch()

    def do_PATCH(self) -> None:
        self.dispatch()

    def do_DELETE(self) -> None:
        self.dispatch()

    def log_message(self, fmt: str, *args) -> None:
        print(f"{self.address_string()} - [{self.log_date_time_string()}] {fmt % args}")

    def dispatch(self) -> None:
        self.request_id = self.headers.get("X-Request-Id", str(uuid.uuid4()))
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") if parsed.path != "/" else "/"
        query = parse_qs(parsed.query, keep_blank_values=True)
        method = self.command.upper()

        try:
            if method == "GET" and path in {"/", "/docs"}:
                self.html(200, docs())
            elif method == "GET" and path == "/openapi.json":
                self.json(200, openapi())
            elif method == "GET" and path == "/api/health":
                self.json(200, {"status": "ok", "service": "offline-mock-api", "started_at": DB["started_at"], "time": now()})
            elif path == "/api/echo" and method in {"GET", "POST"}:
                body = self.read_json() if method == "POST" else None
                simple_query = {key: values[0] if len(values) == 1 else values for key, values in query.items()}
                self.json(200, {"method": method, "path": path, "query": simple_query, "headers": dict(self.headers.items()), "body": body, "request_id": self.request_id})
            elif method == "GET" and path == "/api/delay":
                self.delay(query)
            elif method == "GET" and path == "/api/error":
                self.forced_error(query)
            elif method == "POST" and path == "/api/auth/login":
                self.login()
            elif path == "/api/users" or path.startswith("/api/users/"):
                self.auth()
                self.users(method, path, query)
            elif path == "/api/products" or path.startswith("/api/products/"):
                if method != "GET":
                    self.auth()
                self.products(method, path, query)
            elif path == "/api/orders" or path.startswith("/api/orders/"):
                self.auth()
                self.orders(method, path, query)
            else:
                raise ApiError(404, "not_found", f"No route for {method} {path}")
        except ApiError as error:
            self.error(error.status, error.code, error.message)
        except Exception as error:
            self.error(500, "internal_error", str(error))

    def login(self) -> None:
        body = self.read_json()
        email = str(body.get("email", "")).lower()
        password = str(body.get("password", ""))
        user = next((u for u in DB["users"] if u["email"].lower() == email and u["password"] == password), None)
        if not user:
            raise ApiError(401, "invalid_credentials", "Email or password is incorrect")
        self.json(200, {"access_token": TOKEN, "token_type": "Bearer", "expires_in": 3600, "user": public_user(user)})

    def users(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        item_id = self.path_id(path, "/api/users")
        if item_id is None:
            if method == "GET":
                users = [public_user(u) for u in DB["users"]]
                role = first(query, "role")
                search = (first(query, "search", "") or "").lower()
                if role:
                    users = [u for u in users if u["role"] == role]
                if search:
                    users = [u for u in users if search in u["name"].lower() or search in u["email"].lower()]
                self.json(200, page(users, query))
            elif method == "POST":
                body = self.read_json()
                name = self.required(body, "name")
                email = self.required(body, "email").lower()
                password = self.required(body, "password")
                role = str(body.get("role", "user"))
                if role not in {"admin", "user"}:
                    raise ApiError(400, "invalid_role", "role must be admin or user")
                if any(u["email"].lower() == email for u in DB["users"]):
                    raise ApiError(409, "email_exists", "A user with this email already exists")
                user = {"id": next_id("users"), "name": name, "email": email, "password": password, "role": role, "active": bool(body.get("active", True)), "created_at": now()}
                DB["users"].append(user)
                self.json(201, public_user(user))
            else:
                raise ApiError(405, "method_not_allowed", f"{method} is not allowed for /api/users")
            return

        user = find("users", item_id)
        if not user:
            raise ApiError(404, "user_not_found", f"User {item_id} was not found")
        if method == "GET":
            self.json(200, public_user(user))
        elif method in {"PUT", "PATCH"}:
            body = self.read_json()
            for key in ("name", "password"):
                if key in body:
                    user[key] = self.non_empty(body[key], key)
            if "email" in body:
                email = self.non_empty(body["email"], "email").lower()
                if any(u["id"] != item_id and u["email"].lower() == email for u in DB["users"]):
                    raise ApiError(409, "email_exists", "A user with this email already exists")
                user["email"] = email
            if "role" in body:
                if body["role"] not in {"admin", "user"}:
                    raise ApiError(400, "invalid_role", "role must be admin or user")
                user["role"] = body["role"]
            if "active" in body:
                user["active"] = bool(body["active"])
            self.json(200, public_user(user))
        elif method == "DELETE":
            DB["users"] = [u for u in DB["users"] if u["id"] != item_id]
            self.json(200, {"deleted": True, "id": item_id})
        else:
            raise ApiError(405, "method_not_allowed", f"{method} is not allowed for /api/users/{item_id}")

    def products(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        item_id = self.path_id(path, "/api/products")
        if item_id is None:
            if method == "GET":
                products = deepcopy(DB["products"])
                q = (first(query, "q", "") or "").lower()
                tag = first(query, "tag")
                in_stock = first(query, "in_stock")
                if q:
                    products = [p for p in products if q in p["name"].lower() or q in p["sku"].lower()]
                if tag:
                    products = [p for p in products if tag in p["tags"]]
                if in_stock is not None:
                    parsed = as_bool(in_stock)
                    if parsed is None:
                        raise ApiError(400, "invalid_filter", "in_stock must be true or false")
                    products = [p for p in products if (p["stock"] > 0) == parsed]
                self.json(200, page(products, query))
            elif method == "POST":
                product = self.build_product(self.read_json())
                DB["products"].append(product)
                self.json(201, product)
            else:
                raise ApiError(405, "method_not_allowed", f"{method} is not allowed for /api/products")
            return

        product = find("products", item_id)
        if not product:
            raise ApiError(404, "product_not_found", f"Product {item_id} was not found")
        if method == "GET":
            self.json(200, product)
        elif method in {"PUT", "PATCH"}:
            body = self.read_json()
            if "name" in body:
                product["name"] = self.non_empty(body["name"], "name")
            if "sku" in body:
                sku = self.non_empty(body["sku"], "sku")
                if any(p["id"] != item_id and p["sku"].lower() == sku.lower() for p in DB["products"]):
                    raise ApiError(409, "sku_exists", "A product with this SKU already exists")
                product["sku"] = sku
            if "price" in body:
                product["price"] = self.number(body["price"], "price")
            if "stock" in body:
                product["stock"] = self.integer(body["stock"], "stock")
            if "tags" in body:
                if not isinstance(body["tags"], list) or not all(isinstance(tag, str) for tag in body["tags"]):
                    raise ApiError(400, "invalid_tags", "tags must be an array of strings")
                product["tags"] = body["tags"]
            self.json(200, product)
        elif method == "DELETE":
            DB["products"] = [p for p in DB["products"] if p["id"] != item_id]
            self.json(200, {"deleted": True, "id": item_id})
        else:
            raise ApiError(405, "method_not_allowed", f"{method} is not allowed for /api/products/{item_id}")

    def orders(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        item_id = self.path_id(path, "/api/orders")
        if item_id is None:
            if method == "GET":
                orders = deepcopy(DB["orders"])
                status = first(query, "status")
                user_id = first(query, "user_id")
                if status:
                    orders = [o for o in orders if o["status"] == status]
                if user_id:
                    try:
                        uid = int(user_id)
                    except ValueError:
                        raise ApiError(400, "invalid_filter", "user_id must be an integer")
                    orders = [o for o in orders if o["user_id"] == uid]
                self.json(200, page(orders, query))
            elif method == "POST":
                order = self.create_order(self.read_json())
                DB["orders"].append(order)
                self.json(201, order)
            else:
                raise ApiError(405, "method_not_allowed", f"{method} is not allowed for /api/orders")
            return

        order = find("orders", item_id)
        if not order:
            raise ApiError(404, "order_not_found", f"Order {item_id} was not found")
        if method == "GET":
            self.json(200, order)
        elif method in {"PUT", "PATCH"}:
            status = str(self.read_json().get("status", order["status"]))
            if status not in {"pending", "paid", "shipped", "cancelled"}:
                raise ApiError(400, "invalid_status", "status must be pending, paid, shipped, or cancelled")
            order["status"] = status
            self.json(200, order)
        elif method == "DELETE":
            DB["orders"] = [o for o in DB["orders"] if o["id"] != item_id]
            self.json(200, {"deleted": True, "id": item_id})
        else:
            raise ApiError(405, "method_not_allowed", f"{method} is not allowed for /api/orders/{item_id}")

    def create_order(self, body: dict) -> dict:
        try:
            user_id = int(body.get("user_id"))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_user_id", "user_id is required and must be an integer")
        if not find("users", user_id):
            raise ApiError(404, "user_not_found", f"User {user_id} was not found")
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise ApiError(400, "invalid_items", "items must be a non-empty array")
        order_items = []
        total = 0.0
        for item in items:
            if not isinstance(item, dict):
                raise ApiError(400, "invalid_item", "Each item must be an object")
            try:
                product_id = int(item.get("product_id"))
                quantity = int(item.get("quantity"))
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_item", "product_id and quantity must be integers")
            if quantity <= 0:
                raise ApiError(400, "invalid_quantity", "quantity must be greater than zero")
            product = find("products", product_id)
            if not product:
                raise ApiError(404, "product_not_found", f"Product {product_id} was not found")
            if product["stock"] < quantity:
                raise ApiError(409, "insufficient_stock", f"Product {product_id} has only {product['stock']} in stock")
            product["stock"] -= quantity
            total += product["price"] * quantity
            order_items.append({"product_id": product_id, "quantity": quantity, "unit_price": product["price"]})
        return {"id": next_id("orders"), "user_id": user_id, "items": order_items, "total": round(total, 2), "status": str(body.get("status", "pending")), "created_at": now()}

    def build_product(self, body: dict) -> dict:
        sku = self.required(body, "sku")
        if any(p["sku"].lower() == sku.lower() for p in DB["products"]):
            raise ApiError(409, "sku_exists", "A product with this SKU already exists")
        tags = body.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ApiError(400, "invalid_tags", "tags must be an array of strings")
        return {"id": next_id("products"), "sku": sku, "name": self.required(body, "name"), "price": self.number(body.get("price"), "price"), "stock": self.integer(body.get("stock", 0), "stock"), "tags": tags, "created_at": now()}

    def delay(self, query: dict[str, list[str]]) -> None:
        try:
            ms = int(first(query, "ms", "1000") or "1000")
        except ValueError:
            raise ApiError(400, "invalid_delay", "ms must be an integer")
        if ms < 0 or ms > 5000:
            raise ApiError(400, "invalid_delay", "ms must be between 0 and 5000")
        time.sleep(ms / 1000)
        self.json(200, {"waited_ms": ms, "time": now()})

    def forced_error(self, query: dict[str, list[str]]) -> None:
        try:
            status = int(first(query, "code", "500") or "500")
        except ValueError:
            raise ApiError(400, "invalid_status", "code must be an integer")
        if status < 400 or status > 599:
            raise ApiError(400, "invalid_status", "code must be between 400 and 599")
        raise ApiError(status, "forced_error", first(query, "message", "Forced error") or "Forced error")

    def path_id(self, path: str, prefix: str) -> int | None:
        if path == prefix:
            return None
        match = re.fullmatch(rf"{re.escape(prefix)}/(\d+)", path)
        if not match:
            raise ApiError(404, "not_found", f"No resource found at {path}")
        return int(match.group(1))

    def auth(self) -> None:
        if self.headers.get("Authorization", "") != f"Bearer {TOKEN}":
            raise ApiError(401, "unauthorized", "Use Authorization: Bearer offline-demo-token")

    def read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ApiError(400, "invalid_content_length", "Content-Length must be an integer")
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "payload_too_large", "Request body must be 1 MB or smaller")
        try:
            data = json.loads((self.rfile.read(length) if length else b"{}").decode("utf-8") or "{}")
        except json.JSONDecodeError as error:
            raise ApiError(400, "invalid_json", error.msg)
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "Request body must be a JSON object")
        return data

    def required(self, body: dict, key: str) -> str:
        if key not in body:
            raise ApiError(400, "missing_field", f"{key} is required")
        return self.non_empty(body[key], key)

    def non_empty(self, value: object, key: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ApiError(400, "invalid_field", f"{key} must be a non-empty string")
        return value.strip()

    def number(self, value: object, key: str) -> float:
        try:
            result = round(float(value), 2)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_number", f"{key} must be a number")
        if result < 0:
            raise ApiError(400, "invalid_number", f"{key} cannot be negative")
        return result

    def integer(self, value: object, key: str) -> int:
        try:
            result = int(value)
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_integer", f"{key} must be an integer")
        if result < 0:
            raise ApiError(400, "invalid_integer", f"{key} cannot be negative")
        return result

    def json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Request-Id", self.request_id)
        self.end_headers()
        self.wfile.write(body)

    def html(self, status: int, payload: str) -> None:
        body = payload.encode("utf-8")
        self.send_response(status)
        self.cors()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-Id", self.request_id)
        self.end_headers()
        self.wfile.write(body)

    def error(self, status: int, code: str, message: str) -> None:
        self.json(status, {"error": {"code": code, "message": message, "request_id": self.request_id}})

    def cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Request-Id")
        self.send_header("Access-Control-Expose-Headers", "X-Request-Id")


def docs() -> str:
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Offline Mock API</title>
  <style>
    body { font-family: Arial, sans-serif; max-width: 960px; margin: 40px auto; padding: 0 20px; line-height: 1.5; color: #202124; }
    code, pre { background: #f5f7fa; border: 1px solid #d7dde8; border-radius: 6px; }
    code { padding: 2px 5px; }
    pre { padding: 14px; overflow: auto; }
    table { border-collapse: collapse; width: 100%; margin: 20px 0; }
    th, td { border: 1px solid #d7dde8; padding: 8px; text-align: left; vertical-align: top; }
    th { background: #eef2f7; }
  </style>
</head>
<body>
  <h1>Offline Mock API</h1>
  <p>Base URL: <code>http://127.0.0.1:8000</code></p>
  <p>OpenAPI import URL: <code>http://127.0.0.1:8000/openapi.json</code></p>
  <p>Login with <code>admin@example.com</code> / <code>password123</code>. Use <code>Authorization: Bearer offline-demo-token</code> for protected endpoints.</p>
  <table>
    <thead><tr><th>Method</th><th>Endpoint</th><th>Purpose</th></tr></thead>
    <tbody>
      <tr><td>GET</td><td><code>/api/health</code></td><td>Health check.</td></tr>
      <tr><td>POST</td><td><code>/api/auth/login</code></td><td>Return bearer token.</td></tr>
      <tr><td>GET/POST</td><td><code>/api/echo</code></td><td>Inspect headers, query, and JSON body.</td></tr>
      <tr><td>GET</td><td><code>/api/delay?ms=1000</code></td><td>Test timeouts and loading states.</td></tr>
      <tr><td>GET</td><td><code>/api/error?code=500</code></td><td>Force JSON error responses.</td></tr>
      <tr><td>GET</td><td><code>/api/products?q=keyboard&amp;in_stock=true</code></td><td>Public list with filters.</td></tr>
      <tr><td>GET/POST</td><td><code>/api/users</code></td><td>Protected user collection.</td></tr>
      <tr><td>GET/PATCH/DELETE</td><td><code>/api/users/{id}</code></td><td>Protected user resource.</td></tr>
      <tr><td>GET/POST</td><td><code>/api/orders</code></td><td>Protected order collection.</td></tr>
      <tr><td>GET/PATCH/DELETE</td><td><code>/api/orders/{id}</code></td><td>Protected order resource.</td></tr>
    </tbody>
  </table>
  <h2>Login Body</h2>
  <pre>{
  "email": "admin@example.com",
  "password": "password123"
}</pre>
  <h2>Create Order Body</h2>
  <pre>{
  "user_id": 2,
  "items": [
    { "product_id": 1, "quantity": 1 },
    { "product_id": 2, "quantity": 2 }
  ]
}</pre>
</body>
</html>
"""


def operation(summary: str, secured: bool = False, body_ref: str | None = None) -> dict:
    result = {"summary": summary, "responses": {"200": {"description": "OK"}, "400": {"description": "Bad request"}, "404": {"description": "Not found"}}}
    if secured:
        result["security"] = [{"BearerAuth": []}]
        result["responses"]["401"] = {"description": "Unauthorized"}
    if body_ref:
        result["requestBody"] = {
            "required": True,
            "content": {"application/json": {"schema": {"$ref": body_ref}}},
        }
    return result


def openapi() -> dict:
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Offline Mock API",
            "version": "1.0.0",
            "description": "Local REST API for testing API clients without internet access.",
        },
        "servers": [{"url": "http://127.0.0.1:8000"}],
        "components": {
            "securitySchemes": {"BearerAuth": {"type": "http", "scheme": "bearer"}},
            "schemas": {
                "Login": {
                    "type": "object",
                    "required": ["email", "password"],
                    "properties": {
                        "email": {"type": "string", "example": "admin@example.com"},
                        "password": {"type": "string", "example": "password123"},
                    },
                },
                "User": {
                    "type": "object",
                    "required": ["name", "email", "password"],
                    "properties": {
                        "name": {"type": "string", "example": "Sam Tester"},
                        "email": {"type": "string", "example": "sam@example.com"},
                        "password": {"type": "string", "example": "password123"},
                        "role": {"type": "string", "enum": ["admin", "user"]},
                    },
                },
                "Product": {
                    "type": "object",
                    "required": ["sku", "name", "price", "stock"],
                    "properties": {
                        "sku": {"type": "string", "example": "USB-C-HUB"},
                        "name": {"type": "string", "example": "USB-C Hub"},
                        "price": {"type": "number", "example": 59.99},
                        "stock": {"type": "integer", "example": 25},
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                },
                "Order": {
                    "type": "object",
                    "required": ["user_id", "items"],
                    "properties": {
                        "user_id": {"type": "integer", "example": 2},
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "product_id": {"type": "integer", "example": 1},
                                    "quantity": {"type": "integer", "example": 1},
                                },
                            },
                        },
                    },
                },
                "OrderStatus": {
                    "type": "object",
                    "properties": {
                        "status": {
                            "type": "string",
                            "enum": ["pending", "paid", "shipped", "cancelled"],
                        }
                    },
                },
            },
        },
        "paths": {
            "/api/health": {"get": operation("Health check")},
            "/api/auth/login": {"post": operation("Login and receive bearer token", body_ref="#/components/schemas/Login")},
            "/api/echo": {"get": operation("Echo request metadata"), "post": operation("Echo JSON body", body_ref="#/components/schemas/User")},
            "/api/delay": {"get": operation("Delayed response")},
            "/api/error": {"get": operation("Forced error response")},
            "/api/products": {"get": operation("List products"), "post": operation("Create product", secured=True, body_ref="#/components/schemas/Product")},
            "/api/products/{id}": {"get": operation("Get product"), "patch": operation("Update product", secured=True, body_ref="#/components/schemas/Product"), "delete": operation("Delete product", secured=True)},
            "/api/users": {"get": operation("List users", secured=True), "post": operation("Create user", secured=True, body_ref="#/components/schemas/User")},
            "/api/users/{id}": {"get": operation("Get user", secured=True), "patch": operation("Update user", secured=True, body_ref="#/components/schemas/User"), "delete": operation("Delete user", secured=True)},
            "/api/orders": {"get": operation("List orders", secured=True), "post": operation("Create order", secured=True, body_ref="#/components/schemas/Order")},
            "/api/orders/{id}": {"get": operation("Get order", secured=True), "patch": operation("Update order status", secured=True, body_ref="#/components/schemas/OrderStatus"), "delete": operation("Delete order", secured=True)},
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the offline mock API server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host. Default: 127.0.0.1")
    parser.add_argument("--port", type=int, default=8000, help="Bind port. Default: 8000")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Offline Mock API running at http://{args.host}:{args.port}")
    print(f"Docs: http://{args.host}:{args.port}/docs")
    print(f"OpenAPI: http://{args.host}:{args.port}/openapi.json")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
