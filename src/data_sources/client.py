"""One way to ask an outside source a question: paced, cached, retried, and written down.

Used by the SEC, Finnhub and Alpaca clients. What it promises:
- never more requests per second than this source's limit, whichever client object asks. Two
  processes at once are not coordinated;
- the same question within `cache_for` is answered from the stored copy, with the time it was really
  fetched, never the current time;
- a short failure is retried; a lasting one raises SourceUnavailable, never an empty answer;
- every question that reached the network is a row in source_fetches, failures included.

Keys go in `headers`, which are never stored, logged or put in an error message. Never put a key in
`params`: those are stored.
"""

import gzip
import hashlib
import json
import logging
import os
import threading
import time
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import requests
from sqlalchemy.orm import Session, sessionmaker
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt

from data_sources.formats import Outcome, Source
from data_sources.models import SourceFetch

logger = logging.getLogger(__name__)

TIMEOUT_S = 30
ATTEMPTS = 4
FIRST_WAIT_S = 2
# A source that asks for a longer pause than this is reported as unavailable instead.
LONGEST_WAIT_S = 120
# Requests per second, all well below what the source allows.
LIMITS = {
    Source.SEC: 5,  # allowed: 10
    Source.FINNHUB: 0.5,  # allowed: 60 a minute
    Source.ALPACA: 2,  # allowed: 200 a minute
}


BROKEN_CONNECTION = (
    requests.ConnectionError,
    requests.Timeout,
    # The connection broke in the middle of a long answer. Not a ConnectionError in requests.
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ContentDecodingError,
)


class SourceUnavailable(Exception):
    """The source gave no usable answer. Reported as "unavailable", never as "nothing found"."""

    def __init__(self, source: Source, reason: str, http_status: int | None = None) -> None:
        super().__init__(f"{source} is unavailable: {reason}")
        self.source = source
        self.reason = reason
        self.http_status = http_status


class NotFound(SourceUnavailable):
    """The source answered that it has no such thing (404). Not retried. A client may know that this
    means something harmless; if it doesn't, it stays an unavailable source."""

    def __init__(
        self, source: Source, reason: str, http_status: int | None = None, meaning: str = ""
    ) -> None:
        super().__init__(source, reason, http_status)
        self.meaning = meaning
        if meaning:
            self.args = (f"{meaning} ({reason})",)


@dataclass(frozen=True)
class Answer:
    data: Any
    fetched_at: datetime  # when it came from the source, also if it now comes from the cache
    fetch_id: int  # the row in source_fetches
    from_cache: bool = False


class Pacer:
    """Lets one request through per interval, whichever thread asks."""

    def __init__(self, per_second: float) -> None:
        self._interval = 1 / per_second
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                time.sleep(self._next - now)
                now = self._next
            self._next = now + self._interval


PACERS = {source: Pacer(per_second) for source, per_second in LIMITS.items()}


class _Retry(Exception):
    """A failure worth another attempt."""

    def __init__(self, reason: str, status: int | None = None, wait: float | None = None) -> None:
        super().__init__(reason)
        self.reason, self.http_status, self.wait = reason, status, wait


class SourceClient:
    """`cache_dir` must be outside git, because some sources don't allow their data to be
    republished."""

    def __init__(
        self,
        source: Source,
        base_url: str,
        headers: Mapping[str, str],
        session_factory: sessionmaker[Session],
        cache_dir: Path,
    ) -> None:
        if not base_url.startswith("https://"):
            raise ValueError(f"{source} must be asked over https")
        for name, value in headers.items():
            # requests would refuse these too, with the key in the text of its error.
            if not value or value != value.strip() or not value.isprintable():
                raise ValueError(f"{source}: the header {name} is empty or malformed")
        self.source = source
        self._base_url = base_url.rstrip("/")
        self._headers = dict(headers)
        self._pacer = PACERS[source]
        self._session_factory = session_factory
        self._cache_dir = cache_dir / source

    def get(
        self,
        path: str,
        params: Mapping[str, str] | None = None,
        cache_for: timedelta = timedelta(0),
        is_empty: Callable[[Any], bool] = lambda data: not data,
        not_found: str = "",
    ) -> Answer:
        """The parsed JSON answer. Raises SourceUnavailable, or NotFound for a 404.

        `is_empty` says when an answer counts as "nothing there" in source_fetches. `not_found` is
        for a question where a 404 is an ordinary answer: what it means, in words. It is then stored
        as "nothing there" too, and named so, not "unavailable".
        """
        params = dict(params or {})
        cached = self._read_cache(path, params, cache_for)
        if cached:
            return cached

        requested_at = datetime.now(tz=UTC)
        attempts = 0

        def attempt() -> tuple[Any, int]:
            nonlocal attempts
            attempts += 1
            return self._ask("GET", path, params)

        try:
            data, status = Retrying(
                retry=retry_if_exception(_worth_retrying),
                stop=stop_after_attempt(ATTEMPTS),
                wait=_wait,
                reraise=True,
            )(attempt)
        except (_Retry, SourceUnavailable) as exc:
            error = (
                SourceUnavailable(self.source, exc.reason, exc.http_status)
                if isinstance(exc, _Retry)
                else exc
            )
            expected = isinstance(error, NotFound) and bool(not_found)
            if expected:
                error = NotFound(self.source, error.reason, error.http_status, not_found)
            logger.warning("%s %s: %s after %d attempt(s)", self.source, path, error, attempts)
            self._record(
                path,
                params,
                Outcome.EMPTY if expected else Outcome.UNAVAILABLE,
                requested_at,
                attempts,
                error.http_status,
                str(error) if expected else error.reason,
            )
            # Not "from exc": the original text can contain the address or a header.
            raise error from None

        outcome = Outcome.EMPTY if is_empty(data) else Outcome.OK
        fetch_id, fetched_at = self._record(path, params, outcome, requested_at, attempts, status)
        answer = Answer(data, fetched_at, fetch_id)
        if cache_for:
            self._write_cache(path, params, answer)
        return answer

    def send(self, path: str, body: Mapping[str, str]) -> Answer:
        """POST `body` once. Never repeated here: after a timeout nobody knows whether it arrived,
        so the caller has to look first. SourceUnavailable carries the source's own reason."""
        requested_at = datetime.now(tz=UTC)
        body = dict(body)
        try:
            data, status = self._ask("POST", path, body)
        except (_Retry, SourceUnavailable) as exc:
            error, http_status = exc.reason, exc.http_status
            self._record(path, body, Outcome.UNAVAILABLE, requested_at, 1, http_status, error)
            raise SourceUnavailable(self.source, error, http_status) from None
        fetch_id, fetched_at = self._record(path, body, Outcome.OK, requested_at, 1, status)
        return Answer(data, fetched_at, fetch_id)

    def record_not_covered(self, path: str, params: Mapping[str, str], reason: str) -> int:
        """Note a question that wasn't asked, because the source can't know the answer."""
        now = datetime.now(tz=UTC)
        return self._record(path, dict(params), Outcome.NOT_COVERED, now, 0, None, reason)[0]

    def _ask(self, method: str, path: str, content: dict[str, str]) -> tuple[Any, int]:
        if not path.startswith("/") or path.startswith("//"):
            # "@evil.example" behind the address would send the headers, key included, to that host.
            raise ValueError(f"{self.source}: a path must begin with one slash")
        self._pacer.wait()
        try:
            response = requests.request(
                method,
                self._base_url + path,
                params=content if method == "GET" else None,
                json=content if method == "POST" else None,
                headers=self._headers,
                timeout=TIMEOUT_S,
                # A redirect could carry the key to another host.
                allow_redirects=False,
            )
        except BROKEN_CONNECTION as exc:
            # Only the kind of failure: the full text can contain the address with its parameters.
            raise _Retry(type(exc).__name__) from None
        except requests.RequestException as exc:
            raise SourceUnavailable(self.source, type(exc).__name__) from None

        status = response.status_code
        if status == 429 or status >= 500:
            raise _Retry(f"HTTP {status}", status, _retry_after(response))
        if status == 404:
            raise NotFound(self.source, "HTTP 404", status)
        if status not in (200, 201):
            reason = f"HTTP {status}"
            if method == "POST":
                # "This order already exists" and "not enough money" are different answers.
                reason += f": {response.text[:300]}"
            raise SourceUnavailable(self.source, reason, status)
        try:
            return response.json(), status
        except requests.JSONDecodeError:
            # Often an error page sent with status 200.
            raise _Retry("the answer is not JSON", status) from None

    def _record(
        self,
        path: str,
        params: dict[str, str],
        outcome: Outcome,
        requested_at: datetime,
        attempts: int,
        http_status: int | None,
        error: str | None = None,
    ) -> tuple[int, datetime]:
        row = SourceFetch(
            source=self.source,
            endpoint=path,
            params=params,
            outcome=outcome,
            http_status=http_status,
            attempts=attempts,
            error=error,
            requested_at=requested_at,
            fetched_at=datetime.now(tz=UTC),
        )
        with self._session_factory.begin() as session:
            session.add(row)
            session.flush()
            return row.id, row.fetched_at

    # The cache: one small file per question. An answer can be 4 MB, too much for a database row
    # that is read once.

    def _cache_file(self, path: str, params: dict[str, str]) -> Path:
        # The database is part of the question: fetch_id points into one database only.
        bind = self._session_factory.kw["bind"]
        question = json.dumps(
            [str(bind.url.database), self._base_url, path, sorted(params.items())]
        )
        return self._cache_dir / f"{hashlib.sha256(question.encode()).hexdigest()}.json.gz"

    def _read_cache(self, path: str, params: dict[str, str], cache_for: timedelta) -> Answer | None:
        file = self._cache_file(path, params)
        if not cache_for or not file.exists():
            return None
        try:
            stored = json.loads(gzip.decompress(file.read_bytes()))
            fetched_at = datetime.fromisoformat(stored["fetched_at"])
        except (OSError, EOFError, ValueError, KeyError, zlib.error):
            return None  # damaged, for example by a crash while writing: ask again
        if datetime.now(tz=UTC) - fetched_at > cache_for:
            return None
        with self._session_factory() as session:
            row = session.get(SourceFetch, stored["fetch_id"])
            # A database built anew starts counting at 1 again: the number may be another's.
            if row is None or (row.source, row.endpoint, row.params, row.fetched_at) != (
                self.source,
                path,
                params,
                fetched_at,
            ):
                return None
        return Answer(stored["data"], fetched_at, stored["fetch_id"], from_cache=True)

    def _write_cache(self, path: str, params: dict[str, str], answer: Answer) -> None:
        file = self._cache_file(path, params)
        content = {
            "data": answer.data,
            "fetched_at": answer.fetched_at.isoformat(),
            "fetch_id": answer.fetch_id,
        }
        temporary = file.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(gzip.compress(json.dumps(content).encode()))
            temporary.replace(file)
        except OSError as exc:  # for example a full disk. The answer itself is good.
            logger.warning("%s: the answer could not be cached: %s", self.source, exc)


def _worth_retrying(exc: BaseException) -> bool:
    return isinstance(exc, _Retry) and (exc.wait is None or exc.wait <= LONGEST_WAIT_S)


def _wait(state: RetryCallState) -> float:
    failure = state.outcome.exception()
    return failure.wait or FIRST_WAIT_S * 2 ** (state.attempt_number - 1)


def _retry_after(response: requests.Response) -> float | None:
    value = response.headers.get("Retry-After", "")
    return float(value) if value.isdigit() else None
