"""A small WebSocket client (RFC 6455): enough to follow Frigate's event feed without another dependency."""

from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 8 * 1024 * 1024


class WebSocketError(OSError):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def open_socket(url: str, timeout: float, context: ssl.SSLContext | None = None) -> socket.socket:
    """A TCP (or TLS) connection to the host in an http(s) or ws(s) URL."""
    parts = urlsplit(url)
    secure = parts.scheme in ("https", "wss")
    host = parts.hostname or ""
    sock = socket.create_connection((host, parts.port or (443 if secure else 80)), timeout=timeout)
    if secure:
        try:
            sock = (context or ssl.create_default_context()).wrap_socket(sock, server_hostname=host)
        except BaseException:
            sock.close()
            raise
    return sock


def read_head(sock: socket.socket, limit: int = 65536) -> tuple[bytes, bytes]:
    """The HTTP head up to and including its blank line, and whatever arrived after it."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise WebSocketError("the server closed the connection during the handshake")
        data += chunk
        if len(data) > limit:
            raise WebSocketError("the handshake answer is too long")
    head, _, rest = data.partition(b"\r\n\r\n")
    return head + b"\r\n\r\n", rest


class WebSocket:
    """Text messages in, text messages out. Not thread safe: one thread reads, and replies to pings as it reads."""

    def __init__(self, url: str, headers: dict[str, str] | None = None, timeout: float = 10,
                 context: ssl.SSLContext | None = None):
        parts = urlsplit(url)
        self.sock = open_socket(url, timeout, context)
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            lines = [f"GET {path} HTTP/1.1", f"Host: {parts.netloc.rpartition('@')[2]}", "Upgrade: websocket",
                     "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
            lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
            self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            raw, rest = read_head(self.sock)
            head = raw.decode("latin-1").split("\r\n")
            status = head[0].split(" ", 2)
            if len(status) < 2 or status[1] != "101":
                raise WebSocketError(f"the server refused the WebSocket: {head[0]}")
            answer = {k.strip().lower(): v.strip() for k, _, v in (h.partition(":") for h in head[1:])}
            if answer.get("sec-websocket-accept") != accept_key(key):
                raise WebSocketError("the server's WebSocket answer doesn't match the request")
            self.buffer = bytearray(rest)
            self.message = b""
        except BaseException:
            self.close()
            raise

    def settimeout(self, seconds: float | None) -> None:
        self.sock.settimeout(seconds)

    def _frame(self) -> tuple[int, bool, bytes]:
        """The next whole frame. A timeout part-way keeps what has arrived, so the next call carries on from there."""
        while True:
            buf = self.buffer
            if len(buf) >= 2:
                size, start = buf[1] & 0x7F, 2
                extra = {126: 2, 127: 8}.get(size, 0)
                if len(buf) >= start + extra:
                    if extra:
                        size = int.from_bytes(buf[2:2 + extra], "big")
                    if size + len(self.message) > MAX_MESSAGE:
                        raise WebSocketError("a message was too large")
                    start += extra
                    masked = bool(buf[1] & 0x80)
                    end = start + (4 if masked else 0) + size
                    if len(buf) >= end:
                        opcode, final = buf[0] & 0x0F, bool(buf[0] & 0x80)
                        payload = bytes(buf[end - size:end])
                        if masked:
                            mask = buf[start:start + 4]
                            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
                        del buf[:end]
                        return opcode, final, payload
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WebSocketError("the connection closed")
            buf += chunk

    def _send(self, opcode: int, payload: bytes) -> None:
        n = len(payload)
        size = bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        mask = os.urandom(4)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes([0x80 | opcode]) + size + mask + body)

    def send(self, text: str) -> None:
        self._send(1, text.encode())

    def ping(self) -> None:
        self._send(9, b"")

    def receive(self) -> str | None:
        """The next message as text. None for a pong, so that a caller can use pings as a heartbeat."""
        while True:
            opcode, final, payload = self._frame()
            if opcode == 8:
                raise WebSocketError("the server closed the connection")
            if opcode == 9:
                self._send(10, payload)
            elif opcode == 10:
                return None
            else:
                self.message += payload
                if final:
                    message, self.message = self.message, b""
                    return message.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass
