import socket
import struct
import threading

import pytest

from doorframe.ws import MAX_MESSAGE, WebSocket, WebSocketError, accept_key


def connect(script, answer=None):
    """A client connected to a server that shakes hands and then runs script(connection)."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        conn, _ = listener.accept()
        head = b""
        while b"\r\n\r\n" not in head:
            head += conn.recv(4096)
        key = next(line.split(": ")[1] for line in head.decode().split("\r\n") if line.startswith("Sec-WebSocket-Key"))
        conn.sendall(answer or f"HTTP/1.1 101 Go\r\nSec-WebSocket-Accept: {accept_key(key)}\r\n\r\n".encode())
        script(conn)
        conn.close()
        listener.close()
    threading.Thread(target=serve, daemon=True).start()
    return WebSocket(f"ws://127.0.0.1:{listener.getsockname()[1]}/ws")


def frame(opcode, payload, final=True):
    n = len(payload)
    size = bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n)
    return bytes([(0x80 if final else 0) | opcode]) + size + payload


def test_the_key_from_the_standard():
    assert accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_messages_of_every_length_and_in_pieces():
    long, longer = b"x" * 300, b"y" * 70000
    ws = connect(lambda c: c.sendall(frame(1, b"short") + frame(1, long) + frame(1, longer)
                                     + frame(1, b"in ", final=False) + frame(0, b"pieces")))
    assert [ws.receive() for _ in range(4)] == ["short", long.decode(), longer.decode(), "in pieces"]


def test_a_timeout_in_the_middle_of_a_message_loses_nothing():
    go = threading.Event()

    def script(conn):
        whole = frame(1, b"hello there")
        conn.sendall(whole[:5])
        go.wait(5)
        conn.sendall(whole[5:])
        conn.recv(1)
    ws = connect(script)
    ws.settimeout(0.05)
    for _ in range(2):
        with pytest.raises(TimeoutError):
            ws.receive()
    go.set()
    ws.settimeout(5)
    assert ws.receive() == "hello there"
    ws.close()


def test_pings_are_answered():
    got = []

    def script(conn):
        conn.sendall(frame(9, b"abc"))
        got.append(conn.recv(100))
        conn.sendall(frame(1, b"done"))
    assert connect(script).receive() == "done"
    opcode, size, mask, body = got[0][0], got[0][1], got[0][2:6], got[0][6:]
    assert (opcode, size) == (0x8A, 0x83)
    assert bytes(b ^ mask[i] for i, b in enumerate(body)) == b"abc"


def test_endings_and_refusals():
    with pytest.raises(WebSocketError, match="closed"):
        connect(lambda c: None).receive()
    with pytest.raises(WebSocketError, match="too large"):
        connect(lambda c: c.sendall(b"\x81\x7f" + struct.pack(">Q", MAX_MESSAGE + 1))).receive()
    with pytest.raises(WebSocketError, match="403"):
        connect(lambda c: None, b"HTTP/1.1 403 No\r\n\r\n")
    with pytest.raises(WebSocketError, match="doesn't match"):
        connect(lambda c: None, b"HTTP/1.1 101 Go\r\nSec-WebSocket-Accept: wrong\r\n\r\n")
