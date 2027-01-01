"""Public-internet-only HTTP/HTTPS egress proxy for isolated Hermes sandboxes.

The sandbox itself runs with ``bwrap --unshare-net`` so it has zero direct
access to host loopback, Docker bridge, Redis, PostgreSQL, MinIO, or LAN.
All outbound web access must traverse a per-turn Unix socket into this trusted
host proxy, which resolves DNS once, rejects every non-global/private/reserved
IP (including IPv4-mapped IPv6 and CGNAT 100.64.0.0/10), restricts ports to
80/443, disables redirects to internal hosts, and dials the verified IP
directly (preventing DNS rebinding).
"""
from __future__ import annotations

import http.client
import ipaddress
import select
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingMixIn, TCPServer
from typing import Any, Callable

try:
    from socketserver import ThreadingUnixStreamServer
except ImportError:  # Windows unit tests use TCPServer subclass
    ThreadingUnixStreamServer = None  # type: ignore[assignment]

ALLOWED_EGRESS_PORTS = frozenset({80, 443})
BLOCKED_HOST_EXACT = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata.azure.internal",
    "metadata.tencentyun.com",
    "instance-data",
})
BLOCKED_HOST_SUFFIXES = (
    ".local",
    ".internal",
    ".localhost",
    ".lan",
    ".home",
    ".arpa",
    ".docker",
    ".svc",
    ".cluster.local",
)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_MAX_TUNNEL_BYTES = 25 * 1024 * 1024
_MAX_HTTP_RESPONSE_BYTES = 15 * 1024 * 1024
_HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "proxy-connection", "te", "trailers", "transfer-encoding", "upgrade",
})


class EgressBlockedError(PermissionError):
    """Raised when a sandbox tries to reach an internal, private, or disallowed target."""


def is_public_ip(ip_str: str) -> bool:
    """Return True strictly for globally routable unicast public IPv4/IPv6 addresses."""
    try:
        ip = ipaddress.ip_address((ip_str or "").strip().split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return False
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def resolve_public_target(
    host: str,
    port: int,
    *,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
) -> tuple[str, int, int]:
    """Validate host & port, resolve DNS once, ensure EVERY IP is public, and return (ip, port, family)."""
    if not isinstance(port, int) or port not in ALLOWED_EGRESS_PORTS:
        raise EgressBlockedError(f"Disallowed egress port: {port}")
    raw = (host or "").strip().lower()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    hostname = raw.rstrip(".")
    if not hostname or len(hostname) > 253 or any(ch.isspace() or ord(ch) < 32 for ch in hostname):
        raise EgressBlockedError("Invalid destination host")
    if hostname in BLOCKED_HOST_EXACT or any(hostname.endswith(sfx) for sfx in BLOCKED_HOST_SUFFIXES):
        raise EgressBlockedError(f"Blocked internal host: {hostname}")

    # Direct IP literal check (never rely on getaddrinfo for literal validation)
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if not is_public_ip(hostname):
            raise EgressBlockedError(f"Blocked non-public IP: {hostname}")
        family = socket.AF_INET6 if isinstance(ip_obj, ipaddress.IPv6Address) else socket.AF_INET
        return (str(ip_obj), port, family)

    # Reject single-label hostnames (e.g. Docker container names: redis, db, api, minio, worker)
    if "." not in hostname:
        raise EgressBlockedError(f"Blocked single-label internal hostname: {hostname}")

    try:
        infos = resolver(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise EgressBlockedError(f"DNS resolution failed for {hostname}") from exc
    if not infos:
        raise EgressBlockedError(f"No DNS records for {hostname}")

    chosen: tuple[str, int, int] | None = None
    for family, _socktype, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0])
        if not is_public_ip(ip_str):
            raise EgressBlockedError(f"Blocked non-public resolved IP for {hostname}")
        if chosen is None or (chosen[2] == socket.AF_INET6 and family == socket.AF_INET):
            chosen = (ip_str, port, family)
    if chosen is None:
        raise EgressBlockedError(f"No valid public IP for {hostname}")
    return chosen


def _parse_connect_authority(authority: str) -> tuple[str, int]:
    text = (authority or "").strip()
    if text.startswith("["):
        end = text.find("]")
        if end < 0 or end + 2 > len(text) or text[end + 1] != ":":
            raise EgressBlockedError("Invalid CONNECT target")
        return text[1:end], int(text[end + 2:])
    host, sep, port_str = text.rpartition(":")
    if not sep or not host:
        raise EgressBlockedError("Invalid CONNECT target")
    return host, int(port_str)


class _EgressHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _send_blocked(self, reason: str) -> None:
        body = f"Egress blocked: {reason}\n".encode("utf-8")
        self.send_response(403, "Forbidden")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_CONNECT(self) -> None:  # noqa: N802
        try:
            host, port = _parse_connect_authority(self.path)
            ip_str, port, family = resolve_public_target(host, port, resolver=self.server.resolver)
        except (EgressBlockedError, ValueError) as exc:
            self._send_blocked(str(exc))
            return

        upstream = socket.socket(family, socket.SOCK_STREAM)
        upstream.settimeout(self.server.connect_timeout)
        try:
            upstream.connect((ip_str, port))
        except OSError:
            upstream.close()
            self.send_error(502, "Upstream connection failed")
            return

        try:
            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\nProxy-Agent: drawer-egress\r\n\r\n")
            self.wfile.flush()
            self.close_connection = True
            self._relay_tunnel(self.connection, upstream)
        finally:
            try:
                upstream.close()
            except OSError:
                pass

    def _relay_tunnel(self, client_sock: socket.socket, upstream_sock: socket.socket) -> None:
        client_sock.setblocking(False)
        upstream_sock.setblocking(False)
        sockets = [client_sock, upstream_sock]
        transferred = 0
        idle_limit = self.server.idle_timeout
        max_bytes = self.server.max_tunnel_bytes
        while sockets:
            readable, _, errored = select.select(sockets, [], sockets, idle_limit)
            if not readable or errored:
                break
            for src in readable:
                dst = upstream_sock if src is client_sock else client_sock
                try:
                    chunk = src.recv(32768)
                except OSError:
                    return
                if not chunk:
                    return
                transferred += len(chunk)
                if transferred > max_bytes:
                    return
                try:
                    dst.setblocking(True)
                    dst.settimeout(idle_limit)
                    dst.sendall(chunk)
                    dst.setblocking(False)
                except OSError:
                    return

    def _handle_http(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            self._send_blocked("Proxy requires absolute http(s) URL")
            return
        if parsed.scheme != "http":
            self._send_blocked("Use CONNECT for HTTPS tunneling")
            return
        port = parsed.port or 80
        try:
            ip_str, port, _family = resolve_public_target(parsed.hostname, port, resolver=self.server.resolver)
        except (EgressBlockedError, ValueError) as exc:
            self._send_blocked(str(exc))
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        if length < 0 or length > 5 * 1024 * 1024:
            self.send_error(413, "Request entity too large")
            return
        body = self.rfile.read(length) if length > 0 else None

        target_path = parsed.path or "/"
        if parsed.query:
            target_path += "?" + parsed.query
        headers = {
            k: v for k, v in self.headers.items()
            if k.lower() not in _HOP_BY_HOP
        }
        headers["Host"] = parsed.netloc
        headers["Connection"] = "close"

        conn = http.client.HTTPConnection(ip_str, port, timeout=self.server.connect_timeout)
        try:
            conn.request(self.command, target_path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read(self.server.max_http_bytes + 1)
            if len(data) > self.server.max_http_bytes:
                self.send_error(502, "Upstream response too large")
                return
            self.send_response(resp.status, resp.reason)
            for k, v in resp.getheaders():
                if k.lower() in _HOP_BY_HOP or k.lower() == "content-length":
                    continue
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
            self.close_connection = True
        except OSError:
            self.send_error(502, "Upstream request failed")
        finally:
            conn.close()

    do_GET = _handle_http
    do_HEAD = _handle_http
    do_POST = _handle_http
    do_PUT = _handle_http
    do_DELETE = _handle_http
    do_PATCH = _handle_http
    do_OPTIONS = _handle_http


class _ThreadingTcpEgressServer(ThreadingMixIn, TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class PublicEgressProxyServer:
    """Trusted host-side egress proxy bound to a Unix socket (or loopback TCP for tests)."""

    def __init__(
        self,
        *,
        socket_path: str | None = None,
        tcp_address: tuple[str, int] | None = None,
        connect_timeout: float = 15.0,
        idle_timeout: float = 30.0,
        max_tunnel_bytes: int = _MAX_TUNNEL_BYTES,
        max_http_bytes: int = _MAX_HTTP_RESPONSE_BYTES,
        resolver: Callable[..., list[Any]] = socket.getaddrinfo,
    ) -> None:
        if socket_path is not None:
            if ThreadingUnixStreamServer is None:
                raise RuntimeError("Unix domain sockets unavailable on this platform")
            self._server: Any = ThreadingUnixStreamServer(socket_path, _EgressHandler)
            self._server.daemon_threads = True
        elif tcp_address is not None:
            self._server = _ThreadingTcpEgressServer(tcp_address, _EgressHandler)
        else:
            raise ValueError("Provide either socket_path or tcp_address")
        self._server.connect_timeout = connect_timeout
        self._server.idle_timeout = idle_timeout
        self._server.max_tunnel_bytes = max_tunnel_bytes
        self._server.max_http_bytes = max_http_bytes
        self._server.resolver = resolver
        self._thread: threading.Thread | None = None

    @property
    def server_address(self):
        return self._server.server_address

    def start(self) -> "PublicEgressProxyServer":
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                args=(0.05,),
                name="drawer-hub-egress-proxy",
                daemon=True,
            )
            self._thread.start()
        return self

    def close(self) -> None:
        if self._thread is not None:
            self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
