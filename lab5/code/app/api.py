from __future__ import annotations

import hmac
import json
import math
import os
import re
import sqlite3
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .yitong.app import Application
from .yitong.errors import AuthenticationError, ValidationError
from .yitong.models import User, UserStatus
from .yitong.utils import new_id, utc_now_iso

PROJECT = "ledger"
CONTRACT = "common-v1"
DEFAULT_ROLE = "member"
ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
USERNAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,31}$")
ITEM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ADMIN_NAME = "课程业务管理员"
ALLOWED_ROLES = {"member", "admin"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, challenge: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.challenge = challenge


def db_path() -> Path:
    directory = Path(os.environ.get("DATA_DIR", "/data"))
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "yitong.sqlite3"


@contextmanager
def open_app():
    app = Application.create(str(db_path()))
    ensure_api_schema(app)
    try:
        yield app
    finally:
        app.close()


def ensure_api_schema(app: Application) -> None:
    app.db.execute(
        "CREATE TABLE IF NOT EXISTS api_account_roles ("
        "user_id TEXT PRIMARY KEY, role TEXT NOT NULL, "
        "is_initial_admin INTEGER NOT NULL DEFAULT 0, "
        "FOREIGN KEY(user_id) REFERENCES users(user_id))"
    )
    app.db.execute(
        "CREATE TABLE IF NOT EXISTS api_items ("
        "item_id TEXT PRIMARY KEY, value INTEGER NOT NULL, "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("non-JSON constant")


def read_json(request: BaseHTTPRequestHandler) -> dict[str, Any]:
    content_type = request.headers.get("Content-Type", "")
    media_parts = [part.strip().lower() for part in content_type.split(";")]
    if not media_parts or media_parts[0] != "application/json":
        raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "请求正文必须使用 application/json")
    for part in media_parts[1:]:
        if part.startswith("charset=") and part != "charset=utf-8":
            raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "请求正文必须使用 UTF-8")
    try:
        length = int(request.headers.get("Content-Length", "0"))
    except ValueError as exc:
        raise ApiError(400, "INVALID_JSON", "请求正文长度不合法") from exc
    if length < 0 or length > 2_000_000:
        raise ApiError(400, "INVALID_JSON", "请求正文过大或长度不合法")
    raw = request.rfile.read(length)
    try:
        text = raw.decode("utf-8")
        data = json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise ApiError(400, "INVALID_JSON", "无法解析 JSON 正文") from exc
    if not isinstance(data, dict):
        raise ApiError(422, "INVALID_REQUEST", "请求正文必须是 JSON 对象")
    return data


def validate_username(value: Any) -> str:
    if not isinstance(value, str) or not USERNAME_RE.fullmatch(value):
        raise ApiError(422, "INVALID_REQUEST", "用户名格式不符合约定")
    return value


def validate_password(value: Any) -> str:
    if not isinstance(value, str) or not 8 <= len(value) <= 128 or any(
        0xD800 <= ord(char) <= 0xDFFF for char in value
    ):
        raise ApiError(422, "INVALID_REQUEST", "密码必须是 8 到 128 个 Unicode 字符")
    return value


def validate_display_name(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 80:
        raise ApiError(422, "INVALID_REQUEST", "显示名长度不符合约定")
    if any(char in "\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\x0c\r\x0e\x0f"
           "\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f"
           for char in value):
        raise ApiError(422, "INVALID_REQUEST", "显示名不能包含控制字符")
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value) or not value.strip(" "):
        raise ApiError(422, "INVALID_REQUEST", "显示名不合法")
    return value


def validate_value(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError(422, "INVALID_REQUEST", "value 必须是整数金额")
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        raise ApiError(422, "INVALID_REQUEST", "value 必须是整数金额")
    integer = int(value)
    if not 0 <= integer <= 1_000_000:
        raise ApiError(422, "INVALID_REQUEST", "value 必须在 0 到 1000000 之间")
    return integer


def parse_register_request(data: dict[str, Any]) -> tuple[str, str, str]:
    if set(data) - {"username", "password", "displayName"}:
        raise ApiError(422, "INVALID_REQUEST", "注册请求包含未知字段")
    if "username" not in data or "password" not in data:
        raise ApiError(422, "INVALID_REQUEST", "注册请求缺少 username 或 password")
    username = validate_username(data["username"])
    password = validate_password(data["password"])
    display = data.get("displayName", username)
    if display is None:
        raise ApiError(422, "INVALID_REQUEST", "displayName 不能为 null")
    return username, password, validate_display_name(display)


def parse_login_request(data: dict[str, Any]) -> tuple[str, str]:
    if set(data) - {"username", "password"}:
        raise ApiError(422, "INVALID_REQUEST", "登录请求包含未知字段")
    if "username" not in data or "password" not in data:
        raise ApiError(422, "INVALID_REQUEST", "登录请求缺少 username 或 password")
    return validate_username(data["username"]), validate_password(data["password"])


def parse_access_request(data: dict[str, Any]) -> tuple[str, str]:
    if set(data) != {"role", "status"}:
        raise ApiError(422, "INVALID_REQUEST", "访问控制请求必须提交 role 和 status")
    role = data["role"]
    status = data["status"]
    if not isinstance(role, str) or role not in ALLOWED_ROLES:
        raise ApiError(422, "INVALID_REQUEST", "role 不受支持")
    if not isinstance(status, str) or status not in {"active", "disabled"}:
        raise ApiError(422, "INVALID_REQUEST", "status 只能是 active 或 disabled")
    return role, status


def api_status(user: User) -> str:
    return "active" if user.status == UserStatus.ACTIVE.value else "disabled"


def account_view(row: sqlite3.Row) -> dict[str, str]:
    return {
        "id": row["user_id"],
        "username": row["account"],
        "displayName": row["display_name"],
        "role": row["role"],
        "status": "active" if row["status"] == UserStatus.ACTIVE.value else "disabled",
    }


def fetch_account(app: Application, user_id: str) -> dict[str, str] | None:
    row = app.db.fetchone(
        "SELECT u.user_id, u.account, u.display_name, u.status, r.role "
        "FROM users u JOIN api_account_roles r ON r.user_id = u.user_id "
        "WHERE u.user_id = ?",
        (user_id,),
    )
    return account_view(row) if row else None


def list_accounts(app: Application) -> list[dict[str, str]]:
    rows = app.db.fetchall(
        "SELECT u.user_id, u.account, u.display_name, u.status, r.role "
        "FROM users u JOIN api_account_roles r ON r.user_id = u.user_id "
        "ORDER BY u.user_id COLLATE BINARY"
    )
    return [account_view(row) for row in rows]


def initialized(app: Application) -> bool:
    return app.db.fetchone("SELECT 1 FROM api_account_roles LIMIT 1") is not None


def bearer_token(request: BaseHTTPRequestHandler, required: bool = True) -> str | None:
    header = request.headers.get("Authorization", "")
    parts = header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        if required:
            raise ApiError(401, "UNAUTHENTICATED", "缺少有效的 Bearer 令牌", "Bearer")
        return None
    return parts[1].strip()


def authenticated(app: Application, request: BaseHTTPRequestHandler) -> tuple[User, str]:
    token = bearer_token(request)
    try:
        user = app.auth.authenticate_session(token)
    except AuthenticationError as exc:
        raise ApiError(401, "UNAUTHENTICATED", "令牌无效、已退出或账号已停用", "Bearer") from exc
    return user, token


def role_for(app: Application, user_id: str) -> str:
    row = app.db.fetchone("SELECT role FROM api_account_roles WHERE user_id = ?", (user_id,))
    return str(row["role"]) if row else DEFAULT_ROLE


def require_admin(app: Application, user: User) -> str:
    role = role_for(app, user.user_id)
    if role != "admin":
        raise ApiError(403, "FORBIDDEN", "当前账号没有业务管理员权限")
    return role


def parse_query(request: BaseHTTPRequestHandler, allowed: set[str]) -> dict[str, str]:
    query = urlsplit(request.path).query
    values = parse_qs(query, keep_blank_values=True)
    if set(values) - allowed:
        raise ApiError(422, "INVALID_REQUEST", "查询参数包含未知字段")
    result = {}
    for key, items in values.items():
        if len(items) != 1:
            raise ApiError(422, "INVALID_REQUEST", "查询参数不能重复")
        result[key] = items[0]
    return result


def create_bootstrap_app() -> None:
    # Bootstrap is implemented inside handle_bootstrap to keep token-before-body ordering.
    pass


def handle_ready(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    try:
        with open_app() as app:
            return 200, {
                "ready": True,
                "contract": CONTRACT,
                "project": PROJECT,
                "initialized": initialized(app),
            }, {}
    except (OSError, sqlite3.Error) as exc:
        raise ApiError(503, "NOT_READY", "存储尚未就绪") from exc


def handle_bootstrap(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    expected = os.environ.get("COURSE_BOOTSTRAP_TOKEN", "")
    provided = bearer_token(request)
    if not expected or not hmac.compare_digest(provided or "", expected):
        raise ApiError(401, "UNAUTHENTICATED", "初始化令牌无效", "Bearer")
    data = read_json(request)
    username, password = parse_login_request(data)
    with open_app() as app:
        if initialized(app) or app.db.fetchone("SELECT 1 FROM users LIMIT 1"):
            raise ApiError(409, "ALREADY_INITIALIZED", "服务已经初始化")
        try:
            with app.db.transaction():
                user = app.auth.register(
                    account=username,
                    display_name=ADMIN_NAME,
                    password=password,
                )
                app.db.execute(
                    "INSERT INTO api_account_roles(user_id, role, is_initial_admin) "
                    "VALUES (?, ?, 1)",
                    (user.user_id, "admin"),
                )
                app.ledger.create_ledger(user.user_id, "API 默认账本")
        except (ValidationError, sqlite3.IntegrityError) as exc:
            raise ApiError(409, "ALREADY_INITIALIZED", "账号数据区已非空") from exc
        account = fetch_account(app, user.user_id)
        if account is None:
            raise ApiError(500, "INTERNAL_ERROR", "初始化账号失败")
        return 201, account, {}


def handle_register(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    data = read_json(request)
    username, password, display_name = parse_register_request(data)
    with open_app() as app:
        if not initialized(app):
            raise ApiError(409, "NOT_INITIALIZED", "服务尚未完成初始化")
        try:
            with app.db.transaction():
                user = app.auth.register(
                    account=username,
                    display_name=display_name,
                    password=password,
                )
                app.db.execute(
                    "INSERT INTO api_account_roles(user_id, role, is_initial_admin) "
                    "VALUES (?, ?, 0)",
                    (user.user_id, DEFAULT_ROLE),
                )
        except ValidationError as exc:
            if "已经存在" in str(exc):
                raise ApiError(409, "USERNAME_TAKEN", "用户名已经被注册") from exc
            raise ApiError(422, "INVALID_REQUEST", str(exc)) from exc
        except sqlite3.IntegrityError as exc:
            raise ApiError(409, "USERNAME_TAKEN", "用户名已经被注册") from exc
        account = fetch_account(app, user.user_id)
        if account is None:
            raise ApiError(500, "INTERNAL_ERROR", "创建账号失败")
        return 201, account, {}


def handle_login(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    data = read_json(request)
    username, password = parse_login_request(data)
    with open_app() as app:
        try:
            session = app.auth.create_session(username, password)
        except AuthenticationError as exc:
            raise ApiError(
                401, "INVALID_CREDENTIALS", "用户名、密码或账号状态不正确",
                'CourseLogin realm="common-v1"',
            ) from exc
        except ValidationError as exc:
            raise ApiError(422, "INVALID_REQUEST", str(exc)) from exc
        user_id = session["user"]["user_id"]
        account = fetch_account(app, user_id)
        if account is None:
            raise ApiError(500, "INTERNAL_ERROR", "读取账号失败")
        return 200, {
            "accessToken": session["token"],
            "tokenType": "Bearer",
            "user": account,
        }, {}


def handle_me(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        user, _ = authenticated(app, request)
        account = fetch_account(app, user.user_id)
        if account is None:
            raise ApiError(404, "NOT_FOUND", "账号不存在")
        return 200, account, {}


def handle_logout(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        _, token = authenticated(app, request)
        try:
            app.auth.revoke_session(token)
        except AuthenticationError as exc:
            raise ApiError(401, "UNAUTHENTICATED", "令牌无效或已经退出", "Bearer") from exc
        return 204, None, {}


def handle_accounts_list(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        user, _ = authenticated(app, request)
        require_admin(app, user)
        return 200, {"items": list_accounts(app)}, {}


def handle_access_update(request: BaseHTTPRequestHandler, account_id: str) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        actor, _ = authenticated(app, request)
        require_admin(app, actor)
        if not ACCOUNT_ID_RE.fullmatch(account_id):
            raise ApiError(422, "INVALID_REQUEST", "账号 id 格式不正确")
        target = app.db.fetchone(
            "SELECT u.user_id, u.account, u.display_name, u.status, r.role, "
            "r.is_initial_admin FROM users u JOIN api_account_roles r "
            "ON r.user_id = u.user_id WHERE u.user_id = ?",
            (account_id,),
        )
        if target is None:
            raise ApiError(404, "NOT_FOUND", "目标账号不存在")
        if account_id == actor.user_id or int(target["is_initial_admin"]) == 1:
            raise ApiError(403, "FORBIDDEN", "不能修改本人或初始业务管理员")
        data = read_json(request)
        role, status = parse_access_request(data)
        new_status = UserStatus.ACTIVE.value if status == "active" else UserStatus.SUSPENDED.value
        changed = str(target["role"]) != role or str(target["status"]) != new_status
        with app.db.transaction():
            app.db.execute(
                "UPDATE api_account_roles SET role = ? WHERE user_id = ?",
                (role, account_id),
            )
            app.auth.users.set_status(account_id, new_status)
            if changed:
                app.db.execute(
                    "UPDATE auth_sessions SET revoked_at = ? "
                    "WHERE user_id = ? AND revoked_at IS NULL",
                    (utc_now_iso(), account_id),
                )
        account = fetch_account(app, account_id)
        if account is None:
            raise ApiError(404, "NOT_FOUND", "目标账号不存在")
        return 200, account, {}


def item_view(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["item_id"], "value": int(row["value"])}


def item_query(request: BaseHTTPRequestHandler, required: bool) -> str | None:
    values = parse_query(request, {"id"})
    if required and ("id" not in values or not ITEM_ID_RE.fullmatch(values["id"])):
        raise ApiError(422, "INVALID_REQUEST", "缺少或无效的业务记录 id")
    if "id" in values and not ITEM_ID_RE.fullmatch(values["id"]):
        raise ApiError(422, "INVALID_REQUEST", "业务记录 id 格式不正确")
    return values.get("id")


def handle_item_create(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        user, _ = authenticated(app, request)
        require_admin(app, user)
        parse_query(request, set())
        data = read_json(request)
        if set(data) != {"value"} or "value" not in data:
            raise ApiError(422, "INVALID_REQUEST", "新增记录只接受 value 字段")
        value = validate_value(data["value"])
        item_id = new_id("I")
        now = utc_now_iso()
        with app.db.transaction():
            app.db.execute(
                "INSERT INTO api_items(item_id, value, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (item_id, value, now, now),
            )
        return 201, {"id": item_id}, {}


def handle_item_read(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        user, _ = authenticated(app, request)
        require_admin_or_member(app, user)
        item_id = item_query(request, required=False)
        if item_id is not None:
            row = app.db.fetchone("SELECT * FROM api_items WHERE item_id = ?", (item_id,))
            if row is None:
                raise ApiError(404, "NOT_FOUND", "业务记录不存在")
            return 200, item_view(row), {}
        rows = app.db.fetchall("SELECT * FROM api_items ORDER BY item_id COLLATE BINARY")
        return 200, {"items": [item_view(row) for row in rows]}, {}


def require_admin_or_member(app: Application, user: User) -> str:
    role = role_for(app, user.user_id)
    if role not in {"admin", "member"}:
        raise ApiError(403, "FORBIDDEN", "当前账号没有读取业务记录的权限")
    return role


def handle_item_update(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        user, _ = authenticated(app, request)
        require_admin(app, user)
        item_id = item_query(request, required=True)
        data = read_json(request)
        if set(data) != {"value"} or "value" not in data:
            raise ApiError(422, "INVALID_REQUEST", "修改记录只接受 value 字段")
        value = validate_value(data["value"])
        row = app.db.fetchone("SELECT * FROM api_items WHERE item_id = ?", (item_id,))
        if row is None:
            raise ApiError(404, "NOT_FOUND", "业务记录不存在")
        with app.db.transaction():
            app.db.execute(
                "UPDATE api_items SET value = ?, updated_at = ? WHERE item_id = ?",
                (value, utc_now_iso(), item_id),
            )
        return 200, {"id": item_id, "value": value}, {}


def handle_item_delete(request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    with open_app() as app:
        user, _ = authenticated(app, request)
        require_admin(app, user)
        item_id = item_query(request, required=True)
        row = app.db.fetchone("SELECT * FROM api_items WHERE item_id = ?", (item_id,))
        if row is None:
            raise ApiError(404, "NOT_FOUND", "业务记录不存在")
        with app.db.transaction():
            app.db.execute("DELETE FROM api_items WHERE item_id = ?", (item_id,))
        return 204, None, {}


def route(method: str, request: BaseHTTPRequestHandler) -> tuple[int, Any, dict[str, str]]:
    path = urlsplit(request.path).path
    if method == "GET" and path == "/v1/ready":
        return handle_ready(request)
    if method == "POST" and path == "/v1/bootstrap":
        return handle_bootstrap(request)
    if method == "POST" and path == "/v1/accounts":
        return handle_register(request)
    if method == "GET" and path == "/v1/accounts":
        return handle_accounts_list(request)
    if method == "POST" and path == "/v1/auth/login":
        return handle_login(request)
    if method == "POST" and path == "/v1/auth/logout":
        return handle_logout(request)
    if method == "GET" and path == "/v1/me":
        return handle_me(request)
    match = re.fullmatch(r"/v1/accounts/([^/]+)/access", path)
    if method == "PUT" and match:
        return handle_access_update(request, unquote(match.group(1)))
    if path == "/v1/item":
        if method == "POST":
            return handle_item_create(request)
        if method == "GET":
            return handle_item_read(request)
        if method == "PATCH":
            return handle_item_update(request)
        if method == "DELETE":
            return handle_item_delete(request)
    raise ApiError(404, "NOT_FOUND", "接口不存在")


class RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_PATCH(self):
        self.dispatch("PATCH")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method: str) -> None:
        try:
            status, payload, headers = route(method, self)
            self.send_json(status, payload, headers)
        except ApiError as error:
            self.send_json(
                error.status,
                {"code": error.code, "message": error.message},
                {"WWW-Authenticate": error.challenge} if error.challenge else {},
            )
        except BrokenPipeError:
            return
        except Exception:
            self.send_json(
                500,
                {"code": "INTERNAL_ERROR", "message": "服务器内部错误"},
                {},
            )

    def send_json(self, status: int, payload: Any, headers: dict[str, str]) -> None:
        if status == 204:
            body = b""
        else:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - BaseHTTPRequestHandler API
        return


def serve() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer((host, port), RequestHandler)
    server.daemon_threads = True
    print(f"Yitong Ledger API listening on {host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    serve()
