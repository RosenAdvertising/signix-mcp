"""One offline mocked HTTP round trip for every registered SIGNiX tool."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from signix_mcp import server
from signix_mcp.client import SignixAPIError, SignixClient, SignixTransportError
from signix_mcp.config import SignixConfig
from signix_mcp.server import DocumentInput, DocumentTaskInput, SignerInput
from tests.conftest import xml_response

ToolCall = Callable[[], Awaitable[dict[str, Any]]]


def _tool_calls() -> dict[str, ToolCall]:
    pdf_data = base64.b64encode(b"%PDF-1.4\nmock offline PDF\n%%EOF").decode()
    member = SignerInput(
        first_name="Test",
        last_name="Signer",
        email="signer@example.test",
        ssn="910000000",
        date_of_birth="00/00/0000",
        service="SelectOneClick",
    )
    document = DocumentInput(
        description="Engagement Letter",
        file_name="engagement.pdf",
        pdf_base64=pdf_data,
        tasks=[
            DocumentTaskInput(
                task_type="signature", member_info_number=1, sign_field="ClientSignature"
            )
        ],
    )
    transaction_id = "12345678-1234-1234-1234-123456789012"
    return {
        "query_transaction_status": lambda: server.query_transaction_status(
            document_set_id="docset-1"
        ),
        "download_completed_documents": lambda: server.download_completed_documents(
            "docset-1", include_field_data=True
        ),
        "download_transaction_audit": lambda: server.download_transaction_audit("docset-1"),
        "download_single_document": lambda: server.download_single_document(
            "PDF:document-1", document_set_id="docset-1"
        ),
        "get_signer_access_link": lambda: server.get_signer_access_link("docset-1", 1),
        "get_submitter_access_link": lambda: server.get_submitter_access_link(
            "docset-1", allow_transaction_status_viewing=True
        ),
        "submit_transaction": lambda: server.submit_transaction(
            transaction_id,
            "Test transaction",
            "submitter@example.test",
            "Test Submitter",
            [member],
            [document],
            confirm=True,
        ),
        "update_signer_email": lambda: server.update_signer_email(
            "P01", "updated@example.test", document_set_id="docset-1", confirm=True
        ),
        "resend_signer_pickup_email": lambda: server.resend_signer_pickup_email(
            "P01", document_set_id="docset-1", confirm=True
        ),
        "suspend_transaction": lambda: server.suspend_transaction(
            document_set_id="docset-1", confirm=True
        ),
        "resume_transaction": lambda: server.resume_transaction(
            transaction_id=transaction_id, confirm=True
        ),
        "confirm_document_download": lambda: server.confirm_document_download(
            document_set_id="docset-1", confirm=True
        ),
    }


READ_EXPECTATIONS = [
    ("query_transaction_status", "SubmitAjax", "QueryTransactionStatus"),
    ("download_completed_documents", "DownloadDocument", "UseConfirmDownload"),
    ("download_transaction_audit", "DownloadDocument", "ExcludeDocuments"),
    ("download_single_document", "SubmitAjax", "Document_Download"),
    ("get_signer_access_link", "GetAccessLink", "<TransactionRole>1</TransactionRole>"),
    ("get_submitter_access_link", "GetAccessLink", "<TransactionRole>Submitter</TransactionRole>"),
]
WRITE_EXPECTATIONS = [
    ("submit_transaction", "SubmitDocument", "<SignatureLine>"),
    ("update_signer_email", "SubmitAjax", "Transaction_UpdateRole"),
    ("resend_signer_pickup_email", "SubmitAjax", "Transaction_SendPartyEmail"),
    ("suspend_transaction", "SubmitAjax", "Transaction_Suspend"),
    ("resume_transaction", "SubmitAjax", "Transaction_Resume"),
    ("confirm_document_download", "ConfirmDownload", "ConfirmDownloadRq"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "method", "xml_fragment"), READ_EXPECTATIONS + WRITE_EXPECTATIONS
)
async def test_each_tool_makes_expected_mocked_round_trip(
    configured_client: SignixClient,
    config: SignixConfig,
    tool_name: str,
    method: str,
    xml_fragment: str,
) -> None:
    response_data = '<Response>{"result":0}</Response>'
    with respx.mock(assert_all_called=True) as router:
        route = router.post(config.base_url).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/xml"},
                text=xml_response(data=response_data),
            )
        )
        result = await _tool_calls()[tool_name]()

    assert result["status"]["code"] == 0
    assert route.call_count == 1
    form = parse_qs(route.calls[0].request.content.decode())
    assert form["method"] == [method]
    assert xml_fragment in form["request"][0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda: server.submit_transaction(
            "12345678-1234-1234-1234-123456789012",
            "Test transaction",
            "submitter@example.test",
            "Test Submitter",
            [],
            [],
        ),
        lambda: server.update_signer_email("P01", "updated@example.test", document_set_id="d"),
        lambda: server.resend_signer_pickup_email("P01", document_set_id="d"),
        lambda: server.suspend_transaction(document_set_id="d"),
        lambda: server.resume_transaction(document_set_id="d"),
        lambda: server.confirm_document_download(document_set_id="d"),
    ],
)
async def test_every_write_tool_requires_explicit_confirmation(call: ToolCall) -> None:
    with pytest.raises(ValueError, match="confirm=true"):
        await call()


def _failure_response(failure: int) -> httpx.Response:
    if failure in {106, 107}:
        return httpx.Response(
            200, headers={"Content-Type": "text/xml"}, text=xml_response(status_code=failure)
        )
    return httpx.Response(failure)


@pytest.mark.parametrize(("tool_name", "method", "xml_fragment"), WRITE_EXPECTATIONS)
@pytest.mark.parametrize("failure", [429, 500, 503, 106, 107, "timeout"])
async def test_confirmed_write_is_sent_once(
    configured_client: SignixClient,
    tool_name: str,
    method: str,
    xml_fragment: str,
    failure: int | Literal["timeout"],
) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(configured_client.config.base_url)
        if failure == "timeout":
            route.mock(side_effect=httpx.ReadTimeout("timeout"))
        else:
            route.mock(return_value=_failure_response(failure))
        if failure in {106, 107}:
            with pytest.raises(SignixAPIError) as api_error:
                await _tool_calls()[tool_name]()
            assert api_error.value.code == failure
        else:
            with pytest.raises(SignixTransportError) as transport_error:
                await _tool_calls()[tool_name]()
            assert transport_error.value.status_code == (408 if failure == "timeout" else failure)

        assert route.call_count == len(router.calls) == 1
    form = parse_qs(route.calls[0].request.content.decode())
    assert form["method"] == [method]
    assert xml_fragment in form["request"][0]


@pytest.mark.parametrize("tool_name", [name for name, _, _ in READ_EXPECTATIONS])
@pytest.mark.parametrize("failure", [429, 500, 503, 106, 107])
async def test_read_retries_transient_failure(
    configured_client: SignixClient, tool_name: str, failure: int
) -> None:
    with respx.mock(assert_all_called=True) as router:
        route = router.post(configured_client.config.base_url).mock(
            side_effect=[
                _failure_response(failure),
                httpx.Response(200, headers={"Content-Type": "text/xml"}, text=xml_response()),
            ]
        )
        result = await _tool_calls()[tool_name]()

    assert result["status"]["code"] == 0
    assert route.call_count == 2
