"""Offline tests of the application's stateless HTTP entry point."""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import sys
from contextlib import asynccontextmanager
from unittest.mock import Mock
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from mcp import Client

from signix_mcp import server
from signix_mcp.client import SignixPollingError
from signix_mcp.config import SignixConfig
from tests.conftest import xml_response
from tests.test_spec_2026_07_28 import (
    PROTOCOL_VERSION,
    SERVER_INFO_META_KEY,
    _modern_request,
    _payload,
    _result,
)


@pytest.fixture(autouse=True)
def transport_environment(monkeypatch) -> None:
    for name in (
        "SIGNIX_MCP_TRANSPORT",
        "SIGNIX_MCP_HOST",
        "SIGNIX_MCP_ALLOWED_HOSTS",
        "SIGNIX_MCP_ALLOWED_ORIGINS",
        "PORT",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def http_client():
    return _http_client


@asynccontextmanager
async def _http_client():
    app = server.create_serve_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client,
    ):
        yield client


async def test_http_tools_match_stdio_names_and_input_schemas(http_client) -> None:
    async with http_client() as client:
        headers, body = _modern_request("tools/list")
        response = await client.post("/mcp", headers=headers, json=body)
        http_tools = _result(response)["tools"]
        async with Client(server.mcp, mode="legacy", cache=None) as stdio:
            stdio_tools = await stdio.list_tools()
        assert {tool["name"]: tool["inputSchema"] for tool in http_tools} == {
            tool.name: tool.input_schema for tool in stdio_tools.tools
        }
        assert "mcp-session-id" not in response.headers


async def test_read_tool_uses_environment_credentials_and_normal_vendor_result(
    http_client, config: SignixConfig, monkeypatch
) -> None:
    for name, value in (
        ("SIGNIX_SPONSOR", config.sponsor),
        ("SIGNIX_CLIENT", config.client),
        ("SIGNIX_USER_ID", config.user_id),
        ("SIGNIX_PASSWORD", config.password),
        ("SIGNIX_ENVIRONMENT", config.environment),
    ):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(server, "_client", None)
    async with http_client() as client:
        headers, body = _modern_request(
            "tools/call",
            {"name": "download_transaction_audit", "arguments": {"document_set_id": "docset-1"}},
        )
        headers["authorization"] = "Bearer test-untrusted-request-value"
        with respx.mock(assert_all_called=True) as mock:
            route = mock.post(config.base_url).respond(
                200,
                headers={"Content-Type": "text/xml"},
                text=xml_response(data="<DocumentSetID>docset-1</DocumentSetID>"),
            )
            try:
                result = _result(await client.post("/mcp", headers=headers, json=body))
            finally:
                if server._client is not None:
                    await server._client.aclose()
        assert result["isError"] is False
        assert result["structuredContent"] == {
            "status": {"code": 0, "description": "success"},
            "response_type": "OperationRs",
            "data": {"DocumentSetID": "docset-1"},
        }
        request = route.calls[0].request
        form = parse_qs(request.content.decode())
        assert form["method"] == ["DownloadDocument"]
        assert f"<Pswd>{config.password}</Pswd>" in form["request"][0]
        assert "test-untrusted-request-value" not in form["request"][0]
        assert "authorization" not in request.headers


async def test_requests_are_independent_without_session_state(http_client, monkeypatch) -> None:
    async with http_client() as client:
        lowlevel = server.mcp._lowlevel_server
        original = lowlevel.get_request_handler("tools/list")
        assert original is not None
        seen_connections = []
        seen_clients = []
        # Observe the real tools/list dispatcher without registering another tool.

        async def observe(context, params):
            seen_connections.append(context.session._connection)
            seen_clients.append(context.session.client_params.client_info.name)
            return await original.handler(context, params)

        monkeypatch.setitem(lowlevel._request_handlers, "tools/list", original)
        lowlevel.add_request_handler("tools/list", original.params_type, observe)
        for request_id, client_name in ((1, "first-client"), (2, "second-client")):
            headers, body = _modern_request(
                "tools/list", request_id=request_id, client_name=client_name
            )
            headers["mcp-session-id"] = "client-supplied-session"
            response = await client.post("/mcp", headers=headers, json=body)
            assert _payload(response)["id"] == request_id
            assert _result(response)["tools"]
            assert "mcp-session-id" not in response.headers
        assert seen_clients == ["first-client", "second-client"]
        assert seen_connections[0] is not seen_connections[1]


def test_default_transport_preserves_stdio_call(monkeypatch, config: SignixConfig) -> None:
    monkeypatch.setattr(server.SignixConfig, "from_env", lambda: config)
    monkeypatch.setattr(server, "_client", None)
    run = Mock()
    monkeypatch.setattr(server.mcp, "run", run)
    assert server._requested_transport() == "stdio"
    assert server.main() == 0
    run.assert_called_once_with(transport="stdio")


@pytest.mark.parametrize("value", ["", "  ", " StDiO "])
def test_transport_is_normalized(monkeypatch, value) -> None:
    monkeypatch.setenv("SIGNIX_MCP_TRANSPORT", value)
    assert server._requested_transport() == "stdio"


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_transport_selects_stdio(monkeypatch, config: SignixConfig, value: str) -> None:
    monkeypatch.setenv("SIGNIX_MCP_TRANSPORT", value)
    monkeypatch.setattr(server.SignixConfig, "from_env", lambda: config)
    monkeypatch.setattr(server, "_client", None)
    run = Mock()
    monkeypatch.setattr(server.mcp, "run", run)
    assert server._requested_transport() == "stdio"
    assert server.main() == 0
    run.assert_called_once_with(transport="stdio")


def test_unknown_transport_exits_before_credentials(monkeypatch) -> None:
    monkeypatch.setenv("SIGNIX_MCP_TRANSPORT", "bogus")
    with pytest.raises(SystemExit, match="SIGNIX_MCP_TRANSPORT.*stdio.*streamable-http"):
        server.main()


def test_http_dispatch(monkeypatch, config: SignixConfig) -> None:
    monkeypatch.setenv("SIGNIX_MCP_TRANSPORT", " StReAmAbLe-HtTp ")
    monkeypatch.setattr(server.SignixConfig, "from_env", lambda: config)
    monkeypatch.setattr(server, "_client", None)
    calls = []

    async def serve():
        calls.append("http")

    monkeypatch.setattr(server, "_serve_streamable_http", serve)
    monkeypatch.setattr(server.mcp, "run", Mock(side_effect=AssertionError("stdio invoked")))
    assert server.main() == 0
    assert calls == ["http"]


def test_host_and_port_defaults_and_invalid_port(monkeypatch) -> None:
    assert server._host() == "127.0.0.1"
    assert server._port() == 8080
    monkeypatch.setenv("SIGNIX_MCP_HOST", " 192.0.2.1 ")
    monkeypatch.setenv("PORT", " 8090 ")
    assert server._host() == "192.0.2.1"
    assert server._port() == 8090
    monkeypatch.setenv("PORT", "invalid")
    with pytest.raises(SystemExit, match="PORT must be an integer"):
        server._port()


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_host_defaults_to_loopback(monkeypatch, value: str) -> None:
    monkeypatch.setenv("SIGNIX_MCP_HOST", value)
    assert server._host() == "127.0.0.1"


def test_uppercase_localhost_is_non_loopback(monkeypatch) -> None:
    monkeypatch.setenv("SIGNIX_MCP_HOST", "LOCALHOST")
    assert server._host() == "LOCALHOST"
    with pytest.raises(SystemExit, match="SIGNIX_MCP_ALLOWED_HOSTS"):
        server.create_serve_app()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_uses_sdk_security(monkeypatch, host) -> None:
    monkeypatch.setenv("SIGNIX_MCP_HOST", host)
    assert server._transport_security() is None


@pytest.mark.parametrize("allowed_hosts", [None, "", " , , "])
def test_non_loopback_requires_allowed_hosts(monkeypatch, allowed_hosts) -> None:
    monkeypatch.setenv("SIGNIX_MCP_HOST", "192.0.2.1")
    if allowed_hosts is not None:
        monkeypatch.setenv("SIGNIX_MCP_ALLOWED_HOSTS", allowed_hosts)
    with pytest.raises(SystemExit, match="SIGNIX_MCP_ALLOWED_HOSTS"):
        server.create_serve_app()


async def test_host_and_origin_validation(monkeypatch) -> None:
    monkeypatch.setenv("SIGNIX_MCP_HOST", "192.0.2.1")
    monkeypatch.setenv("SIGNIX_MCP_ALLOWED_HOSTS", " signix.test:8080, other.test:8080, ")
    monkeypatch.setenv("SIGNIX_MCP_ALLOWED_ORIGINS", " https://trusted.test, ")
    app = server.create_serve_app()
    headers, body = _modern_request("tools/list")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://signix.test:8080"
        ) as client,
    ):
        good = await client.post(
            "/mcp", headers={**headers, "origin": "https://trusted.test"}, json=body
        )
        bad_host = await client.post(
            "/mcp", headers={**headers, "host": "attacker.test:8080"}, json=body
        )
        bad_origin = await client.post(
            "/mcp", headers={**headers, "origin": "https://attacker.test"}, json=body
        )
    assert good.status_code == 200
    assert bad_host.status_code == 421
    assert bad_origin.status_code == 403


async def test_loopback_rejects_untrusted_origin(http_client) -> None:
    async with http_client() as client:
        headers, body = _modern_request("tools/list")
        response = await client.post(
            "/mcp", headers={**headers, "origin": "https://attacker.test"}, json=body
        )
        assert response.status_code == 403


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_http_only_accepts_post(http_client, method) -> None:
    async with http_client() as client:
        response = await client.request(
            method, "/mcp", headers={"mcp-protocol-version": PROTOCOL_VERSION}
        )
        assert response.status_code == 405
        assert response.headers["allow"] == "POST"


async def test_http_discovery(http_client) -> None:
    async with http_client() as client:
        headers, body = _modern_request("server/discover")
        response = await client.post("/mcp", headers=headers, json=body)
        result = _result(response)
        assert PROTOCOL_VERSION in result["supportedVersions"]
        assert result["_meta"][SERVER_INFO_META_KEY]["version"]
        assert "mcp-session-id" not in response.headers


async def test_stateless_lifespan_runs_once_per_app(monkeypatch) -> None:
    events = []

    @asynccontextmanager
    async def lifespan(_):
        events.append("start")
        try:
            yield {}
        finally:
            events.append("stop")

    monkeypatch.setattr(server.mcp._lowlevel_server, "lifespan", lifespan)
    app = server.create_serve_app()
    async with app.router.lifespan_context(app):
        assert events == ["start"]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client:
            for method in ("tools/list", "server/discover", "tools/list"):
                headers, body = _modern_request(method)
                assert (await client.post("/mcp", headers=headers, json=body)).status_code == 200
                assert events == ["start"]
    assert events == ["start", "stop"]


async def test_concurrent_status_calls_preserve_vendor_poll_limit(
    http_client, configured_client, config: SignixConfig
) -> None:
    async with http_client() as client:
        headers, body = _modern_request(
            "tools/call",
            {"name": "query_transaction_status", "arguments": {"document_set_id": "docset-1"}},
        )
        with respx.mock(assert_all_called=True) as mock:
            route = mock.post(config.base_url).respond(
                200,
                headers={"Content-Type": "text/xml"},
                text=xml_response(data='<Response>{"success": true}</Response>'),
            )
            responses = await asyncio.gather(
                client.post("/mcp", headers=headers, json=body),
                client.post("/mcp", headers=headers, json=body),
            )
        results = [_result(response) for response in responses]
        assert sorted(result["isError"] for result in results) == [False, True]
        assert route.call_count == 1
        with pytest.raises(SignixPollingError, match="10 minutes"):
            await configured_client.enforce_status_poll_interval("docset-1")


async def test_http_disconnect_cancels_inflight_vendor_request(
    configured_client, config: SignixConfig
) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def vendor_request(_):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    headers, body = _modern_request(
        "tools/call",
        {"name": "download_transaction_audit", "arguments": {"document_set_id": "docset-1"}},
    )
    headers["host"] = "127.0.0.1:8080"
    messages = [{"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}]

    async def receive():
        if messages:
            return messages.pop()
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(_):
        pass

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/mcp",
        "raw_path": b"/mcp",
        "query_string": b"",
        "root_path": "",
        "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 8080),
    }
    app = server.create_serve_app()
    # respx records completed calls; this vendor call is deliberately cancelled.
    with respx.mock(assert_all_called=False) as mock:
        mock.post(config.base_url).mock(side_effect=vendor_request)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(app(scope, receive, send), timeout=2)
            assert started.is_set()
            assert cancelled.is_set()


async def test_http_serving_config_and_client_cleanup_use_serving_loop(
    monkeypatch, config: SignixConfig
) -> None:
    import uvicorn

    from signix_mcp.client import SignixClient

    monkeypatch.setenv("PORT", "8090")
    client = SignixClient(config)
    monkeypatch.setattr(server, "_client", client)
    loops = []
    configs = []
    original_close = client.aclose

    async def close():
        loops.append(asyncio.get_running_loop())
        await original_close()

    class StubServer:
        def __init__(self, configuration):
            configs.append(configuration)

        async def serve(self):
            loops.append(asyncio.get_running_loop())

    monkeypatch.setattr(client, "aclose", close)
    monkeypatch.setattr(uvicorn, "Server", StubServer)
    await server._serve_streamable_http()
    assert loops == [asyncio.get_running_loop(), asyncio.get_running_loop()]
    assert client._http.is_closed
    assert server._client is None
    assert configs[0].host == "127.0.0.1"
    assert configs[0].port == 8090
    assert configs[0].access_log is False
    manager = server.mcp._lowlevel_server._session_manager
    assert manager is not None
    assert manager.stateless is True
    assert manager.json_response is False


def test_server_imports_when_distribution_metadata_is_missing(monkeypatch) -> None:
    def missing(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    with pytest.raises(importlib.metadata.PackageNotFoundError):
        importlib.metadata.version("signix-mcp")
    # Force a fresh import and let monkeypatch restore both references after the test.
    monkeypatch.delitem(sys.modules, "signix_mcp.server")
    monkeypatch.delattr("signix_mcp.server")
    loaded = importlib.import_module("signix_mcp.server")
    assert loaded.mcp.name == "signix"
