"""One HTTP function for every connector (standard library only), with retries on rate limits and server errors.

Tests replace `fetch` to run the pipeline without a network.
"""
import json
import random
import threading
import time
import urllib.error
import urllib.request

UA = "prisma-review-pipeline/1.0 (+https://github.com/lielmazar/prisma-review-app)"


class HttpError(Exception):
    def __init__(self, status, body, url):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:300]}")
        self.status, self.body, self.url = status, body, url


class Pacer:
    """At most one request per `interval` seconds across all threads of this process, one at a time when
    `serial` is set (arXiv asks for a single connection). Use as: with pacer: fetch(...)."""

    def __init__(self, interval, serial=False):
        self.interval, self.serial = interval, serial
        self._lock, self._next = threading.Lock(), 0.0
        self._conn = threading.Lock() if serial else None

    def wait(self):
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)

    def slow_down(self, seconds):
        """After a 429: push the next allowed request back."""
        with self._lock:
            self._next = max(self._next, time.monotonic() + seconds)

    def __enter__(self):
        if self._conn:
            self._conn.acquire()
        self.wait()
        return self

    def __exit__(self, *exc):
        if self._conn:
            self._conn.release()
        return False


def fetch(url, method="GET", headers=None, body=None, timeout=120, retries=5, raw=False, pacer=None, max_wait=120):
    """Returns parsed JSON (or bytes with raw=True). body: dict (sent as JSON) or bytes.
    With a pacer, every attempt (retries included) waits its turn, and a 429 pushes the pacer back by the
    server's Retry-After, or by an exponential backoff with jitter when the server gives none."""
    hdrs = {"User-Agent": UA, **(headers or {})}
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif body is not None:
        data = body
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            if pacer:
                pacer.__enter__()
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    b = r.read()
                    return b if raw else (json.loads(b) if b else {})
            finally:
                if pacer:
                    pacer.__exit__()
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < retries - 1:
                try:
                    after = float(e.headers.get("retry-after") or 0)
                except ValueError:
                    after = 0
                wait = min(after or (2 ** (attempt + 1)) * (1 + random.random()), max_wait)
                if pacer:
                    pacer.slow_down(wait)
                else:
                    time.sleep(wait)
                continue
            raise HttpError(e.code, txt, url) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == retries - 1:
                raise
            time.sleep(2 ** (attempt + 1))
