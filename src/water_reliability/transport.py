"""Bounded direct HTTPS transport. Imports and construction make no requests."""

import http.client
import re
import ssl
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Callable
from urllib.parse import urlsplit

from .config import MAX_PAGE_BYTES, SOURCE_ENDPOINT
from .request_guard import RequestBudget

MAX_URL = 8192
ENDPOINTS = frozenset(
    f"{SOURCE_ENDPOINT}/collections/{name}/items"
    for name in ("continuous", "monitoring-locations", "time-series-metadata")
)
TRANSIENT = frozenset({500, 502, 503, 504})
MEDIA = frozenset({"application/json", "application/geo+json"})


class AcquisitionError(ValueError):
    """Messages carry stable error codes only, without remote or credential text."""


@dataclass(frozen=True)
class Response:
    status: int | None
    body: bytes
    acquired_at: datetime
    content_type: str | None = None
    retry_after_seconds: int | None = None
    error: str | None = None
    rate_limit: int | None = None
    rate_remaining: int | None = None


def retry_after(text: str | None, now: datetime) -> int | None:
    if not text:
        return None
    if re.fullmatch(r"[0-9]{1,12}", text):
        return int(text)
    try:
        stamp = parsedate_to_datetime(text)
        if stamp.utcoffset() is None:
            return None
        return max(0, int((stamp.astimezone(UTC) - now).total_seconds() + 0.999999))
    except (ValueError, TypeError, OverflowError):
        return None


def safe_count(text: str | None) -> int | None:
    return int(text) if text and re.fullmatch(r"[0-9]{1,12}", text) else None


class HttpsTransport:
    def __init__(self, connect_timeout: int, read_timeout: int, api_key: str | None = None):
        if api_key is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", api_key):
            raise AcquisitionError("invalid_credential_format")
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self._api_key = api_key

    def __call__(
        self,
        url: str,
        budget: RequestBudget,
        page_bytes: int,
        deadline: float,
        *,
        query: bytes | None = None,
    ) -> Response:
        parts = urlsplit(url)
        if (
            len(url) > MAX_URL
            or parts._replace(query="").geturl() not in ENDPOINTS
            or re.search(r"[\x00-\x20\x7f#\\]", url)
        ):
            raise AcquisitionError("unsafe_destination")
        if query is not None and (parts.path.endswith("/continuous/items") or len(query) > 4096):
            raise AcquisitionError("invalid_metadata_query")
        headers = {
            "Accept": "application/geo+json, application/json",
            "Accept-Encoding": "identity",
            "User-Agent": "water-reliability/0.1",
        }
        if self._api_key:
            headers["X-Api-Key"] = self._api_key
        if query is not None:
            headers["Content-Type"] = "application/query-cql-json"
        status = media = retry = rate_limit = rate_remaining = error = None
        body = bytearray()
        connection = http.client.HTTPSConnection(
            parts.hostname,
            timeout=max(0.001, min(self.connect_timeout, deadline - time.monotonic())),
            context=ssl.create_default_context(),
        )
        try:
            connection.connect()
            sock = connection.sock

            def set_read_timeout():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                sock.settimeout(min(self.read_timeout, remaining))

            set_read_timeout()
            connection.request(
                "POST" if query is not None else "GET",
                parts.path + "?" + parts.query,
                body=query,
                headers=headers,
            )
            reply = connection.getresponse()
            with reply:
                status = reply.status
                media_value = reply.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                media = media_value if media_value in MEDIA else None
                retry = retry_after(reply.getheader("Retry-After"), datetime.now(UTC))
                rate_limit = safe_count(reply.getheader("X-RateLimit-Limit"))
                rate_remaining = safe_count(reply.getheader("X-RateLimit-Remaining"))
                encoding = reply.getheader("Content-Encoding", "identity").strip().lower()
                limit = min(page_bytes, budget.bytes_remaining)
                declared = reply.length
                if encoding != "identity":
                    error = "unsupported_content_encoding"
                elif declared is not None and declared > limit:
                    error = "response_byte_limit"
                else:
                    while len(body) < limit and not reply.isclosed():
                        set_read_timeout()
                        chunk = reply.read1(min(16384, limit - len(body)))
                        if not chunk:
                            break
                        budget.account_chunk(len(chunk))
                        body.extend(chunk)
                    if declared is not None and len(body) != declared:
                        error = "truncated_response"
                    elif len(body) == limit and not reply.isclosed():
                        error = "response_byte_limit"
        except http.client.IncompleteRead as exc:
            if exc.partial:
                budget.account_chunk(len(exc.partial))
                body.extend(exc.partial)
            error = "truncated_response"
        except ssl.SSLError:
            error = "tls_failure"
        except TimeoutError:
            error = "timeout"
        except (OSError, http.client.HTTPException):
            error = "network_failure"
        finally:
            connection.close()
        if self._api_key and self._api_key.encode("ascii") in body:
            body.clear()
            error = "credential_echo"
        return Response(
            status, bytes(body), datetime.now(UTC), media, retry, error, rate_limit, rate_remaining
        )


class RollingQuota:
    """Process-local rolling attempt accounting. Replace with durable admission for scheduling."""

    def __init__(self):
        self._attempts = deque()

    def debit(self, now: float) -> None:
        while self._attempts and self._attempts[0] <= now - 86400:
            self._attempts.popleft()
        if len(self._attempts) >= 320 or sum(ts > now - 3600 for ts in self._attempts) >= 40:
            raise AcquisitionError("rolling_attempt_limit")
        self._attempts.append(now)


class BoundedClient:
    def __init__(
        self,
        transport,
        budget: RequestBudget,
        *,
        duration: int,
        request_timeout: int,
        page_bytes: int = MAX_PAGE_BYTES,
        retries: int = 1,
        quota=None,
        spacing: float = 0,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        if not 1 <= page_bytes <= MAX_PAGE_BYTES or retries not in (0, 1):
            raise ValueError("invalid page or retry limit")
        if not 0 < request_timeout <= 60 or not 0 < duration <= 3600 or spacing < 0:
            raise ValueError("invalid request timing limits")
        self.transport = transport
        self.budget = budget
        self.clock, self.sleep = clock, sleep
        self.started = clock()
        self.deadline = self.started + duration
        self.request_timeout = request_timeout
        self.page_bytes = page_bytes
        self.retries = retries
        self.quota = quota if quota is not None else RollingQuota()
        self.spacing = spacing
        self._last_start = None
        self._deferred = False
        self.retry_count = 0

    def fetch(
        self,
        url: str,
        record: Callable[[int, Response | None], None],
        *,
        query: bytes | None = None,
    ) -> tuple[int, Response]:
        if self._deferred:
            raise AcquisitionError("rate_limited")
        for retry in range(self.retries + 1):
            if self._last_start is not None:
                self._wait(max(0, self._last_start + self.spacing - self.clock()))
            now = self.clock()
            self._wait(0)
            if self.budget.attempts >= self.budget.max_requests or not self.budget.bytes_remaining:
                raise AcquisitionError("execution_budget_exhausted")
            reservation = self.quota.debit(now)
            self.budget.reserve_attempt()
            number = self.budget.attempts
            record(number, None)
            self._wait(0)
            if retry:
                self.retry_count += 1
            self._last_start = now
            request_deadline = min(self.deadline, now + self.request_timeout)
            response = self.transport(
                url,
                self.budget,
                self.page_bytes,
                request_deadline,
                query=query,
            )
            if reservation is not None:
                self.quota.response(reservation, response)
            record(number, response)
            if response.error == "credential_echo":
                raise AcquisitionError("credential_echo")
            if response.status == 429:
                self._deferred = True
                raise AcquisitionError("rate_limited")
            if response.rate_remaining == 0:
                self._deferred = True
            if self.clock() >= request_deadline:
                raise AcquisitionError("request_deadline")
            if response.error is None and response.status == 200:
                if response.content_type not in MEDIA:
                    raise AcquisitionError("unexpected_content_type")
                return number, response
            transient = response.error in {"timeout", "network_failure", "truncated_response"} or (
                response.error is None and response.status in TRANSIENT
            )
            code = response.error or f"http_{response.status}"
            if not transient or retry == self.retries:
                raise AcquisitionError(code)
            if self._deferred:
                raise AcquisitionError("rate_limited")
            self._wait(max(1, response.retry_after_seconds or 0))
        raise AssertionError("unreachable retry state")

    def _wait(self, delay: float) -> None:
        if self.clock() + delay >= self.deadline:
            raise AcquisitionError("execution_deadline")
        if delay:
            self.sleep(delay)
