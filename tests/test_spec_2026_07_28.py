"""Offline raw-wire regressions for MCP 2026-07-28."""

from __future__ import annotations

import json
from importlib.metadata import version
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import LATEST_PROTOCOL_VERSION
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from signix_mcp import __version__, server
from signix_mcp.config import SignixConfig
from tests.conftest import xml_response
from tests.test_spec_conformance import EXPECTED_TOOLS

PROTOCOL_VERSION = "2026-07-28"
LEGACY_PROTOCOL_VERSION = "2025-11-25"
PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_CAPABILITIES_META_KEY = "io.modelcontextprotocol/clientCapabilities"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
SERVER_INFO_META_KEY = "io.modelcontextprotocol/serverInfo"


def _modern_request(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    protocol_version: str = PROTOCOL_VERSION,
    request_id: int = 1,
    client_name: str = "signix-spec-test",
) -> tuple[dict[str, str], dict[str, Any]]:
    request_params = dict(params or {})
    request_params["_meta"] = {
        PROTOCOL_VERSION_META_KEY: protocol_version,
        CLIENT_CAPABILITIES_META_KEY: {},
        CLIENT_INFO_META_KEY: {"name": client_name, "version": "0"},
    }
    headers = {
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
        "mcp-protocol-version": protocol_version,
        "mcp-method": method,
    }
    if method in {"tools/call", "prompts/get"}:
        headers["mcp-name"] = str(request_params["name"])
    elif method == "resources/read":
        headers["mcp-name"] = str(request_params["uri"])
    return headers, {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": request_params,
    }


def _payload(response: httpx.Response) -> dict[str, Any]:
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        messages = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]
        return next(message for message in messages if "id" in message)
    return response.json()


def _result(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    payload = _payload(response)
    assert payload["jsonrpc"] == "2.0"
    return payload["result"]


async def _post_modern(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    protocol_version: str = PROTOCOL_VERSION,
    header_overrides: dict[str, str] | None = None,
) -> httpx.Response:
    app = server.mcp.streamable_http_app(host="127.0.0.1", stateless_http=True)
    headers, body = _modern_request(method, params, protocol_version=protocol_version)
    headers.update(header_overrides or {})
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8080"
        ) as client,
    ):
        return await client.post("/mcp", headers=headers, json=body)


def test_spec_and_sdk_versions() -> None:
    assert LATEST_PROTOCOL_VERSION == PROTOCOL_VERSION
    assert MODERN_PROTOCOL_VERSIONS == (PROTOCOL_VERSION,)
    assert version("mcp") == "2.3.0"


async def test_modern_discovery_is_sessionless_and_identifies_server() -> None:
    response = await _post_modern("server/discover")
    result = _result(response)
    assert "mcp-session-id" not in response.headers
    assert result["supportedVersions"] == [PROTOCOL_VERSION]
    assert result["resultType"] == "complete"
    assert result["ttlMs"] == 0
    assert result["cacheScope"] == "private"
    identity = result["_meta"][SERVER_INFO_META_KEY]
    assert identity["name"] == "signix"
    assert identity["title"] == "SIGNiX FlexAPI"
    assert identity["version"] == __version__


async def test_client_negotiates_modern_and_legacy() -> None:
    async with Client(server.mcp, cache=None) as modern:
        assert modern.protocol_version == PROTOCOL_VERSION
    async with Client(server.mcp, mode="legacy", cache=None) as legacy:
        assert legacy.protocol_version == LEGACY_PROTOCOL_VERSION


async def test_cacheable_lists_are_complete_private_and_deterministic() -> None:
    first = _result(await _post_modern("tools/list"))
    second = _result(await _post_modern("tools/list"))
    assert first["tools"] == second["tools"]
    assert {tool["name"] for tool in first["tools"]} == EXPECTED_TOOLS
    assert all(tool["inputSchema"]["type"] == "object" for tool in first["tools"])
    hints = {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
    for tool in first["tools"]:
        assert hints <= tool["annotations"].keys()
        assert all(isinstance(tool["annotations"][key], bool) for key in hints)
    results = [first, second]
    for method, key in (
        ("prompts/list", "prompts"),
        ("resources/list", "resources"),
        ("resources/templates/list", "resourceTemplates"),
    ):
        result = _result(await _post_modern(method))
        expected = {"prompts": 3, "resources": 4, "resourceTemplates": 0}
        assert len(result[key]) == expected[key]
        assert result[key] == _result(await _post_modern(method))[key]
        results.append(result)
    for result in results:
        assert result["resultType"] == "complete"
        assert result["ttlMs"] == 0
        assert result["cacheScope"] == "private"


async def test_modern_tool_result_is_structured_and_complete(
    configured_client, config: SignixConfig
) -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(config.base_url).respond(
            200,
            headers={"Content-Type": "text/xml"},
            text=xml_response(data="<DocumentSetID>docset-1</DocumentSetID>"),
        )
        result = _result(
            await _post_modern(
                "tools/call",
                {
                    "name": "download_transaction_audit",
                    "arguments": {"document_set_id": "docset-1"},
                },
            )
        )
    assert result["isError"] is False
    assert result["resultType"] == "complete"
    assert result["structuredContent"]["data"] == {"DocumentSetID": "docset-1"}
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]


@pytest.mark.parametrize(
    ("method", "params", "overrides"),
    [
        ("tools/list", {}, {"mcp-method": "resources/list"}),
        (
            "tools/call",
            {"name": "download_transaction_audit", "arguments": {"document_set_id": "docset-1"}},
            {"mcp-name": "query_transaction_status"},
        ),
    ],
)
async def test_modern_routing_header_mismatch_is_rejected(method, params, overrides) -> None:
    response = await _post_modern(method, params, header_overrides=overrides)
    assert response.status_code == 400
    assert _payload(response)["error"]["code"] == -32020


async def test_unsupported_version_and_unknown_method_are_rejected() -> None:
    unsupported = await _post_modern("tools/list", protocol_version="2099-01-01")
    assert unsupported.status_code == 400
    assert _payload(unsupported)["error"] == {
        "code": -32022,
        "message": "Unsupported protocol version",
        "data": {"supported": [PROTOCOL_VERSION], "requested": "2099-01-01"},
    }
    unknown = await _post_modern("example/unknown")
    assert unknown.status_code == 404
    assert _payload(unknown)["error"]["code"] == -32601


async def test_unknown_tool_stays_an_is_error_result() -> None:
    result = _result(await _post_modern("tools/call", {"name": "does_not_exist", "arguments": {}}))
    assert result["isError"] is True
