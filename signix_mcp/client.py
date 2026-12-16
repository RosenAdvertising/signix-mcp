"""Thin asynchronous client for SIGNiX's XML-over-form FlexAPI."""

from __future__ import annotations

import asyncio
import json
import re
import time
import xml.etree.ElementTree as ET
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypeVar

import httpx

from signix_mcp.config import SignixConfig

NAMESPACE = "urn:com:signix:schema:sdddc-1-1"
RETRYABLE_SIGNIX_CODES = {106, 107}
STATUS_POLL_INTERVAL_SECONDS = 600.0

ET.register_namespace("", NAMESPACE)

T = TypeVar("T")


class SignixError(RuntimeError):
    """Base error shown honestly to MCP callers without credential data."""


class SignixTransportError(SignixError):
    """Raised for HTTP, content-type, and XML transport failures."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)


class SignixAPIError(SignixError):
    """Raised when SIGNiX returns an application-level failure."""

    def __init__(self, method: str, code: int) -> None:
        self.method = method
        self.code = code
        super().__init__(f"SIGNiX {method} failed ({code})")


class SignixPollingError(SignixError):
    """Raised when status is queried more frequently than SIGNiX permits."""


class SignixClient:
    """Authenticate, send, retry, and parse SIGNiX FlexAPI requests."""

    def __init__(
        self,
        config: SignixConfig,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds),
            follow_redirects=False,
        )
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_status_query: dict[str, float] = {}
        self._poll_lock = asyncio.Lock()

    async def __aenter__(self) -> SignixClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the internally owned HTTP client."""
        if self._owns_http_client:
            await self._http.aclose()

    def build_request(self, root_name: str) -> tuple[ET.Element, ET.Element]:
        """Create a namespaced request with ordered credentials and a Data element."""
        root = ET.Element(qname(root_name))
        cust_info = ET.SubElement(root, qname("CustInfo"))
        add_text(cust_info, "Sponsor", self.config.sponsor)
        add_text(cust_info, "Client", self.config.client)
        add_text(cust_info, "UserId", self.config.user_id)
        add_text(cust_info, "Pswd", self.config.password)
        if self.config.is_test:
            add_text(cust_info, "Demo", "yes")
        data = ET.SubElement(root, qname("Data"))
        return root, data

    async def enforce_status_poll_interval(self, transaction_key: str) -> None:
        """Enforce SIGNiX's documented ten-minute status-query interval locally."""
        async with self._poll_lock:
            now = self._monotonic()
            previous = self._last_status_query.get(transaction_key)
            if previous is not None and now - previous < STATUS_POLL_INTERVAL_SECONDS:
                wait_seconds = int(STATUS_POLL_INTERVAL_SECONDS - (now - previous) + 0.999)
                raise SignixPollingError(
                    "SIGNiX QueryTransactionStatus may run no more than once every "
                    f"10 minutes for a transaction; retry in about {wait_seconds} seconds."
                )
            self._last_status_query[transaction_key] = now

    async def post(
        self, method: str, request_root: ET.Element, *, retryable: bool = True
    ) -> dict[str, Any]:
        """Retry only known read operations, even when called directly."""
        retries = self.config.max_retries if retryable and _is_read(method, request_root) else 0
        request_xml = ET.tostring(
            request_root, encoding="utf-8", xml_declaration=True, short_empty_elements=True
        ).decode("utf-8")
        for attempt in range(retries + 1):
            try:
                response = await self._http.post(
                    self.config.base_url,
                    data={"method": method, "request": request_xml},
                    headers={"Accept": "text/xml"},
                )
            except httpx.TimeoutException:
                raise SignixTransportError("Request timed out", 408) from None
            except httpx.RequestError:
                raise SignixTransportError("Delivery outcome unknown") from None

            if not response.is_success:
                status = response.status_code
                if (status == 429 or 500 <= status < 600) and attempt < retries:
                    await self._backoff(attempt)
                    continue
                raise SignixTransportError(f"SIGNiX returned HTTP {status}", status)

            _validate_xml_content_type(method, response)
            parsed = _parse_xml_response(method, response.content)
            status = parsed["status"]
            code = status["code"]

            if code in RETRYABLE_SIGNIX_CODES and attempt < retries:
                await self._backoff(attempt)
                continue
            success_codes = {0, 1} if method == "SubmitAjax" else {0}
            if code not in success_codes:
                raise SignixAPIError(method, code)

            if method == "SubmitAjax":
                _validate_ajax_result(parsed)
            return parsed

        raise SignixTransportError("SIGNiX retry budget exhausted")

    async def _backoff(self, attempt: int) -> None:
        await self._sleep(self.config.backoff_seconds * (2**attempt))

    @staticmethod
    def paginate(
        items: Sequence[T], *, limit: int = 50, cursor: str | None = None, max_limit: int = 100
    ) -> dict[str, Any]:
        """Apply bounded local pagination when SIGNiX returns an unpaged collection."""
        if limit < 1:
            raise ValueError("limit must be at least 1")
        limit = min(limit, max_limit)
        try:
            offset = int(cursor) if cursor is not None else 0
        except ValueError as exc:
            raise ValueError("cursor must be a non-negative integer string") from exc
        if offset < 0:
            raise ValueError("cursor must be a non-negative integer string")
        page = list(items[offset : offset + limit])
        next_offset = offset + len(page)
        return {
            "items": page,
            "next_cursor": str(next_offset) if next_offset < len(items) else None,
            "returned": len(page),
            "total": len(items),
        }


def qname(local_name: str) -> str:
    """Return a SIGNiX-qualified XML element name."""
    return f"{{{NAMESPACE}}}{local_name}"


def _is_read(method: str, root: ET.Element) -> bool:
    """SubmitAjax carries both reads and writes. Only a single known read can repeat."""
    if root.tag != qname(f"{method}Rq"):
        return False
    if method in {"DownloadDocument", "GetAccessLink"}:
        return True
    if method != "SubmitAjax":
        return False
    requests = list(root.iter(qname("Request")))
    if len(requests) != 1:
        return False
    try:
        payload = json.loads(requests[0].text or "")
    except ValueError:
        return False
    return isinstance(payload, dict) and payload.get("objectType") in (
        "QueryTransactionStatus",
        "Document_Download",
    )


def add_text(parent: ET.Element, name: str, value: str | int | bool) -> ET.Element:
    """Append an ordered text element using SIGNiX boolean spelling."""
    child = ET.SubElement(parent, qname(name))
    child.text = str(value).lower() if isinstance(value, bool) else str(value)
    return child


def _validate_xml_content_type(method: str, response: httpx.Response) -> None:
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"text/xml", "application/xml"}:
        raise SignixTransportError(f"SIGNiX {method} returned unexpected content type")


def _reject_xml_declarations(content: bytes) -> None:
    """Scan before constructing the parser. A doctype callback can fire too late."""
    encoding = "utf-16" if content.startswith((BOM_UTF16_LE, BOM_UTF16_BE)) else "utf-8"
    text = content.decode(encoding, errors="replace")
    # UTF-16 without a BOM can leave NULs between ASCII characters.
    if re.search(r"<!(?:DOCTYPE|ENTITY)", text.replace("\x00", ""), re.IGNORECASE | re.ASCII):
        raise ET.ParseError("Document type and entity declarations are forbidden")


class _ResponseTree(ET.TreeBuilder):
    """Bound nesting before recursive conversion and retain a fallback DTD check."""

    def __init__(self) -> None:
        super().__init__()
        self.depth = 0

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ET.ParseError("Document types are forbidden")

    def start(self, tag: str, attrs: dict[str, str]) -> ET.Element:
        self.depth += 1
        if self.depth > 64:
            raise ET.ParseError("XML nesting exceeds the service limit")
        return super().start(tag, attrs)

    def end(self, tag: str) -> ET.Element:
        self.depth -= 1
        return super().end(tag)


class _BoundedXMLParser(ET.XMLParser):
    """Always enforce the response tree's depth limit and doctype rejection."""

    def __init__(self) -> None:
        super().__init__(target=_ResponseTree())


def _parse_xml(content: bytes) -> ET.Element:
    _reject_xml_declarations(content)
    parser = _BoundedXMLParser()
    parser.feed(content)
    return parser.close()


def _parse_xml_response(method: str, content: bytes) -> dict[str, Any]:
    try:
        root = _parse_xml(content)
    except (ET.ParseError, LookupError, ValueError):
        raise SignixTransportError(f"SIGNiX {method} returned invalid XML") from None

    status_element = _first_descendant(root, "Status")
    if status_element is None:
        raise SignixTransportError(f"SIGNiX {method} response did not contain Status.")
    code_text = _child_text(status_element, "StatusCode")
    description = _child_text(status_element, "StatusDesc") or "No status description provided"
    try:
        code = int(code_text or "")
    except ValueError:
        raise SignixTransportError(f"SIGNiX {method} response had invalid StatusCode.") from None

    result: dict[str, Any] = {
        "status": {"code": code, "description": description},
        "response_type": _local_name(root.tag),
    }
    data_element = _direct_child(root, "Data")
    if data_element is not None:
        if method == "SubmitAjax":
            result["data"] = _parse_ajax_data(data_element)
        else:
            result["data"] = _element_value(data_element)
    return result


def _parse_ajax_data(data_element: ET.Element) -> dict[str, Any]:
    single_response = _direct_child(data_element, "Response")
    if single_response is not None:
        return {"response": _ajax_response_value(single_response)}

    responses = _direct_child(data_element, "Responses")
    if responses is not None:
        return {
            "responses": [
                _ajax_response_value(child)
                for child in responses
                if _local_name(child.tag) == "Response"
            ]
        }
    value = _element_value(data_element)
    return value if isinstance(value, dict) else {"value": value}


def _ajax_response_value(element: ET.Element) -> Any:
    text = (element.text or "").strip()
    try:
        value: Any = json.loads(text) if text else None
    except json.JSONDecodeError:
        value = text
    if element.attrib:
        return {
            "attributes": dict(element.attrib),
            "body": value,
        }
    return value


def _validate_ajax_result(parsed: dict[str, Any]) -> None:
    data = parsed.get("data")
    if not isinstance(data, dict):
        return
    responses = data.get("responses")
    values = responses if isinstance(responses, list) else [data.get("response")]
    for value in values:
        attributes: dict[str, Any] = {}
        body = value
        if isinstance(value, dict) and "attributes" in value and "body" in value:
            attributes = value["attributes"]
            body = value["body"]
        attribute_code = attributes.get("responseCode")
        if attribute_code is not None and str(attribute_code) != "0":
            try:
                code = int(attribute_code)
            except ValueError:
                raise SignixTransportError("Invalid AJAX status") from None
            raise SignixAPIError("SubmitAjax", code)
        if not isinstance(body, dict):
            continue
        if body.get("success") is False or body.get("error") not in (None, False, ""):
            raise SignixAPIError("SubmitAjax", 2)
        for key in ("responseCode", "resultCode", "result"):
            candidate = body.get(key)
            if isinstance(candidate, int) and candidate >= 2:
                raise SignixAPIError("SubmitAjax", candidate)


def _element_value(element: ET.Element) -> Any:
    children = list(element)
    text = (element.text or "").strip()
    if not children:
        if element.attrib:
            result: dict[str, Any] = {"attributes": dict(element.attrib)}
            if text:
                result["text"] = text
            return result
        return text

    grouped: dict[str, list[Any]] = {}
    for child in children:
        grouped.setdefault(_local_name(child.tag), []).append(_element_value(child))
    result = {name: values[0] if len(values) == 1 else values for name, values in grouped.items()}
    if element.attrib:
        result["attributes"] = dict(element.attrib)
    if text:
        result["text"] = text
    return result


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _direct_child(element: ET.Element, name: str) -> ET.Element | None:
    return next((child for child in element if _local_name(child.tag) == name), None)


def _first_descendant(element: ET.Element, name: str) -> ET.Element | None:
    return next((child for child in element.iter() if _local_name(child.tag) == name), None)


def _child_text(element: ET.Element, name: str) -> str | None:
    child = _direct_child(element, name)
    return (child.text or "").strip() if child is not None else None
