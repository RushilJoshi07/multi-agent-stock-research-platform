"""The client says who is asking, or doesn't start, and refuses answers it can't rely on."""

import pytest
from pydantic import SecretStr

from core.config import Settings
from data_sources.client import SourceUnavailable
from data_sources.edgar import cli
from data_sources.edgar.client import ContactMissing, EdgarClient, edgar_client


@pytest.mark.parametrize(
    "line", ["", "  ", "Fathom your-email@example.com", "Fathom x@EXAMPLE.COM", "no address"]
)
def test_it_refuses_to_start_without_a_real_contact(session_factory, tmp_path, line) -> None:
    with pytest.raises(ContactMissing) as error:
        EdgarClient(SecretStr(line), session_factory, tmp_path)
    assert not line.strip() or line not in str(error.value)


def test_the_command_says_so_and_asks_nothing(web, monkeypatch, database_url, capsys) -> None:
    empty = Settings(_env_file=None, sec_edgar_user_agent=SecretStr(""))
    monkeypatch.setattr(cli, "edgar_client", lambda sessions: edgar_client(sessions, empty))
    assert cli.main(["fetch", "ORCL"]) == 1
    assert "SEC_EDGAR_USER_AGENT" in capsys.readouterr().out
    assert web.calls == []


def test_every_request_carries_the_contact_and_goes_to_the_right_host(
    web, edgar, tickers, oracle
) -> None:
    web.reply(tickers, *oracle)
    edgar.tickers()
    edgar.submissions("0001341439")
    edgar.facts("0001341439")
    assert [call["url"] for call in web.calls] == [
        "https://www.sec.gov/files/company_tickers.json",
        "https://data.sec.gov/submissions/CIK0001341439.json",
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0001341439.json",
    ]
    assert {call["headers"]["User-Agent"] for call in web.calls} == {"Tests tests@fathom.invalid"}


def test_the_two_hosts_share_one_pace(edgar) -> None:
    assert edgar.lists._pacer is edgar.companies._pacer


@pytest.mark.parametrize("answer", [{}, [], {"0": {"symbol": "ORCL"}}])
def test_a_damaged_ticker_list_is_unavailable(web, edgar, answer) -> None:
    # Otherwise every ticker would be reported as unknown.
    web.reply(answer)
    with pytest.raises(SourceUnavailable):
        edgar.tickers()


def test_an_answer_about_another_company_is_refused(web, edgar, skydance) -> None:
    web.reply(skydance)
    with pytest.raises(SourceUnavailable):
        edgar.submissions("0001341439")


@pytest.mark.parametrize(
    ("url", "text"),
    [
        (None, "Set DATABASE_URL"),
        ("", "Set DATABASE_URL"),
        ("postgresql://u:secret@localhost:5433/fathom", "not the database fathom"),
        ("postgresql://u:secret@localhost:5433/x?dbname=fathom", "not the database fathom"),
        ("postgresql://u:secret@localhost:5432/x", "Refusing"),
        ("postgresql://u:secret@localhost:1/x", "can't be used"),
        ("no url with a secret", "can't be used"),
    ],
)
@pytest.mark.parametrize("command", ["fetch", "coverage"])
def test_the_command_needs_the_right_database(web, monkeypatch, capsys, command, url, text) -> None:
    if url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", url)
    assert cli.main([command, "ORCL"]) == 1
    printed = capsys.readouterr().out
    assert text in printed and printed.count("\n") == 1 and "secret" not in printed
    assert web.calls == []


def test_the_command_needs_the_source_tables(monkeypatch, database_url, capsys) -> None:
    monkeypatch.setattr(cli, "TABLES_NEEDED", "no_such_table")
    assert cli.main(["coverage", "ORCL"]) == 1
    assert "has no tables for this" in capsys.readouterr().out
