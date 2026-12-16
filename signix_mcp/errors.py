"""Translate failures at the MCP boundary before the SDK logs their details."""

from __future__ import annotations

import logging
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from signix_mcp.client import SignixAPIError, SignixPollingError, SignixTransportError

# HTTPX's default INFO event contains the complete request URL, including filters.
logging.getLogger("httpx").setLevel(logging.WARNING)

ERRORS = {
    "AUTH_FAILED": (
        "AUTH_FAILED: The vendor rejected authentication. Check the server credentials and account."
    ),
    "PERMISSION_DENIED": (
        "PERMISSION_DENIED: The account lacks access. Ask its administrator to check permissions."
    ),
    "NOT_FOUND": (
        "NOT_FOUND: The record was not found. "
        "Verify the document set with query_transaction_status."
    ),
    "VALIDATION_ERROR": (
        "VALIDATION_ERROR: The request was rejected. "
        "Check the supplied identifiers and parameters against the tool schema."
    ),
    "RATE_LIMITED": (
        "RATE_LIMITED: SIGNiX is busy or limited the request. "
        "Wait ten minutes between status checks and verify any change before repeating it."
    ),
    "UPSTREAM_ERROR": (
        "UPSTREAM_ERROR: The service could not complete the request. "
        "Verify its outcome before repeating a write."
    ),
    "TIMEOUT": "TIMEOUT: The request timed out. Check the current record before retrying.",
    "UNSUPPORTED": (
        "UNSUPPORTED: The operation is unavailable. Check capabilities for supported alternatives."
    ),
}


def _status_message(status: int | None) -> str:
    if status is None:
        return ERRORS["UPSTREAM_ERROR"]
    code = {
        400: "VALIDATION_ERROR",
        401: "AUTH_FAILED",
        403: "PERMISSION_DENIED",
        404: "NOT_FOUND",
        405: "UNSUPPORTED",
        408: "TIMEOUT",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMITED",
        501: "UNSUPPORTED",
        504: "TIMEOUT",
    }.get(status, "UPSTREAM_ERROR")
    return ERRORS[code]


def _public_error(exc: ToolError, fields: set[str]) -> str:
    # The SDK wraps both expected tool failures and model validation failures.
    cause = exc.__cause__
    if isinstance(cause, ValidationError):
        rejected = {
            item["loc"][0]
            for item in cause.errors(include_input=False)
            if item["loc"] and item["loc"][0] in fields
        }
        if rejected:
            field = sorted(rejected)[0]
            return f"VALIDATION_ERROR: Invalid {field}. Check its format in the tool schema."
    if isinstance(cause, SignixPollingError):
        return "RATE_LIMITED: No retry was sent. Wait ten minutes between status checks."
    if isinstance(cause, SignixTransportError):
        return _status_message(cause.status_code)
    if isinstance(cause, SignixAPIError):
        if cause.code == 102:
            return ERRORS["AUTH_FAILED"]
        if cause.code in {106, 107}:
            return ERRORS["RATE_LIMITED"]
        return ERRORS["UPSTREAM_ERROR"]
    if isinstance(cause, ValueError):
        return ERRORS["VALIDATION_ERROR"]
    return ERRORS["UPSTREAM_ERROR"]


class SafeServer(MCPServer):
    """Keep successful SDK results intact and expose only controlled error text."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            tool = next((item for item in await self.list_tools() if item.name == name), None)
            if tool is None:
                raise ToolError("UNSUPPORTED: Unknown tool. Check the tool list.") from None
            raise ToolError(_public_error(exc, set(tool.input_schema["properties"]))) from None
