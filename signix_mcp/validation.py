"""Validate externally supplied document locations and signing redirects."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from urllib.parse import urlsplit


def validate_url(value: str, *, origin: bool = False) -> None:
    """Require an approved HTTPS host and reject mixed public/private address sets."""
    allowed = {
        host.strip().lower()
        for host in os.environ.get("SIGNIX_ALLOWED_URL_HOSTS", "").split(",")
        if host.strip()
    }
    parts = urlsplit(value)
    host = parts.hostname
    if (
        not host
        or host not in allowed
        or not re.fullmatch(r"[a-z0-9.-]+", host)
        or parts.scheme != "https"
        or parts.port not in (None, 443)
        or parts.username is not None
        or "\\" in value
        or any(char.isspace() or not char.isprintable() for char in value)
        or (origin and (parts.path not in {"", "/"} or parts.query or parts.fragment))
    ):
        raise ValueError("An approved HTTPS host is required.")
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise ValueError("The approved host could not be resolved.") from None
    if not addresses:
        raise ValueError("The approved host has no addresses.")
    for *_, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast:
            raise ValueError("The approved host must resolve only to public addresses.")
