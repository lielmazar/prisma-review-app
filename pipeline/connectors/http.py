"""One HTTP function for every connector (standard library only), with retries on rate limits and server errors.

Tests replace `fetch` to run the pipeline without a network.
"""
import json
import time
import urllib.error
import urllib.request

UA = "prisma-review-pipeline/1.0 (+https://github.com/lielmazar/prisma-review-app)"


class HttpError(Exception):
    def __init__(self, status, body, url):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:300]}")
        self.status, self.body, self.url = status, body, url


def fetch(url, method="GET", headers=None, body=None, timeout=120, retries=5, raw=False):
    """Returns parsed JSON (or bytes with raw=True). body: dict (sent as JSON) or bytes."""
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
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                return b if raw else (json.loads(b) if b else {})
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < retries - 1:
                wait = float(e.headers.get("retry-after") or 0) or 2 ** (attempt + 1)
                time.sleep(min(wait, 120))
                continue
            raise HttpError(e.code, txt, url) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == retries - 1:
                raise
            time.sleep(2 ** (attempt + 1))
