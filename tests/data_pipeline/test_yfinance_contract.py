"""The real yfinance, fed hand-made answers instead of the network.

The other tests replace yfinance with FakeYahoo. These check that yfinance itself behaves the way
FakeYahoo says, so an upgrade that changes it fails here. The JSON has the shape yfinance 1.5.1
parses and made-up numbers; it is not a captured Yahoo response.
"""

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
import yfinance as yf
from yfinance._http import HTTPError
from yfinance.base import TickerBase
from yfinance.data import YfData
from yfinance.exceptions import YFRateLimitError

from data_pipeline.fetch.client import FetchError, RateLimited
from data_pipeline.fetch.corporate_actions import fetch_corporate_actions
from data_pipeline.fetch.metadata import fetch_metadata
from data_pipeline.fetch.prices import fetch_prices

NEW_YORK = ZoneInfo("America/New_York")
DAYS = [date(2026, 11, day) for day in (10, 11, 12, 13)]


def opening(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 9, 30, tzinfo=NEW_YORK).timestamp())


Values = list[float | None]


def chart(closes: Values, volumes: Values, adjusted: Values) -> dict:
    split_day = opening(DAYS[3])
    return {
        "chart": {
            "error": None,
            "result": [
                {
                    "meta": {
                        "instrumentType": "EQUITY",
                        "exchangeTimezoneName": "America/New_York",
                        "currency": "USD",
                        "validRanges": ["1d", "max"],
                        "priceHint": 2,
                    },
                    "timestamp": [opening(day) for day in DAYS],
                    "events": {
                        "splits": {
                            str(split_day): {
                                "date": split_day,
                                "numerator": 4,
                                "denominator": 1,
                                "splitRatio": "4:1",
                            }
                        },
                        "dividends": {
                            str(opening(DAYS[1])): {"date": opening(DAYS[1]), "amount": 0.25}
                        },
                    },
                    "indicators": {
                        "quote": [
                            {
                                **{name: closes for name in ("open", "high", "low", "close")},
                                "volume": volumes,
                            }
                        ],
                        "adjclose": [{"adjclose": adjusted}],
                    },
                }
            ],
        }
    }


Answer = Callable[[], object]


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Callable[[Answer], None]:
    """Make every request yfinance sends return `reply()`."""

    def install(reply: Answer) -> None:
        monkeypatch.setattr(YfData, "get", lambda *_, **__: reply())
        monkeypatch.setattr(YfData, "cache_get", lambda *_, **__: reply())

    monkeypatch.setattr(TickerBase, "_get_ticker_tz", lambda *_, **__: "America/New_York")
    return install


def test_prices_incomplete_days_and_actions(answer: Callable[[Answer], None]) -> None:
    data = chart(
        closes=[400.0, None, 408.0, 100.0],
        volumes=[1000, None, None, 4000],
        adjusted=[100.0, None, 102.0, 100.0],
    )
    answer(lambda: SimpleNamespace(text="", json=lambda: data))

    fetched = fetch_prices("AAPL", DAYS[0], DAYS[3])

    # The 11th has no values at all and the 12th has a price but no volume.
    assert [day.date() for day in fetched.bars.index] == [DAYS[0], DAYS[3]]
    assert fetched.unpriced == [DAYS[1]]
    assert [day.date() for day in fetched.priced.index] == [DAYS[0], DAYS[2], DAYS[3]]
    first = fetched.bars.iloc[0]
    assert (first["raw_open"], first["raw_close"], first["raw_volume"]) == (400, 400, 1000)
    assert (first["adj_open"], first["adj_close"]) == (100, 100)

    assert fetch_corporate_actions("AAPL", DAYS[3]) == [
        {"action_type": "dividend", "action_date": DAYS[1], "value": Decimal("0.25")},
        {"action_type": "split", "action_date": DAYS[3], "value": Decimal("4.0")},
    ]


@pytest.mark.parametrize(
    "fetch",
    [lambda: fetch_prices("X", DAYS[0], DAYS[3]), lambda: fetch_corporate_actions("X", DAYS[3])],
)
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (ConnectionError("reset by peer"), FetchError),
        (YFRateLimitError(), RateLimited),
    ],
)
def test_errors_reach_the_caller(
    answer: Callable[[Answer], None],
    fetch: Callable[[], object],
    error: Exception,
    expected: type[Exception],
) -> None:
    def refuse() -> None:
        raise error

    answer(refuse)
    with pytest.raises(expected, match=str(error)):
        fetch()
    assert yf.config.debug.hide_exceptions, "the setting is only changed for our own requests"


def test_days_after_the_last_one_asked_for_are_dropped(
    answer: Callable[[Answer], None],
) -> None:
    """The answer holds four days whatever was asked. yfinance itself removes only the newest."""
    data = chart(closes=[100.0] * 4, volumes=[1000] * 4, adjusted=[100.0] * 4)
    answer(lambda: SimpleNamespace(text="", json=lambda: data))

    fetched = fetch_prices("AAPL", DAYS[0], last_day=DAYS[1])

    assert [day.date() for day in fetched.bars.index] == DAYS[:2]
    actions = fetch_corporate_actions("AAPL", last_day=DAYS[1])
    assert [action["action_type"] for action in actions] == ["dividend"]


@pytest.mark.parametrize("broken", ["quoteSummary", "/v7/finance/quote"])
def test_half_a_metadata_answer_is_an_error(monkeypatch: pytest.MonkeyPatch, broken: str) -> None:
    """`Ticker.info` joins two requests, and by default hides it when either one fails."""

    def reply(_self, url: str, params: dict | None = None) -> dict:
        if broken in url:
            raise HTTPError("HTTP Error 500", response=SimpleNamespace(text=""))
        if "quoteSummary" in url:
            profile = {"sector": "Technology", "industry": "Software"}
            return {"quoteSummary": {"result": [{"assetProfile": profile}]}}
        return {"quoteResponse": {"result": [{"symbol": "AAPL", "regularMarketPrice": 1.0}]}}

    monkeypatch.setattr(YfData, "get_raw_json", reply)
    with pytest.raises(FetchError, match="500"):
        fetch_metadata("AAPL")


def test_an_unknown_ticker_is_an_error_not_an_empty_table(
    answer: Callable[[Answer], None],
) -> None:
    data = {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data"}}}
    answer(lambda: SimpleNamespace(text="", json=lambda: data))
    with pytest.raises(FetchError, match="No data"):
        fetch_prices("NOPE", DAYS[0], DAYS[3])
