"""Check the boundary for operator-controlled hosts and untrusted vendor text."""

import logging
import socket
from unittest.mock import Mock

import pytest
import respx
from mcp import Client
from mcp.types import TextContent
from pydantic import ValidationError

from signix_mcp.server import DocumentInput, DocumentTaskInput, mcp
from signix_mcp.validation import validate_url
from tests.conftest import xml_response


@pytest.mark.parametrize(
    "value",
    [
        "https://example.test/redirect",
        "http://approved.example.test/form.pdf",
        "https://approved.example.test:8080/",
        "https://test@approved.example.test/",
        "https://approved.example.test.evil.example.test/",
        "https://approved.example.test/\n",
    ],
)
def test_disallowed_urls_fail_before_dns(monkeypatch, value):
    monkeypatch.setenv("SIGNIX_ALLOWED_URL_HOSTS", "approved.example.test")
    resolve = Mock(side_effect=AssertionError("unexpected DNS request"))
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    with pytest.raises(ValueError):
        validate_url(value)
    resolve.assert_not_called()


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fc00::1"])
def test_reject_mixed_addresses(monkeypatch, ip):
    monkeypatch.setenv("SIGNIX_ALLOWED_URL_HOSTS", "approved.example.test")
    addresses = [(0, 0, 0, "", (a, 443)) for a in ("1.1.1.1", ip)]
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=addresses))
    with pytest.raises(ValueError, match="public"):
        validate_url("https://approved.example.test/start")


def test_approved_origin_has_no_path(monkeypatch):
    monkeypatch.setenv("SIGNIX_ALLOWED_URL_HOSTS", "approved.example.test")
    addresses = [(0, 0, 0, "", ("1.1.1.1", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", Mock(return_value=addresses))
    validate_url("https://approved.example.test", origin=True)
    with pytest.raises(ValueError):
        validate_url("https://approved.example.test/start", origin=True)


@pytest.mark.parametrize("name", ["../a.pdf", "/a.pdf", "https://example.test/a.pdf", r"a\b.pdf"])
def test_plain_pdf_filenames_only(name):
    with pytest.raises(ValidationError, match="plain PDF filename"):
        DocumentInput(
            description="Fixture",
            pdf_base64="JVBERi0=",
            file_name=name,
            tasks=[DocumentTaskInput(task_type="view", member_info_number=1)],
        )


async def test_vendor_and_validation_failures_do_not_log_data(configured_client, config, caplog):
    marker = "synthetic-privacy-check"
    caplog.set_level(logging.INFO)
    with respx.mock(assert_all_called=True) as router:
        route = router.post(config.base_url).respond(
            200,
            headers={"Content-Type": "text/xml"},
            text=xml_response(
                data=f'<Response>{{"success":false,"message":"{marker}"}}</Response>'
            ),
        )
        async with Client(mcp) as client:
            failed = await client.call_tool("query_transaction_status", {"document_set_id": marker})
            invalid = await client.call_tool(
                "get_signer_access_link", {"document_set_id": "set-1", "transaction_role": marker}
            )
        assert route.call_count == 1
    assert failed.is_error
    assert isinstance(failed.content[0], TextContent)
    assert "UPSTREAM_ERROR" in failed.content[0].text
    assert invalid.is_error
    assert isinstance(invalid.content[0], TextContent)
    assert "VALIDATION_ERROR" in invalid.content[0].text
    assert marker not in failed.model_dump_json() + invalid.model_dump_json() + caplog.text
    assert config.password not in repr(config)
