"""Bearer-token check with a limit on failed attempts per client."""
import hmac
import ipaddress
import threading
import time

MAX_FAILURES = 5
WINDOW_SEC = 600
BLOCK_SEC = 600
MAX_CLIENTS = 1024


def _normalize_client(client: str) -> str:
    """Group IPv6 clients by /64 prefix so privacy-address rotation doesn't bypass rate limits."""
    try:
        ip = ipaddress.ip_address(client)
    except ValueError:
        return client
    if ip.version == 6:
        return str(ipaddress.IPv6Network((ip, 64), strict=False))
    return str(ip)


class Guard:
    def __init__(self, token: str, clock=time.monotonic):
        self._token = token.encode("utf-8")
        self._clock = clock
        self._failures = {}     # client -> [timestamps]
        self._blocked = {}      # client -> unblock time
        self._lock = threading.Lock()
        self._pruned = clock()

    def set_token(self, token: str):
        """Changes the secret without forgetting who is locked out."""
        with self._lock:
            self._token = token.encode("utf-8")

    def check(self, authorization: str, client: str) -> str:
        """Returns "ok", "bad" (wrong or missing token) or "blocked" (too many failures)."""
        now = self._clock()
        key = _normalize_client(client)
        with self._lock:
            self._prune(now)
            until = self._blocked.get(key)
            if until is not None:
                if now < until:
                    return "blocked"
                del self._blocked[key]
            given = authorization[7:] if authorization.startswith("Bearer ") else ""
            if given and hmac.compare_digest(given.encode("utf-8"), self._token):
                self._failures.pop(key, None)
                return "ok"
            recent = [t for t in self._failures.get(key, []) if now - t < WINDOW_SEC] + [now]
            if len(recent) >= MAX_FAILURES:
                self._blocked[key] = now + BLOCK_SEC
                self._failures.pop(key, None)
                self._trim(self._blocked)
            else:
                self._failures[key] = recent
                self._trim(self._failures)
            return "bad"

    def _trim(self, table: dict):
        while len(table) > MAX_CLIENTS:
            table.pop(next(iter(table)))

    def _prune(self, now):
        """Forgets clients whose failures are older than the window, at most once a minute,
        so the tables don't grow with every address that ever tried."""
        if now - self._pruned < 60:
            return
        self._pruned = now
        self._blocked = {c: t for c, t in self._blocked.items() if t > now}
        self._failures = {c: ts for c, ts in self._failures.items() if ts and now - ts[-1] < WINDOW_SEC}
