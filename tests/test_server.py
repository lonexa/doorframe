import http.client
import json
import socket
from urllib.parse import urlsplit

import pytest
from conftest import eventually

from doorframe.config import Camera, Config, Frigate
from doorframe.frigate import CameraInfo, FrigateClient
from doorframe.ws import accept_key

TOKEN = "an-invented-token-for-tests"


def ask(app, path, method="GET", body=None, **headers):
    conn = http.client.HTTPConnection(urlsplit(app.url).netloc, timeout=10)
    conn.request(method, path, json.dumps(body) if body is not None else None,
                 {k.replace("_", "-"): v for k, v in headers.items()})
    answer = conn.getresponse()
    data = answer.read()
    conn.close()
    return answer, data


def test_a_visitor_reaches_the_page_and_leaves_it(house):
    visitor = house.frigate_house.appear("front_door", "person")
    alert = eventually(lambda: json.loads(ask(house, "/api/state")[1])["alerts"])[0]
    assert (alert["camera_title"], alert["label"], alert["chime"]) == ("Front door", "person", True)
    house.frigate_house.leave(visitor)
    eventually(lambda: not json.loads(ask(house, "/api/state")[1])["alerts"])


def test_updates_are_pushed(house):
    with socket.create_connection(("127.0.0.1", urlsplit(house.url).port), timeout=5) as s:
        s.sendall(b"GET /api/updates HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        stream = s.makefile("rb")

        def until(check):
            for line in stream:
                if line.startswith(b"data: ") and check(json.loads(line[6:])):
                    return
        until(lambda state: not state["alerts"])
        house.frigate_house.appear("driveway", "person")
        until(lambda state: state["alerts"][0]["camera"] == "driveway" if state["alerts"] else False)


def test_camera_pictures(house):
    answer, data = ask(house, "/camera/front_door?h=180")
    assert answer.status == 200 and answer.getheader("Content-Type") == "image/jpeg" and data[:2] == b"\xff\xd8"
    for name in ("nope", "..%2Fconfig", ""):
        assert ask(house, f"/camera/{name}")[0].status == 404


def test_alerts_from_outside(house):
    answer, _ = ask(house, "/api/alert", "POST", {"title": "Doorbell", "camera": "front_door", "seconds": 5})
    assert answer.status == 201
    alert = json.loads(ask(house, "/api/state")[1])["alerts"][0]
    assert alert["title"] == "Doorbell" and alert["camera_title"] == "Front door"
    assert json.loads(ask(house, "/api/dismiss", "POST")[1]) == {"dismissed": 1}
    for bad in ({}, [], {"title": "x", "seconds": "soon"}, {"title": "x", "seconds": 0}, {"title": "x", "camera": "nope"},
                {"title": "x", "chime": "loud"}):
        assert ask(house, "/api/alert", "POST", bad)[0].status == 400


def test_only_its_own_files_are_served(house):
    assert ask(house, "/static/app.js")[0].status == 200
    for path in ("/static/../server.py", "/static/..%2fserver.py", "/static/", "/static//etc/passwd", "/etc/passwd"):
        assert ask(house, path)[0].status == 404


def test_without_a_token_other_sites_are_kept_out(house):
    assert ask(house, "/api/state", Host="rebound.example.com")[0].status == 401
    assert ask(house, "/api/state", Host="localhost:1")[0].status == 200
    assert ask(house, "/api/alert", "POST", {"title": "x"}, Origin="http://example.com")[0].status == 401


def test_the_token(start, frigate):
    app = start(Config(port=0, token=TOKEN, frigate=Frigate(frigate.url)))
    eventually(app.cameras)
    for path in ("/", "/api/state", "/api/updates", "/camera/front_door", "/static/app.js", "/?token=wrong", "/live/front_door"):
        assert ask(app, path)[0].status == 401
    assert ask(app, "/healthz")[0].status == 200
    assert ask(app, "/api/alert", "POST", {"title": "x"})[0].status == 401
    assert ask(app, "/api/alert", "POST", {"title": "x"}, Authorization=f"Bearer {TOKEN}")[0].status == 201
    answer, _ = ask(app, f"/?token={TOKEN}&pages=cameras")
    assert answer.status == 303 and answer.getheader("Location") == "/?pages=cameras"
    cookie = answer.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert ask(app, "/", Cookie=cookie.split(";")[0])[0].status == 200


def test_too_much_is_refused(house):
    assert ask(house, "/api/alert", "POST", {"title": "x" * 20000})[0].status == 413


@pytest.fixture
def video():
    """The far end of a live stream: shakes hands, sends some bytes, then sends back what it gets."""
    import threading
    listener = socket.create_server(("127.0.0.1", 0))
    heads = []

    def serve():
        conn, _ = listener.accept()
        head = conn.recv(4096).decode()
        heads.append(head)
        key = next(line.split(": ")[1] for line in head.split("\r\n") if line.startswith("Sec-WebSocket-Key"))
        conn.sendall(f"HTTP/1.1 101 Go\r\nSec-WebSocket-Accept: {accept_key(key)}\r\n\r\nfirst".encode())
        while data := conn.recv(1024):
            conn.sendall(data.upper())
    threading.Thread(target=serve, daemon=True).start()
    yield listener.getsockname()[1], heads
    listener.close()


def test_live_video_is_passed_through(start, video):
    port, heads = video
    app = start(Config(port=0))
    app.frigate = FrigateClient(Frigate(f"http://127.0.0.1:{port}"))   # set late, so only the stream reaches the far end
    app.frigate_cameras = [CameraInfo("door", "Door", "door main")]
    request = ("GET /live/door HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: abc=\r\nSec-WebSocket-Version: 13\r\n{}\r\n")
    address = ("127.0.0.1", urlsplit(app.url).port)
    with socket.create_connection(address, timeout=5) as s:
        s.sendall(request.format("Origin: http://example.com\r\n").encode())
        assert b" 400 " in s.recv(100)
    with socket.create_connection(address, timeout=5) as s:
        s.sendall(request.format("Origin: http://127.0.0.1\r\n").encode())
        got = b""
        while not got.endswith(b"first"):
            got += s.recv(1000)
        assert b" 101 " in got
        s.sendall(b"more")
        assert s.recv(100) == b"MORE"
    assert heads[0].startswith("GET /live/mse/api/ws?src=door+main HTTP/1.1")


def test_a_camera_of_your_own_with_a_login(start):
    import base64
    import http.server
    import threading
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")   # a camera that lies about what it sends
            self.end_headers()
            self.wfile.write(b"<script>")

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = start(Config(port=0, cameras=(Camera("Shed", f"http://me:p%40ss@127.0.0.1:{server.server_port}/a.jpg"),)))
    answer, _ = ask(app, "/camera/Shed")
    assert seen == ["Basic " + base64.b64encode(b"me:p@ss").decode()]
    assert answer.getheader("Content-Type") == "image/jpeg" and answer.getheader("X-Content-Type-Options") == "nosniff"
    server.shutdown()
    server.server_close()
