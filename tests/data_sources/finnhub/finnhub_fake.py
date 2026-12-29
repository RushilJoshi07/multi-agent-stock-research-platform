"""A made-up Finnhub. The structure is that of a real answer; every text and number is invented."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import requests


def today() -> date:
    return datetime.now(tz=UTC).date()


def day(days_ago: int) -> date:
    return today() - timedelta(days=days_ago)


def noon(days_ago: int) -> datetime:
    return datetime.combine(day(days_ago), time(12), tzinfo=UTC)


def article(number: int, published: datetime, **changes: Any) -> dict[str, Any]:
    return {
        "category": "company",
        "datetime": int(published.timestamp()),
        "headline": f"Made-up headline {number}",
        "id": number,
        "image": "",
        "related": "ORCL",
        "source": "Example Wire",
        "summary": f"Made-up summary {number}",
        "url": f"https://finnhub.example/api/news?id={number}",
        **changes,
    }


class FakeFinnhub:
    """Holds articles per symbol and answers like the real one: newest first, [] for anything
    unknown. With `limit`, it leaves out the rest without a word."""

    def __init__(self) -> None:
        self.articles: dict[str, list[dict[str, Any]]] = {}
        self.limit: int | None = None
        self.keeps_newest = True
        self.fails: Callable[[dict[str, str]], bool] = lambda params: False
        self.asked: list[tuple[str, str, str]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        params = kwargs["params"]
        assert (method, url) == ("GET", "https://finnhub.io/api/v1/company-news")
        assert kwargs["headers"] == {"X-Finnhub-Token": "SECRET-KEY"}
        self.asked.append((params["symbol"], params["from"], params["to"]))
        found = [
            given
            for given in self.articles.get(params["symbol"], [])
            if params["from"]
            <= datetime.fromtimestamp(given["datetime"], tz=UTC).date().isoformat()
            <= params["to"]
        ]
        found.sort(key=lambda given: given["datetime"], reverse=True)
        if self.limit:
            found = found[: self.limit] if self.keeps_newest else found[-self.limit :]
        made = requests.Response()
        made.status_code = 401 if self.fails(params) else 200
        made._content = requests.compat.json.dumps(found).encode()
        return made
