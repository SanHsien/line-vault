"""Origin / Host guard for the loopback REST API.

The server binds 127.0.0.1 but used to answer every request with
`Access-Control-Allow-Origin: *` and never looked at Origin or Host, so any web page the
user opened could read chats and call write endpoints (and DNS rebinding reached it the
same way). These tests pin the properties: a foreign Origin gets no CORS grant and no data,
a foreign Host is refused, and the GUI's own same-origin requests keep working.
"""

import http.client
import json
import threading
from pathlib import Path

import pytest

from line_vault.server import create_server

EVIL = "https://evil.example"


@pytest.fixture()
def api(tmp_path: Path):
    server = create_server(vault_dir=tmp_path / "vault", host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port

    def call(method: str, path: str, headers: dict | None = None, body: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        hdrs = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        res = conn.getresponse()
        data = res.read()
        out = (res.status, {k.lower(): v for k, v in res.getheaders()}, data)
        conn.close()
        return out

    call.port = port
    yield call
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def test_foreign_origin_gets_no_cors_grant_and_no_data(api):
    status, headers, body = api("GET", "/api/chats", {"Origin": EVIL})
    assert status == 403
    assert "access-control-allow-origin" not in headers
    assert b"chat_id" not in body


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/shutdown"), ("DELETE", "/api/chats/c_x"), ("POST", "/api/settings")],
)
def test_foreign_origin_cannot_reach_write_endpoints(api, method, path):
    status, headers, _ = api(method, path, {"Origin": EVIL}, body={} if method == "POST" else None)
    assert status == 403
    assert "access-control-allow-origin" not in headers


def test_preflight_from_foreign_origin_is_refused(api):
    status, headers, _ = api("OPTIONS", "/api/shutdown", {"Origin": EVIL, "Access-Control-Request-Method": "POST"})
    assert status == 403
    assert "access-control-allow-origin" not in headers


@pytest.mark.parametrize("host", ["evil.example", "evil.example:80", "127.0.0.1.evil.example:1", "127.0.0.1:1"])
def test_foreign_host_header_is_refused(api, host):
    status, headers, _ = api("GET", "/api/status", {"Host": host})
    assert status == 403
    assert "access-control-allow-origin" not in headers


def test_same_origin_gui_requests_still_work(api):
    port = api.port
    for host, origin in (
        (f"127.0.0.1:{port}", f"http://127.0.0.1:{port}"),
        (f"localhost:{port}", f"http://localhost:{port}"),
    ):
        status, headers, _ = api("GET", "/api/status", {"Host": host, "Origin": origin})
        assert status == 200
        assert headers.get("access-control-allow-origin") != "*"
    # Requests without an Origin header (address bar, curl, MCP) keep working.
    status, _, _ = api("GET", "/api/status")
    assert status == 200
    status, _, _ = api("GET", "/")
    assert status == 200


def test_wildcard_cors_is_never_sent(api):
    for path in ("/", "/api/status", "/api/chats"):
        _, headers, _ = api("GET", path)
        assert headers.get("access-control-allow-origin") != "*"


class _HeaderSink:
    """Just enough of a request handler to run `_send_cors_headers` without a socket."""

    def __init__(self, port: int, origin: str | None):
        from line_vault.server import VaultRequestHandler

        self._cls = VaultRequestHandler
        self.sent: list[tuple[str, str]] = []
        self.headers = {} if origin is None else {"Origin": origin}
        self.server = type("S", (), {"server_address": ("127.0.0.1", port)})()

    def send_header(self, name: str, value: str) -> None:
        self.sent.append((name, value))

    def run(self) -> dict[str, str]:
        self._cls._send_cors_headers(self)  # type: ignore[arg-type]
        return dict(self.sent)

    def _allowed_hosts(self) -> set[str]:
        return self._cls._allowed_hosts(self)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:8123\r\nSet-Cookie: pwn=1",
        "http://127.0.0.1:8123\nX-Injected: 1",
        "http://127.0.0.1:8123\rX-Injected: 1",
        "https://evil.example",
        "http://127.0.0.1:8124",
        "null",
        "",
    ],
)
def test_cors_header_never_echoes_origin_outside_allow_list(origin):
    sent = _HeaderSink(8123, origin).run()
    assert "Access-Control-Allow-Origin" not in sent
    for name, value in sent.items():
        assert "\r" not in name + value and "\n" not in name + value


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("http://127.0.0.1:8123", "http://127.0.0.1:8123"),
        ("http://localhost:8123", "http://localhost:8123"),
        ("http://[::1]:8123", "http://[::1]:8123"),
        # Case and surrounding whitespace in the request must not leak into the response.
        ("  HTTP://LOCALHOST:8123 ", "http://localhost:8123"),
        ("HTTP://127.0.0.1:8123", "http://127.0.0.1:8123"),
    ],
)
def test_cors_header_is_the_allow_list_constant_not_the_request_value(origin, expected):
    sent = _HeaderSink(8123, origin).run()
    assert sent["Access-Control-Allow-Origin"] == expected
    assert sent["Vary"] == "Origin"


def test_no_origin_header_sends_no_allow_origin():
    assert "Access-Control-Allow-Origin" not in _HeaderSink(8123, None).run()
