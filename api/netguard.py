"""Keeps the scanner's browser on the public internet.

Every connection Chromium makes (the page, its redirects, iframes, images, scripts,
websockets) goes through the small HTTP proxy below. The proxy resolves each host
itself, refuses anything that isn't a public address (localhost, private networks,
cloud metadata, the Docker network, the home LAN...) and then connects to the exact
IP it checked, so a DNS answer can't change between the check and the connection.
"""

import asyncio
import ipaddress
import logging
import socket
import time

log = logging.getLogger("netguard")

# ip.is_global already excludes most special ranges; these are listed explicitly too.
_BLOCKED = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "64:ff9b::/96", "64:ff9b:1::/48", "100::/64", "2001:db8::/32",
    "2002::/16", "fc00::/7", "fe80::/10", "ff00::/8",
)]
_BLOCKED_NAMES = ("localhost",)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")

_CACHE_SECONDS = 60
_cache: dict[str, tuple[str | None, float]] = {}


def is_public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # IPv4-mapped / compatible addresses (::ffff:7f00:1) are judged by the IPv4 inside.
        inner = ip.ipv4_mapped or (ipaddress.IPv4Address(int(ip)) if int(ip) >> 32 == 0 and int(ip) > 1 else None)
        if inner is not None:
            return is_public_ip(str(inner))
    if not ip.is_global:
        return False
    return not any(ip in net for net in _BLOCKED if net.version == ip.version)


async def resolve_public(host: str) -> str | None:
    """Return a public IP to connect to for `host`, or None if it isn't (only) public."""
    host = (host or "").strip().strip("[]").lower().rstrip(".")
    if not host or host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES):
        return None
    try:
        ipaddress.ip_address(host.split("%")[0])
        return host if is_public_ip(host) else None
    except ValueError:
        pass

    hit = _cache.get(host)
    if hit and hit[1] > time.monotonic():
        return hit[0]

    address = None
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
        addrs = [info[4][0] for info in infos]
        # Refuse the host if ANY of its addresses is non-public (no picking the "good" one).
        if addrs and all(is_public_ip(a) for a in addrs):
            ipv4 = [a for a in addrs if ":" not in a]
            address = (ipv4 or addrs)[0]
    except (socket.gaierror, UnicodeError, OSError):
        address = None

    if len(_cache) > 5000:
        _cache.clear()
    _cache[host] = (address, time.monotonic() + _CACHE_SECONDS)
    return address


# ---------------------------------------------------------------------------
# Filtering proxy (loopback only)
# ---------------------------------------------------------------------------
_IDLE_SECONDS = 60
_MAX_HEAD = 64 * 1024


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await asyncio.wait_for(reader.read(65536), _IDLE_SECONDS)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (asyncio.TimeoutError, ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _relay(client_r, client_w, up_r, up_w) -> None:
    await asyncio.gather(_pipe(client_r, up_w), _pipe(up_r, client_w))


def _split_host_port(hostport: str, default_port: int) -> tuple[str, int]:
    if hostport.startswith("["):  # [ipv6]:port
        host, _, rest = hostport[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    else:
        host, _, port = hostport.rpartition(":") if hostport.count(":") == 1 else (hostport, "", "")
    return host, int(port) if port.isdigit() else default_port


async def _refuse(writer: asyncio.StreamWriter, status: str = "403 Forbidden") -> None:
    body = b"Blocked: non-public address"
    writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                 "Connection: close\r\n\r\n".encode() + body)
    try:
        await writer.drain()
    finally:
        writer.close()


async def _handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(client_r.readuntil(b"\r\n\r\n"), _IDLE_SECONDS)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
        client_w.close()
        return
    if len(head) > _MAX_HEAD:
        return await _refuse(client_w, "431 Request Header Fields Too Large")

    lines = head.decode("latin-1").split("\r\n")
    try:
        method, target, version = lines[0].split(" ", 2)
    except ValueError:
        return await _refuse(client_w, "400 Bad Request")

    try:
        if method.upper() == "CONNECT":  # https and wss
            host, port = _split_host_port(target, 443)
            address = await resolve_public(host)
            if not address:
                log.info("blocked CONNECT to %s", host)
                return await _refuse(client_w)
            up_r, up_w = await asyncio.wait_for(asyncio.open_connection(address, port), 15)
            client_w.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_w.drain()
            return await _relay(client_r, client_w, up_r, up_w)

        # Plain http: absolute-form request line, e.g. GET http://example.com/x HTTP/1.1
        if not target.lower().startswith("http://"):
            return await _refuse(client_w, "400 Bad Request")
        rest = target[7:]
        hostport, slash, path = rest.partition("/")
        hostport = hostport.rsplit("@", 1)[-1]
        host, port = _split_host_port(hostport, 80)
        address = await resolve_public(host)
        if not address:
            log.info("blocked request to %s", host)
            return await _refuse(client_w)

        headers = [h for h in lines[1:] if h and not h.lower().startswith(("proxy-connection:", "proxy-authorization:", "connection:"))]
        new_head = f"{method} /{path if slash else ''} {version}\r\n" + "\r\n".join(headers) + "\r\nConnection: close\r\n\r\n"
        up_r, up_w = await asyncio.wait_for(asyncio.open_connection(address, port), 15)
        up_w.write(new_head.encode("latin-1"))
        await up_w.drain()
        # One request per connection (Connection: close) so a kept-alive client
        # connection can't be reused for a different, unchecked host.
        return await _relay(client_r, client_w, up_r, up_w)
    except (asyncio.TimeoutError, ConnectionError, OSError):
        try:
            await _refuse(client_w, "502 Bad Gateway")
        except Exception:
            pass


async def start_proxy() -> tuple[asyncio.AbstractServer, int]:
    server = await asyncio.start_server(_handle, "127.0.0.1", 0, limit=_MAX_HEAD + 1024)
    port = server.sockets[0].getsockname()[1]
    log.info("filtering proxy listening on 127.0.0.1:%d", port)
    return server, port
