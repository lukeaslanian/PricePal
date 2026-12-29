"""Fetching pages politely, with retries."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from http.client import HTTPException
from threading import Lock
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

WORKERS = 4  # Few enough to be polite.

Progress = Callable[[int, int], None]


def no_progress(done: int, total: int) -> None:
    pass


class UpdateError(Exception):
    """Prices couldn't be downloaded. Existing catalogs are left as they were."""


class Missing(UpdateError):
    """The page doesn't exist."""


class _Queue:
    """Takes turns asking one site for things, however many workers are asking."""

    # Seconds between requests, for sites that say so when they're asked too often.
    PAUSES = {"www.wholefoodsmarket.com": 0.6}
    FIRST_HOLD, LONGEST_HOLD = 30.0, 600.0

    def __init__(self, site: str) -> None:
        self._pause = self.PAUSES.get(site, 0.0)
        self._next = 0.0
        self._lock = Lock()

    def wait(self) -> None:
        # Look again after waiting, since the site may have asked for a longer break by then.
        while True:
            with self._lock:
                now = time.monotonic()
                if now >= self._next:
                    self._next = now + self._pause
                    return
                left = self._next - now
            time.sleep(left)

    def hold(self, error: HTTPError, attempt: int) -> None:
        """Leave the site alone for as long as it asks, or for longer each time if it doesn't."""
        asked = (error.headers.get("Retry-After") or "").strip()
        seconds = float(asked) if asked.isdecimal() else self.FIRST_HOLD * 2**attempt
        with self._lock:
            self._next = max(self._next, time.monotonic() + min(seconds, self.LONGEST_HOLD))


_queues: dict[str, _Queue] = {}


def fetch(url: str, attempts: int = 6, request: Request | None = None) -> bytes:
    request = request or Request(url)
    request.add_header("User-Agent", "grocery-price-compare/1.0")
    site = urlsplit(url).netloc
    queue = _queues.setdefault(site, _Queue(site))
    for attempt in range(attempts):
        queue.wait()
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except (OSError, HTTPException) as error:
            status = error.code if isinstance(error, HTTPError) else None
            refused = status is not None and status < 500 and status != 429
            if refused or attempt == attempts - 1:
                kind = Missing if status == 404 else UpdateError
                raise kind(f"Couldn't download {url}: {error}") from error
            if isinstance(error, HTTPError) and status == 429:
                queue.hold(error, attempt)
            else:
                time.sleep(2**attempt)
    raise AssertionError("unreachable")


def fetch_text(url: str) -> str:
    return fetch(url).decode("utf-8", "replace")


def fetch_json(url: str, request: Request | None = None) -> Any:
    try:
        return json.loads(fetch(url, request=request))
    except ValueError as error:
        raise UpdateError(f"{url} didn't return the data PricePal expected.") from error
