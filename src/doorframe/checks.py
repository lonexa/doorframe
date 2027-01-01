"""Is it up? A TCP connection or a web request to each thing you listed."""

from __future__ import annotations

import http.client
import socket
import time
import urllib.error
import urllib.request

from .config import Check


def answers(check: Check, timeout: float = 4) -> bool:
    try:
        if check.tcp:
            host, _, port = check.tcp.rpartition(":")
            with socket.create_connection((host.strip("[]"), int(port)), timeout=timeout):
                return True
        with urllib.request.urlopen(check.http, timeout=timeout) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        e.close()
        return e.code < 500   # a login page is still an answer
    except (OSError, http.client.HTTPException, ValueError):
        return False


class CheckList:
    def __init__(self, checks: tuple[Check, ...], ask=answers, pause=time.sleep):
        self.checks, self.ask, self.pause = checks, ask, pause
        self.results: dict[str, dict] = {c.name: {"name": c.name, "up": None, "since": None} for c in checks}

    def look(self, now: float) -> bool:
        """One round. True if anything changed."""
        changed = False
        for check in self.checks:
            up = self.ask(check)
            if not up:   # a single lost packet shouldn't raise a flag
                self.pause(2)
                up = self.ask(check)
            if self.results[check.name]["up"] != up:
                self.results[check.name] = {"name": check.name, "up": up, "since": now}
                changed = True
        return changed

    def list(self) -> list[dict]:
        return [dict(self.results[c.name]) for c in self.checks]
