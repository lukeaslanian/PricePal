"""Fetching pages politely, with retries."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

WORKERS = 4  # Few enough to be polite.

Progress = Callable[[int, int], None]


def no_progress(done: int, total: int) -> None:
    pass


class UpdateError(Exception):
    """Prices couldn't be downloaded. Existing catalogs are left as they were."""


class Missing(UpdateError):
    """The page doesn't exist."""


def fetch(url: str, attempts: int = 6, request: Request | None = None) -> bytes:
    request = request or Request(url)
    request.add_header("User-Agent", "grocery-price-compare/1.0")
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except (OSError, HTTPException) as error:
            status = error.code if isinstance(error, HTTPError) else None
            refused = status is not None and status < 500 and status != 429
            if refused or attempt == attempts - 1:
                kind = Missing if status == 404 else UpdateError
                raise kind(f"Couldn't download {url}: {error}") from error
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def fetch_text(url: str) -> str:
    return fetch(url).decode("utf-8", "replace")


def fetch_json(url: str, request: Request | None = None) -> Any:
    try:
        return json.loads(fetch(url, request=request))
    except ValueError as error:
        raise UpdateError(f"{url} didn't return the data PricePal expected.") from error
