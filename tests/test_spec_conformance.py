"""MCP protocol revision and tool-contract conformance tests."""

from __future__ import annotations

import pytest
from mcp import Client

from signix_mcp.server import mcp

EXPECTED_TOOLS = {
    "query_transaction_status",
    "download_completed_documents",
    "download_transaction_audit",
    "download_single_document",
    "get_signer_access_link",
    "get_submitter_access_link",
    "submit_transaction",
    "update_signer_email",
    "resend_signer_pickup_email",
    "suspend_transaction",
    "resume_transaction",
    "confirm_document_download",
}


@pytest.mark.asyncio
async def test_server_initialization_declares_protocol_2026_07_28() -> None:
    # The 2026 revision replaces initialize with server/discover; the v2 client
    # exercises that declaration in memory without any network or SIGNiX call.
    async with Client(mcp) as client:
        assert client.protocol_version == "2026-07-28"
        assert client.session.discover_result is not None
        assert client.session.discover_result.supported_versions == ["2026-07-28"]


@pytest.mark.asyncio
async def test_registered_tools_have_descriptions_and_structured_outputs() -> None:
    tools = await mcp.list_tools()

    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert tool.description
        assert "\n" not in tool.description
        assert tool.output_schema is not None
        assert tool.output_schema["type"] == "object"
        for parameter in tool.input_schema.get("properties", {}).values():
            assert parameter.get("description")
