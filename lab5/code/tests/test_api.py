from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.api import RequestHandler


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_env = {key: os.environ.get(key) for key in ("DATA_DIR", "COURSE_BOOTSTRAP_TOKEN")}
        os.environ["DATA_DIR"] = self.temp.name
        os.environ["COURSE_BOOTSTRAP_TOKEN"] = "A" * 43
        self.server = None
        self.thread = None
        self.start_server()

    def tearDown(self):
        self.stop_server()
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def start_server(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), RequestHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop_server(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def request(self, method, path, payload=None, token=None, raw=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        if content_type:
            headers["Content-Type"] = content_type
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if raw is not None:
            body = raw
        elif payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        else:
            body = None
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        data = response.read()
        header_map = {key.lower(): value for key, value in response.getheaders()}
        conn.close()
        parsed = None
        if data:
            try:
                parsed = json.loads(data.decode("utf-8"))
            except Exception:
                parsed = data.decode("utf-8", errors="replace")
        return response.status, parsed, header_map, data

    def bootstrap(self):
        status, data, _, _ = self.request(
            "POST", "/v1/bootstrap", {"username": "course_admin", "password": "Course#2027"}, token=os.environ["COURSE_BOOTSTRAP_TOKEN"]
        )
        self.assertEqual(status, 201)
        return data

    def login(self, username, password):
        status, data, _, _ = self.request("POST", "/v1/auth/login", {"username": username, "password": password})
        self.assertEqual(status, 200)
        return data["accessToken"], data["user"]

    def test_bootstrap_login_errors_and_register(self):
        status, data, _, _ = self.request("GET", "/v1/ready")
        self.assertEqual((status, data["initialized"]), (200, False))
        status, data, headers, _ = self.request(
            "POST", "/v1/bootstrap", {"username": "course_admin", "password": "Course#2027"}, token="wrong"
        )
        self.assertEqual(status, 401)
        self.assertEqual(headers.get("www-authenticate"), "Bearer")
        status, data, _, _ = self.request("POST", "/v1/accounts", {"username": "member_a", "password": "12345678"})
        self.assertEqual((status, data["code"]), (409, "NOT_INITIALIZED"))

        admin = self.bootstrap()
        self.assertEqual(admin["displayName"], "课程业务管理员")
        self.assertEqual(admin["role"], "admin")
        status, data, _, _ = self.request("GET", "/v1/ready")
        self.assertEqual((status, data["initialized"]), (200, True))
        status, data, headers, _ = self.request("POST", "/v1/auth/login", {"username": "course_admin", "password": "wrongpass"})
        self.assertEqual(status, 401)
        self.assertIn("www-authenticate", headers)
        admin_token, admin_user = self.login("course_admin", "Course#2027")
        status, me, _, _ = self.request("GET", "/v1/me", token=admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(me, admin_user)

        status, member, _, _ = self.request("POST", "/v1/accounts", {"username": "member_a", "password": "12345678"})
        self.assertEqual(status, 201)
        self.assertEqual(member["role"], "member")
        status, data, _, _ = self.request("POST", "/v1/accounts", {"username": "member_a", "password": "12345678"})
        self.assertEqual((status, data["code"]), (409, "USERNAME_TAKEN"))
        status, data, _, _ = self.request("POST", "/v1/accounts", {"username": "member_b", "password": "12345678", "role": "admin"})
        self.assertEqual((status, data["code"]), (422, "INVALID_REQUEST"))
        member_token, _ = self.login("member_a", "12345678")
        status, data, _, _ = self.request("GET", "/v1/accounts", token=member_token)
        self.assertEqual((status, data["code"]), (403, "FORBIDDEN"))
        status, data, _, _ = self.request("POST", "/v1/auth/logout", token=member_token)
        self.assertEqual((status, data), (204, None))
        status, data, _, _ = self.request("GET", "/v1/me", token=member_token)
        self.assertEqual((status, data["code"]), (401, "UNAUTHENTICATED"))
        status, data, _, _ = self.request("POST", "/v1/auth/logout", token=member_token)
        self.assertEqual(status, 401)

    def test_admin_access_and_item_crud(self):
        self.bootstrap()
        admin_token, _ = self.login("course_admin", "Course#2027")
        status, first, _, _ = self.request("POST", "/v1/item", {"value": 990}, token=admin_token)
        self.assertEqual(status, 201)
        status, second, _, _ = self.request("POST", "/v1/item", {"value": 350.0}, token=admin_token)
        self.assertEqual(status, 201)
        first_id, second_id = first["id"], second["id"]
        status, data, _, _ = self.request("GET", "/v1/item", token=admin_token)
        self.assertEqual(status, 200)
        self.assertEqual({item["id"]: item["value"] for item in data["items"]}, {first_id: 990, second_id: 350})
        status, data, _, _ = self.request("GET", f"/v1/item?id={first_id}", token=admin_token)
        self.assertEqual((status, data), (200, {"id": first_id, "value": 990}))
        status, data, _, _ = self.request("POST", "/v1/accounts", {"username": "member_b", "password": "12345678"})
        self.assertEqual(status, 201)
        member_token, _ = self.login("member_b", "12345678")
        status, data, _, _ = self.request("GET", "/v1/item", token=member_token)
        self.assertEqual(status, 200)
        status, data, _, _ = self.request("POST", "/v1/item", {"value": 1}, token=member_token)
        self.assertEqual((status, data["code"]), (403, "FORBIDDEN"))
        status, data, _, _ = self.request("PATCH", f"/v1/item?id={first_id}", {"value": 1200}, token=member_token)
        self.assertEqual((status, data["code"]), (403, "FORBIDDEN"))
        status, data, _, _ = self.request("PATCH", f"/v1/item?id={first_id}", {"value": 1200}, token=admin_token)
        self.assertEqual((status, data["value"]), (200, 1200))
        status, data, _, _ = self.request("PATCH", f"/v1/item?id={first_id}", {"value": 0}, token=admin_token)
        self.assertEqual((status, data["value"]), (200, 0))
        status, data, _, _ = self.request("POST", "/v1/item", {"value": 1000001}, token=admin_token)
        self.assertEqual((status, data["code"]), (422, "INVALID_REQUEST"))
        status, data, _, _ = self.request("POST", "/v1/item", {"value": True}, token=admin_token)
        self.assertEqual(status, 422)
        status, data, _, _ = self.request("POST", "/v1/item", {}, token=admin_token)
        self.assertEqual(status, 422)
        status, data, _, _ = self.request("POST", "/v1/item", raw=b'{"value":1,"value":2}', token=admin_token)
        self.assertEqual(status, 400)
        status, data, _, _ = self.request("DELETE", f"/v1/item?id={second_id}", token=admin_token)
        self.assertEqual((status, data), (204, None))
        status, data, _, _ = self.request("GET", f"/v1/item?id={second_id}", token=admin_token)
        self.assertEqual((status, data["code"]), (404, "NOT_FOUND"))
        status, data, _, _ = self.request("GET", "/v1/item?id=missing", token=admin_token)
        self.assertEqual(status, 404)
        status, data, _, _ = self.request("GET", "/v1/item?id=missing&x=1", token=admin_token)
        self.assertEqual(status, 422)
        # Promote the ordinary member and confirm old tokens are revoked.
        status, accounts, _, _ = self.request("GET", "/v1/accounts", token=admin_token)
        member = next(item for item in accounts["items"] if item["username"] == "member_b")
        status, data, _, _ = self.request("PUT", f"/v1/accounts/{member['id']}/access", {"role": "admin", "status": "active"}, token=admin_token)
        self.assertEqual((status, data["role"]), (200, "admin"))
        status, data, _, _ = self.request("GET", "/v1/me", token=member_token)
        self.assertEqual(status, 401)
        new_member_token, _ = self.login("member_b", "12345678")
        status, data, _, _ = self.request("POST", "/v1/item", {"value": 1}, token=new_member_token)
        self.assertEqual(status, 201)
        initial_admin = next(item for item in accounts["items"] if item["username"] == "course_admin")
        status, data, _, _ = self.request("PUT", f"/v1/accounts/{initial_admin['id']}/access", {"role": "admin", "status": "active"}, token=admin_token)
        self.assertEqual(status, 403)
        status, data, _, _ = self.request("PUT", f"/v1/accounts/{member['id']}/access", {"role": "owner", "status": "active"}, token=admin_token)
        self.assertEqual(status, 422)

    def test_data_survives_server_restart(self):
        self.bootstrap()
        admin_token, _ = self.login("course_admin", "Course#2027")
        status, item, _, _ = self.request("POST", "/v1/item", {"value": 777}, token=admin_token)
        self.assertEqual(status, 201)
        self.stop_server()
        self.start_server()
        status, ready, _, _ = self.request("GET", "/v1/ready")
        self.assertEqual((status, ready["initialized"]), (200, True))
        admin_token, _ = self.login("course_admin", "Course#2027")
        status, data, _, _ = self.request("GET", f"/v1/item?id={item['id']}", token=admin_token)
        self.assertEqual((status, data), (200, {"id": item["id"], "value": 777}))


if __name__ == "__main__":
    unittest.main()
