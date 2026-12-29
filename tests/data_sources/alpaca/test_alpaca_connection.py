"""Only the paper account, exactly, and only `orders` can send."""

import pytest
from pydantic import SecretStr

from data_sources.alpaca.connection import AlpacaReader, DataClient, NotPaper, PaperClient
from data_sources.alpaca.orders import PaperOrders

NEEDS_PAPER = pytest.mark.parametrize("make", [PaperClient, PaperOrders])


@NEEDS_PAPER
@pytest.mark.parametrize("paper", ["", "True", "TRUE", " true", "true ", "yes", "1", "false"])
def test_paper_must_be_exactly_true(web, settings, make, paper) -> None:
    changed = settings.model_copy(update={"alpaca_paper": paper})
    with pytest.raises(NotPaper, match="ALPACA_PAPER"):
        make(changed, None)
    assert web.calls == []


@NEEDS_PAPER
@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://api.alpaca.markets", id="real-money"),
        pytest.param("https://broker.example", id="another-host"),
        pytest.param("http://paper-api.alpaca.markets", id="http"),
        pytest.param("https://paper-api.alpaca.markets.evil.example", id="longer-host"),
        pytest.param("https://paper-api.alpaca.markets@evil.example", id="user-part"),
        pytest.param("https://evil.example/https://paper-api.alpaca.markets", id="in-the-path"),
        pytest.param("https://paper-api.alpaca.markets/", id="slash"),
        pytest.param("", id="missing"),
    ],
)
def test_the_address_must_be_exactly_the_paper_one(web, settings, make, url) -> None:
    changed = settings.model_copy(update={"alpaca_trading_url": url})
    with pytest.raises(NotPaper, match="ALPACA_TRADING_URL"):
        make(changed, None)
    assert web.calls == []


def test_the_message_does_not_repeat_what_was_found(settings) -> None:
    """A key pasted on the wrong line must not end up in a log."""
    for name in ("alpaca_paper", "alpaca_trading_url"):
        with pytest.raises(NotPaper) as caught:
            PaperClient(settings.model_copy(update={name: "MY-KEY"}), None)
        assert "MY-KEY" not in str(caught.value)


@pytest.mark.parametrize("make", [DataClient, PaperClient, PaperOrders])
@pytest.mark.parametrize("name", ["alpaca_api_key_id", "alpaca_api_secret_key"])
def test_a_missing_key_is_refused(settings, make, name) -> None:
    with pytest.raises(ValueError, match="empty or malformed"):
        make(settings.model_copy(update={name: SecretStr("")}), None)


@pytest.mark.parametrize("make", [DataClient, PaperClient])
def test_a_reading_client_cannot_send(web, settings, session_factory, make) -> None:
    with pytest.raises(PermissionError):
        make(settings, session_factory).send("/v2/orders", {})
    assert web.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "https://api.alpaca.markets",
        "https://paper-api.alpaca.markets.evil.example",
        "https://data.alpaca.markets/",
        "https://broker.example",
    ],
)
def test_a_reader_accepts_only_the_two_known_addresses(settings, session_factory, url) -> None:
    with pytest.raises(ValueError, match="address"):
        AlpacaReader(url, settings, session_factory)


def test_a_reader_for_the_paper_address_checks_the_settings_too(settings, session_factory) -> None:
    changed = settings.model_copy(update={"alpaca_paper": "false"})
    with pytest.raises(NotPaper):
        AlpacaReader("https://paper-api.alpaca.markets", changed, session_factory)
