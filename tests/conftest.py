"""Shared offline fixtures for SIGNiX tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from secrets import token_urlsafe

import httpx
import pytest

from signix_mcp.client import SignixClient
from signix_mcp.config import SignixConfig
from signix_mcp.server import configure_client


@pytest.fixture
def config() -> SignixConfig:
    return SignixConfig(
        sponsor="test-sponsor",
        client="test-client",
        user_id="test-user",
        password=token_urlsafe(),
        environment="test",
        timeout_seconds=5,
        max_retries=2,
        backoff_seconds=0.01,
    )


@pytest.fixture
async def configured_client(config: SignixConfig) -> AsyncIterator[SignixClient]:
    async with httpx.AsyncClient() as http_client:
        client = SignixClient(config, http_client=http_client)
        configure_client(client)
        try:
            yield client
        finally:
            configure_client(None)


def xml_response(
    *,
    root: str = "OperationRs",
    status_code: int = 0,
    status_desc: str = "success",
    data: str = "",
) -> str:
    data_xml = f"<Data>{data}</Data>" if data else ""
    return (
        '<?xml version="1.0"?>'
        f'<{root} xmlns="urn:com:signix:schema:sdddc-1-1">'
        f"<Status><StatusCode>{status_code}</StatusCode>"
        f"<StatusDesc>{status_desc}</StatusDesc></Status>"
        f"{data_xml}</{root}>"
    )


@pytest.fixture
def gold_adapter(config, monkeypatch):
    """Classify FlexAPI POSTs by wire method and AJAX operation, never by tool name."""
    import json
    from contextlib import asynccontextmanager
    from dataclasses import replace
    from types import SimpleNamespace
    from urllib.parse import parse_qs

    from mcp import Client
    from mcp.types import TextContent

    from signix_mcp import server
    from signix_mcp.catalog import TOOL_GROUP
    from signix_mcp.client import _parse_xml, qname

    @asynccontextmanager
    async def factory(contract):
        mutations = []
        reads = []
        failure = None

        def handle(request):
            assert str(request.url) == config.base_url
            form = parse_qs(request.content.decode())
            operation = form["method"][0]
            xml = _parse_xml(form["request"][0].encode())
            if operation == "SubmitAjax":
                request_text = xml.findtext(".//" + qname("Request"))
                assert request_text is not None
                payload = json.loads(request_text)
                operation += "/" + payload["objectType"]
            if request.method != "POST" or operation not in contract["READ_POST_ALLOWLIST"]:
                mutations.append(operation)
                raise AssertionError("unexpected write")
            reads.append(operation)
            if failure:
                status, marker = failure
                if status == 408:
                    raise httpx.ReadTimeout(marker, request=request)
                if status == 200:
                    return httpx.Response(
                        200,
                        headers={"Content-Type": "text/xml"},
                        text=xml_response(status_code=102, status_desc=marker),
                    )
                return httpx.Response(status, text=f"Authorization: Bearer {marker}")
            data = {
                "SubmitAjax/QueryTransactionStatus": '<Response>{"state":"Complete"}</Response>',
                "SubmitAjax/Document_Download": '<Response>{"documentId":"PDF:1"}</Response>',
                "DownloadDocument": "<DocumentSetID>docset-1</DocumentSetID>",
                "GetAccessLink": "<AccessLink>synthetic-link</AccessLink>",
            }[operation]
            return httpx.Response(
                200, headers={"Content-Type": "text/xml"}, text=xml_response(data=data)
            )

        doc = {"document_set_id": "docset-1"}
        samples = {
            "query_transaction_status": doc,
            "download_completed_documents": doc,
            "download_transaction_audit": doc,
            "download_single_document": {**doc, "document_id": "PDF:1"},
            "get_signer_access_link": {**doc, "transaction_role": 1},
            "get_submitter_access_link": doc,
        }
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
            vendor = SignixClient(replace(config, max_retries=0), http_client=http)
            monkeypatch.setattr(server, "_client", vendor)
            async with Client(server.mcp) as client:

                async def error_probe(code, marker):
                    nonlocal failure
                    statuses = {
                        "AUTH_FAILED": 200,
                        "PERMISSION_DENIED": 403,
                        "NOT_FOUND": 404,
                        "VALIDATION_ERROR": 422,
                        "RATE_LIMITED": 429,
                        "UPSTREAM_ERROR": 502,
                        "TIMEOUT": 408,
                        "UNSUPPORTED": 405,
                    }
                    failure = statuses[code], marker
                    before = len(reads)
                    result = await client.call_tool("download_transaction_audit", doc)
                    assert result.is_error and len(reads) == before + 1
                    assert isinstance(result.content[0], TextContent)
                    return result.content[0].text

                yield SimpleNamespace(
                    server=server.mcp,
                    client=client,
                    mutations=mutations,
                    error_probe=error_probe,
                    prompt_samples={
                        name: doc
                        for name in ("review_progress", "check_archive", "review_invitation")
                    },
                    tool_samples=samples,
                    metadata={name: {"group": group} for name, group in TOOL_GROUP.items()},
                    stdio="signix_mcp.server:main",
                    stdio_env={
                        "SIGNIX_ENVIRONMENT": "test",
                        "SIGNIX_SPONSOR": config.sponsor,
                        "SIGNIX_CLIENT": config.client,
                        "SIGNIX_USER_ID": config.user_id,
                        "SIGNIX_PASSWORD": config.password,
                    },
                )
                assert not mutations
                assert set(reads) == contract["READ_POST_ALLOWLIST"]

    return factory
