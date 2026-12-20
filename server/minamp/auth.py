"""Bearer-token check with a limit on failed attempts per client."""
import hmac
import threading
import time

MAX_FAILURES = 5
WINDOW_SEC = 600
BLOCK_SEC = 600


class Guard:
    def __init__(self, token: str, clock=time.monotonic):
        self._token = token.encode("utf-8")
        self._clock = clock
        self._failures = {}     # client -> [timestamps]
        self._blocked = {}      # client -> unblock time
        self._lock = threading.Lock()

    def check(self, authorization: str, client: str) -> str:
        """Returns "ok", "bad" (wrong or missing token) or "blocked" (too many failures)."""
        now = self._clock()
        with self._lock:
            until = self._blocked.get(client)
            if until is not None:
                if now < until:
                    return "blocked"
                del self._blocked[client]
            given = authorization[7:] if authorization.startswith("Bearer ") else ""
            if given and hmac.compare_digest(given.encode("utf-8"), self._token):
                self._failures.pop(client, None)
                return "ok"
            recent = [t for t in self._failures.get(client, []) if now - t < WINDOW_SEC] + [now]
            if len(recent) >= MAX_FAILURES:
                self._blocked[client] = now + BLOCK_SEC
                self._failures.pop(client, None)
            else:
                self._failures[client] = recent
            return "bad"
