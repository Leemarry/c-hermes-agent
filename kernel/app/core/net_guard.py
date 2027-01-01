import asyncio
import ipaddress
import socket

def ip_is_forbidden(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool = False) -> bool:
    if getattr(ip, 'ipv4_mapped', None) is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
        return True
    if not allow_private and not ip.is_global:
        return True
    return False

async def validate_host_resolution(host: str, port: int, *, allow_private: bool = False) -> list[str]:
    """Resolve host and reject any private/loopback/link-local target. Unresolved hosts are left to the socket layer."""
    clean = (host or '').strip().rstrip('.').lower()
    if not clean:
        raise ValueError('empty host')
    try:
        literal = ipaddress.ip_address(clean)
        if ip_is_forbidden(literal, allow_private=allow_private):
            raise ValueError('host resolves to a forbidden address')
        return [str(literal)]
    except ValueError as exc:
        if 'forbidden' in str(exc):
            raise
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(clean, int(port), type=socket.SOCK_STREAM)
    except (socket.gaierror, OSError):
        return []
    resolved: list[str] = []
    for info in infos or []:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(str(addr).split('%', 1)[0])
        except ValueError:
            continue
        if ip_is_forbidden(ip, allow_private=allow_private):
            raise ValueError('host resolves to a forbidden address')
        resolved.append(str(ip))
    return list(dict.fromkeys(resolved))
