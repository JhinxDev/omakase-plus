"""Validation for user-selected outbound LLM endpoints."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

_METADATA_HOSTS = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
_METADATA_IPS = frozenset({"168.63.129.16", "100.100.100.200", "fd00:ec2::254"})


class OutboundURLError(ValueError):
    """A user-selected URL is malformed or crosses the server trust boundary."""


def _blocked_outbound_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool
) -> bool:
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if (
        ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
        or str(ip) in _METADATA_IPS
    ):
        return True
    if isinstance(ip, ipaddress.IPv6Address) and (
        ip.sixtofour is not None or ip.teredo is not None
    ):
        return True
    return not ip.is_global and not allow_private


def validate_user_outbound_url(
    value: str,
    *,
    allow_private: bool = False,
    allowed_hosts: set[str] | None = None,
) -> str:
    """Return a validated HTTP(S) base URL.

    Production defaults reject loopback, private, link-local, multicast,
    unspecified, and otherwise non-global resolutions. Self-hosters can
    explicitly allow private LLM endpoints, while metadata and link-local
    destinations remain blocked.
    """
    candidate = value.strip()
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError as exc:
        raise OutboundURLError("The LLM URL is invalid.") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise OutboundURLError("The LLM URL must be an absolute HTTP or HTTPS URL.")
    if parsed.username is not None or parsed.password is not None:
        raise OutboundURLError("The LLM URL cannot contain credentials.")
    hostname = parsed.hostname.casefold().rstrip(".")
    if hostname in _METADATA_HOSTS:
        raise OutboundURLError("Private or local LLM URLs are disabled on this server.")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        literal = None
    if literal is not None and _blocked_outbound_ip(literal, allow_private=allow_private):
        raise OutboundURLError("Private or local LLM URLs are disabled on this server.")
    if allow_private:
        if literal is None:
            try:
                addresses = {
                    item[4][0].split("%", 1)[0]
                    for item in socket.getaddrinfo(
                        parsed.hostname,
                        port or (443 if parsed.scheme == "https" else 80),
                        type=socket.SOCK_STREAM,
                    )
                }
            except OSError:
                addresses = set()
            for address in addresses:
                try:
                    ip = ipaddress.ip_address(address)
                except ValueError:
                    continue
                if _blocked_outbound_ip(ip, allow_private=True):
                    raise OutboundURLError("Private or local LLM URLs are disabled on this server.")
        return candidate.rstrip("/")
    if allowed_hosts is not None and parsed.hostname.casefold() not in {
        host.casefold() for host in allowed_hosts
    }:
        raise OutboundURLError("Custom LLM hosts are disabled on this server.")
    try:
        addresses = {
            item[4][0].split("%", 1)[0]
            for item in socket.getaddrinfo(
                parsed.hostname,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        }
    except OSError as exc:
        raise OutboundURLError("The LLM host could not be resolved.") from exc
    if not addresses:
        raise OutboundURLError("The LLM host could not be resolved.")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise OutboundURLError("The LLM host resolved to an invalid address.") from exc
        if _blocked_outbound_ip(ip, allow_private=False):
            raise OutboundURLError("Private or local LLM URLs are disabled on this server.")
    return candidate.rstrip("/")
