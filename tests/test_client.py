"""Offline HTTP client behavior tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from signix_mcp.client import (
    SignixAPIError,
    SignixClient,
    SignixTransportError,
    _parse_xml,
    _parse_xml_response,
    add_text,
)
from signix_mcp.config import SignixConfig
from tests.conftest import xml_response


@pytest.mark.asyncio
@respx.mock
async def test_client_rejects_xml_document_type_declarations(config: SignixConfig) -> None:
    respx.post(config.base_url).mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/xml"},
            text=(
                "<!DOCTYPE ConfirmDownloadRs>"
                "<ConfirmDownloadRs><Status><StatusCode>0</StatusCode></Status>"
                "</ConfirmDownloadRs>"
            ),
        )
    )
    async with SignixClient(config) as client:
        root, _ = client.build_request("ConfirmDownloadRq")
        with pytest.raises(SignixTransportError, match="returned invalid XML"):
            await client.post("ConfirmDownload", root)


@pytest.mark.asyncio
@respx.mock
async def test_happy_path_auth_and_structured_response(config: SignixConfig) -> None:
    route = respx.post(config.base_url).mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/xml; charset=UTF-8"},
            text=xml_response(
                root="GetAccessLinkRs", data="<AccessLink>https://example/link</AccessLink>"
            ),
        )
    )
    async with SignixClient(config) as client:
        root, data = client.build_request("GetAccessLinkRq")
        add_text(data, "DocumentSetID", "docset-1")
        result = await client.post("GetAccessLink", root)

    assert result["status"] == {"code": 0, "description": "success"}
    assert result["data"]["AccessLink"] == "https://example/link"
    form = parse_qs(route.calls[0].request.content.decode())
    assert form["method"] == ["GetAccessLink"]
    request_root = _parse_xml(form["request"][0].encode())
    names = [child.tag.rsplit("}", 1)[-1] for child in request_root[0]]
    assert names == ["Sponsor", "Client", "UserId", "Pswd", "Demo"]
    assert [child.text for child in request_root[0]][:4] == [
        "test-sponsor",
        "test-client",
        "test-user",
        config.password,
    ]


@pytest.mark.asyncio
@respx.mock
async def test_auth_failure_withholds_vendor_message(config: SignixConfig) -> None:
    respx.post(config.base_url).mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/xml"},
            text=xml_response(
                status_code=102, status_desc="Corporate FlexAPI user is unauthorized"
            ),
        )
    )
    async with SignixClient(config) as client:
        root, _ = client.build_request("ConfirmDownloadRq")
        with pytest.raises(SignixAPIError) as error:
            await client.post("ConfirmDownload", root)

    assert error.value.code == 102
    assert "Corporate FlexAPI user is unauthorized" not in str(error.value)
    assert config.password not in str(error.value)


@pytest.mark.asyncio
@respx.mock
async def test_429_retries_with_exponential_backoff(config: SignixConfig) -> None:
    sleep = AsyncMock()
    route = respx.post(config.base_url).mock(
        side_effect=[
            httpx.Response(429, text="slow down"),
            httpx.Response(
                200,
                headers={"Content-Type": "text/xml"},
                text=xml_response(),
            ),
        ]
    )
    async with SignixClient(config, sleep=sleep) as client:
        root, _ = client.build_request("DownloadDocumentRq")
        result = await client.post("DownloadDocument", root)

    assert result["status"]["code"] == 0
    assert route.call_count == 2
    sleep.assert_awaited_once_with(0.01)


@pytest.mark.asyncio
@respx.mock
async def test_vendor_busy_status_retries(config: SignixConfig) -> None:
    sleep = AsyncMock()
    route = respx.post(config.base_url).mock(
        side_effect=[
            httpx.Response(
                200,
                headers={"Content-Type": "text/xml"},
                text=xml_response(status_code=107, status_desc="global request limit"),
            ),
            httpx.Response(
                200,
                headers={"Content-Type": "text/xml"},
                text=xml_response(),
            ),
        ]
    )
    async with SignixClient(config, sleep=sleep) as client:
        root, _ = client.build_request("DownloadDocumentRq")
        result = await client.post("DownloadDocument", root)

    assert result["status"]["code"] == 0
    assert route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_html_maintenance_response_is_rejected(config: SignixConfig) -> None:
    respx.post(config.base_url).mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/html"},
            text="SIGNiX is under maintenance",
        )
    )
    async with SignixClient(config) as client:
        root, _ = client.build_request("SubmitAjaxRq")
        with pytest.raises(SignixTransportError, match="unexpected content type") as error:
            await client.post("SubmitAjax", root)
    assert "under maintenance" not in str(error.value)


def test_local_pagination_caps_pages_and_returns_cursor() -> None:
    first = SignixClient.paginate(list(range(8)), limit=3)
    second = SignixClient.paginate(list(range(8)), limit=3, cursor=first["next_cursor"])
    capped = SignixClient.paginate(list(range(150)), limit=1000)

    assert first == {"items": [0, 1, 2], "next_cursor": "3", "returned": 3, "total": 8}
    assert second["items"] == [3, 4, 5]
    assert second["next_cursor"] == "6"
    assert capped["returned"] == 100


@pytest.mark.asyncio
async def test_status_polling_is_limited_to_once_per_ten_minutes(config: SignixConfig) -> None:
    clock = iter([1000.0, 1001.0])
    async with SignixClient(config, monotonic=lambda: next(clock)) as client:
        await client.enforce_status_poll_interval("transaction-1")
        with pytest.raises(Exception, match="10 minutes"):
            await client.enforce_status_poll_interval("transaction-1")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
@pytest.mark.parametrize(
    "declaration",
    [
        "<!DOCTYPE OperationRs>",
        '<!DOCTYPE OperationRs SYSTEM "https://example.invalid/schema">',
        '<!DOCTYPE OperationRs [<!ENTITY synthetic "test">]>',
    ],
)
def test_forbid_document_types_before_xml_processing(encoding, declaration):
    document = declaration + xml_response().split("?>", 1)[1]
    with pytest.raises(SignixTransportError, match="invalid XML"):
        _parse_xml_response("DownloadDocument", document.encode(encoding))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-16-le", "utf-16-be"])
@pytest.mark.parametrize(
    "document",
    [
        pytest.param(
            '<!DOCTYPE OperationRs [<!ENTITY a "ha"><!ENTITY b "&a;&a;">'
            '<!ENTITY c "&b;&b;">]><OperationRs>&c;</OperationRs>',
            id="bounded-billion-laughs",
        ),
        "<!DoCtYpE OperationRs><OperationRs/>",
        '<!EnTiTy a "ha"><OperationRs/>',
    ],
)
def test_declarations_rejected_before_parsing(document: str, encoding: str) -> None:
    with (
        patch("signix_mcp.client._BoundedXMLParser") as parser,
        patch("signix_mcp.client._ResponseTree") as tree,
        pytest.raises(SignixTransportError, match="invalid XML"),
    ):
        _parse_xml_response("DownloadDocument", document.encode(encoding))
    parser.assert_not_called()
    tree.assert_not_called()


def test_missing_status_code_is_a_transport_error() -> None:
    with pytest.raises(SignixTransportError, match="invalid StatusCode"):
        _parse_xml_response("DownloadDocument", b"<OperationRs><Status/></OperationRs>")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_valid_xml_at_depth_limit(encoding: str) -> None:
    # OperationRs and Data contribute two levels before the nested elements.
    data = "<Item>" * 62 + "Café &amp; tea" + "</Item>" * 62
    document = xml_response(data=data).encode(encoding)
    result = _parse_xml_response("DownloadDocument", document)
    assert result["status"]["code"] == 0
    too_deep = xml_response(data=f"<Item>{data}</Item>").encode(encoding)
    with pytest.raises(SignixTransportError, match="invalid XML"):
        _parse_xml_response("DownloadDocument", too_deep)


@pytest.mark.parametrize(
    ("method", "payload"),
    [
        ("SubmitDocument", None),
        ("ConfirmDownload", None),
        ("SubmitAjax", '{"objectType":"Transaction_Resume"}'),
        ("SubmitAjax", '{"objectType":"Unknown"}'),
        ("SubmitAjax", None),
        ("Unknown", None),
    ],
)
@respx.mock
async def test_direct_post_does_not_retry_unproven_reads(
    config: SignixConfig, method: str, payload: str | None
) -> None:
    route = respx.post(config.base_url).respond(503)
    sleep = AsyncMock()
    async with SignixClient(config, sleep=sleep) as client:
        root, data = client.build_request(f"{method}Rq")
        if payload:
            add_text(data, "Request", payload)
        with pytest.raises(SignixTransportError, match="503"):
            await client.post(method, root)

    assert route.call_count == 1
    sleep.assert_not_awaited()
