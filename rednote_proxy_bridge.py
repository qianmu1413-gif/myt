#!/usr/bin/env python3
"""Small local HTTP CONNECT proxy that tunnels through an authenticated SOCKS5 proxy."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import struct
import time
from dataclasses import dataclass
from urllib.parse import unquote, urlparse


@dataclass(frozen=True)
class Socks5Upstream:
    host: str
    port: int
    username: str = ""
    password: str = ""


UPSTREAM_CONNECT_TIMEOUT = float(os.environ.get("UPSTREAM_CONNECT_TIMEOUT", "12"))
UPSTREAM_CONNECT_RETRIES = int(os.environ.get("UPSTREAM_CONNECT_RETRIES", "3"))
UPSTREAM_RETRY_DELAY = float(os.environ.get("UPSTREAM_RETRY_DELAY", "0.8"))


def log(message: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}", flush=True)


def parse_upstream(raw: str) -> Socks5Upstream:
    text = (raw or "").strip()
    if not text:
        raise ValueError("missing upstream proxy")

    if "://" not in text:
        parts = text.split(":")
        if len(parts) != 4:
            raise ValueError("upstream must be host:port:user:pass or socks5://host:port#user:pass")
        host, port, username, password = parts
        return Socks5Upstream(host=host, port=int(port), username=username, password=password)

    parsed = urlparse(text)
    if parsed.scheme.lower() not in {"socks5", "socks5h"}:
        raise ValueError("only socks5 upstream is supported")

    username = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if parsed.fragment and (not username and not password):
        if ":" in parsed.fragment:
            username, password = parsed.fragment.split(":", 1)
        else:
            username = parsed.fragment

    if not parsed.hostname or not parsed.port:
        raise ValueError("upstream host or port missing")

    return Socks5Upstream(
        host=parsed.hostname,
        port=int(parsed.port),
        username=username,
        password=password,
    )


async def read_until_header_end(reader: asyncio.StreamReader) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = await asyncio.wait_for(reader.read(4096), timeout=15)
        if not chunk:
            break
        data += chunk
        if len(data) > 65536:
            raise ValueError("request header too large")
    return data


def split_host_port(authority: str) -> tuple[str, int]:
    if authority.startswith("["):
        host, _, rest = authority[1:].partition("]")
        port_text = rest[1:] if rest.startswith(":") else "443"
        return host, int(port_text)
    if ":" in authority:
        host, port_text = authority.rsplit(":", 1)
        return host, int(port_text)
    return authority, 443


async def socks5_connect_once(upstream: Socks5Upstream, target_host: str, target_port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    writer: asyncio.StreamWriter | None = None
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(upstream.host, upstream.port),
        timeout=UPSTREAM_CONNECT_TIMEOUT,
    )

    methods = b"\x00"
    if upstream.username or upstream.password:
        methods += b"\x02"
    writer.write(b"\x05" + bytes([len(methods)]) + methods)
    await writer.drain()
    greeting = await asyncio.wait_for(reader.readexactly(2), timeout=UPSTREAM_CONNECT_TIMEOUT)
    if greeting[0] != 5:
        raise OSError("invalid SOCKS5 greeting")
    if greeting[1] == 0xFF:
        raise OSError("SOCKS5 proxy rejected auth methods")

    if greeting[1] == 0x02:
        user = upstream.username.encode("utf-8")
        password = upstream.password.encode("utf-8")
        if len(user) > 255 or len(password) > 255:
            raise OSError("SOCKS5 username/password too long")
        writer.write(b"\x01" + bytes([len(user)]) + user + bytes([len(password)]) + password)
        await writer.drain()
        auth_reply = await asyncio.wait_for(reader.readexactly(2), timeout=UPSTREAM_CONNECT_TIMEOUT)
        if auth_reply != b"\x01\x00":
            raise OSError("SOCKS5 auth failed")

    try:
        ip = ipaddress.ip_address(target_host)
    except ValueError:
        host_bytes = target_host.encode("idna")
        address = b"\x03" + bytes([len(host_bytes)]) + host_bytes
    else:
        if ip.version == 4:
            address = b"\x01" + ip.packed
        else:
            address = b"\x04" + ip.packed

    writer.write(b"\x05\x01\x00" + address + struct.pack("!H", target_port))
    await writer.drain()

    header = await asyncio.wait_for(reader.readexactly(4), timeout=UPSTREAM_CONNECT_TIMEOUT)
    if header[:2] != b"\x05\x00":
        raise OSError(f"SOCKS5 connect failed: {header.hex()}")

    atyp = header[3]
    if atyp == 1:
        await asyncio.wait_for(reader.readexactly(4), timeout=UPSTREAM_CONNECT_TIMEOUT)
    elif atyp == 3:
        length = await asyncio.wait_for(reader.readexactly(1), timeout=UPSTREAM_CONNECT_TIMEOUT)
        await asyncio.wait_for(reader.readexactly(length[0]), timeout=UPSTREAM_CONNECT_TIMEOUT)
    elif atyp == 4:
        await asyncio.wait_for(reader.readexactly(16), timeout=UPSTREAM_CONNECT_TIMEOUT)
    else:
        raise OSError("invalid SOCKS5 address type")
    await asyncio.wait_for(reader.readexactly(2), timeout=UPSTREAM_CONNECT_TIMEOUT)
    return reader, writer


async def socks5_connect(
    upstream: Socks5Upstream,
    target_host: str,
    target_port: int,
    upstream_slots: asyncio.Semaphore,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    last_error: Exception | None = None
    async with upstream_slots:
        for attempt in range(1, max(1, UPSTREAM_CONNECT_RETRIES) + 1):
            try:
                return await socks5_connect_once(upstream, target_host, target_port)
            except Exception as exc:
                last_error = exc
                log(f"RETRY {target_host}:{target_port} attempt={attempt} {type(exc).__name__}: {exc}")
                if attempt < UPSTREAM_CONNECT_RETRIES:
                    await asyncio.sleep(UPSTREAM_RETRY_DELAY * attempt)
    raise last_error or TimeoutError("SOCKS5 connect failed")


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    finally:
        try:
            writer.write_eof()
        except Exception:
            pass


async def close_writer(writer: asyncio.StreamWriter | None) -> None:
    if not writer:
        return
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), timeout=5)
    except Exception:
        pass


async def handle_client(
    upstream: Socks5Upstream,
    upstream_slots: asyncio.Semaphore,
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
) -> None:
    upstream_writer: asyncio.StreamWriter | None = None
    target_host = ""
    target_port = 0
    try:
        raw_header = await read_until_header_end(client_reader)
        if not raw_header:
            return

        header_text = raw_header.decode("iso-8859-1", errors="replace")
        first_line = header_text.split("\r\n", 1)[0]
        parts = first_line.split()
        if len(parts) < 3:
            raise ValueError("invalid proxy request")

        method, target, _ = parts[:3]
        if method.upper() != "CONNECT":
            client_writer.write(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")
            await client_writer.drain()
            return

        target_host, target_port = split_host_port(target)
        log(f"CONNECT {target_host}:{target_port}")
        upstream_reader, upstream_writer = await socks5_connect(upstream, target_host, target_port, upstream_slots)
        client_writer.write(b"HTTP/1.1 200 Connection Established\r\nProxy-Agent: rednote-bridge\r\n\r\n")
        await client_writer.drain()

        client_to_upstream = asyncio.create_task(pipe(client_reader, upstream_writer))
        upstream_to_client = asyncio.create_task(pipe(upstream_reader, client_writer))
        done, pending = await asyncio.wait(
            {client_to_upstream, upstream_to_client},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*done, *pending, return_exceptions=True)
    except Exception as exc:
        target_label = f"{target_host}:{target_port}" if target_host else "unknown"
        log(f"ERROR {target_label} {type(exc).__name__}: {exc}")
        try:
            message = f"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nX-Bridge-Error: {type(exc).__name__}\r\n\r\n"
            client_writer.write(message.encode("ascii", errors="ignore"))
            await client_writer.drain()
        except Exception:
            pass
    finally:
        await close_writer(upstream_writer)
        await close_writer(client_writer)


async def main() -> None:
    local_host = os.environ.get("LOCAL_HOST", "127.0.0.1")
    local_port = int(os.environ.get("LOCAL_PORT", "17890"))
    upstream_connect_concurrency = int(os.environ.get("UPSTREAM_CONNECT_CONCURRENCY", "1"))
    upstream = parse_upstream(os.environ.get("UPSTREAM_URI", ""))
    upstream_slots = asyncio.Semaphore(max(1, upstream_connect_concurrency))
    server = await asyncio.start_server(
        lambda reader, writer: handle_client(upstream, upstream_slots, reader, writer),
        local_host,
        local_port,
    )
    sockets = ", ".join(str(sock.getsockname()) for sock in (server.sockets or []))
    log(
        f"Serving rednote bridge on {sockets} via {upstream.host}:{upstream.port} "
        f"connect_concurrency={upstream_connect_concurrency} retries={UPSTREAM_CONNECT_RETRIES}"
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
