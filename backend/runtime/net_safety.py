from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


_BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        return True
    for net in _BLOCKED_NETWORKS:
        if ip in net:
            return True
    return False


def assert_public_http_url(url: str) -> None:
    """Raise ValueError if URL is not http(s) or resolves to a blocked address."""
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("仅允许 http/https URL")
    host = parsed.hostname
    if not host:
        raise ValueError("URL 缺少主机名")
    lowered = host.lower().strip("[]")
    if lowered in {"localhost", "metadata.google.internal"}:
        raise ValueError("禁止访问本地/元数据地址")

    from backend.core.config import get_settings

    allow = get_settings().egress_allowlist_set
    if allow:
        ok = lowered in allow or any(
            lowered.endswith("." + domain) for domain in allow if not domain.startswith("*.")
        )
        if not ok:
            wild = [d[2:] for d in allow if d.startswith("*.")]
            ok = any(lowered == w or lowered.endswith("." + w) for w in wild)
        if not ok:
            raise ValueError(f"主机不在 EGRESS_ALLOWLIST 中：{lowered}")

    # Literal IP in hostname
    try:
        literal = ipaddress.ip_address(lowered)
        if _is_blocked_ip(literal):
            raise ValueError(f"禁止访问内网/保留地址：{lowered}")
        return
    except ValueError as exc:
        if "禁止访问" in str(exc) or "EGRESS_ALLOWLIST" in str(exc):
            raise
        # not a literal IP — resolve
        pass

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析主机名：{host}") from exc

    if not infos:
        raise ValueError(f"无法解析主机名：{host}")

    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            raise ValueError(f"禁止访问内网/保留地址：{host} → {addr}")
