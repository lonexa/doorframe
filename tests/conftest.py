import time

import pytest

from doorframe.config import Config, Frigate, Page, Rule
from doorframe.demo import FakeFrigate
from doorframe.server import Doorframe, serve


def eventually(check, seconds=8):
    """Wait for something another thread is about to do."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.03)
    raise AssertionError("it never happened")


@pytest.fixture
def frigate():
    fake = FakeFrigate()
    yield fake
    fake.close()


@pytest.fixture
def start():
    """Start a Doorframe on a free port, and stop it afterwards."""
    running = []

    def go(config, forecast=None):
        import threading
        app = Doorframe(config, forecast or (lambda place: None))
        server = serve(app)
        app.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        app.url = f"http://127.0.0.1:{server.server_port}"
        running.append((app, server))
        return app
    yield go
    for app, server in running:
        app.close()
        server.shutdown()
        server.server_close()


@pytest.fixture
def house(frigate, start):
    """Doorframe connected to the stand-in Frigate, with one rule: a person, anywhere."""
    app = start(Config(port=0, frigate=Frigate(frigate.url), pages=(Page("cameras", 60),),
                       rules=(Rule(labels=("person",), hold=1),)))
    eventually(lambda: app.frigate_state["up"] and app.cameras())
    app.frigate_house = frigate
    return app
