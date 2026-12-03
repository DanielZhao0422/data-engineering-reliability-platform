"""Pure request validation and execution budget accounting."""

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from .config import MAX_DOWNLOAD_BYTES, MAX_PAGE_SIZE, MAX_REQUESTS, SOURCE_ENDPOINT
from .contracts import RequestWindow, parse_timestamp

ITEMS_ENDPOINT = f"{SOURCE_ENDPOINT}/collections/continuous/items"
ALLOWED = {
    "f",
    "limit",
    "monitoring_location_id",
    "parameter_code",
    "time_series_id",
    "statistic_id",
    "datetime",
    "last_modified",
    "cursor",
}


def request_scope(url: str) -> dict[str, str]:
    if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f#\\]", url):
        raise ValueError("unsafe request URL")
    parts = urlsplit(url)
    if parts._replace(query="").geturl() != ITEMS_ENDPOINT:
        raise ValueError("expected the official HTTPS continuous items endpoint")
    pairs = parse_qsl(
        parts.query,
        keep_blank_values=True,
        strict_parsing=True,
        max_num_fields=len(ALLOWED),
        errors="strict",
    )
    params = dict(pairs)
    if (
        len(pairs) != len(params)
        or params.keys() - ALLOWED
        or any(not value or re.search(r"[\x00-\x1f\x7f]", value) for value in params.values())
    ):
        raise ValueError("unexpected, duplicate or empty request parameters")
    limit = params.get("limit", "")
    if not re.fullmatch(r"[0-9]{1,4}", limit) or not 1 <= int(limit) <= MAX_PAGE_SIZE:
        raise ValueError("invalid explicit page size")
    if params.get("f") != "json":
        raise ValueError("expected explicit JSON response format")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", params.get("time_series_id", "")):
        raise ValueError("expected a scoped time series")
    bounds = params.get("datetime", "").split("/")
    if len(bounds) != 2:
        raise ValueError("expected a bounded event-time interval")
    RequestWindow(parse_timestamp(bounds[0]), parse_timestamp(bounds[1]))
    return params


@dataclass
class PaginationChain:
    initial_url: str
    _expected: dict[str, str] = field(init=False, repr=False)
    _seen: set[str] = field(init=False, default_factory=set, repr=False)

    def __post_init__(self) -> None:
        self._expected = request_scope(self.initial_url)
        if "cursor" in self._expected:
            raise ValueError("initial URL must start without a cursor")

    def accept_next(self, url: str) -> str:
        params = request_scope(url)
        cursor = params.pop("cursor", None)
        if cursor is None or cursor in self._seen:
            raise ValueError("continuation cursor is missing or repeated")
        if params != self._expected:
            raise ValueError("continuation changed the request scope")
        self._seen.add(cursor)
        return url


@dataclass
class RequestBudget:
    """Charge every attempt and each body chunk, including retries and errors."""

    max_requests: int
    max_bytes: int
    _requests: int = field(init=False, default=0)
    _downloaded: int = field(init=False, default=0)

    def __post_init__(self) -> None:
        if type(self.max_requests) is not int or not 1 <= self.max_requests <= MAX_REQUESTS:
            raise ValueError("invalid request budget")
        if type(self.max_bytes) is not int or not 1 <= self.max_bytes <= MAX_DOWNLOAD_BYTES:
            raise ValueError("invalid response byte budget")

    @property
    def bytes_remaining(self) -> int:
        return self.max_bytes - self._downloaded

    @property
    def attempts(self) -> int:
        return self._requests

    @property
    def downloaded_bytes(self) -> int:
        return self._downloaded

    def reserve_attempt(self) -> None:
        if self._requests >= self.max_requests or not self.bytes_remaining:
            raise ValueError("request or response budget exhausted")
        self._requests += 1

    def account_chunk(self, size: int) -> None:
        if type(size) is not int or not self._requests or not 0 <= size <= self.bytes_remaining:
            raise ValueError("invalid read or response budget exceeded")
        self._downloaded += size
