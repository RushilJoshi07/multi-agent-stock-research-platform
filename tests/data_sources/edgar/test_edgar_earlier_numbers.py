"""Companies that got a new SEC number: their older reports are under the earlier one."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from data_sources.as_of import BacktestReader
from data_sources.edgar.companies import EARLIER_NUMBERS, numbers
from data_sources.edgar.fetch import fetch_financials
from data_sources.edgar.read import figure_history, latest_figure, margin_history
from data_sources.formats import Figure, Margin
from data_sources.models import Filing

NEW, OLD = "0002115436", "0000034088"
LISTED = {"0": {"cik_str": int(NEW), "ticker": "XOM", "title": "Exxon Mobil Holdings Corp"}}
SPRING, SUMMER = ("2026-01-01", "2026-03-31"), ("2026-04-01", "2026-06-30")
# The last report before the change on 1 July 2026, and the first one after it.
MAY = ("old-may", "10-Q", "2026-05-04", "2026-05-04T20:00:00.000Z", SPRING[1])
AUGUST = ("both-august", "10-Q", "2026-08-03", "2026-08-03T20:00:00.000Z", SUMMER[1])
NOVEMBER = ("old-november", "10-Q", "2026-11-03", "2026-11-03T20:00:00.000Z", "2026-09-30")


def test_the_three_changes_and_where_they_are_written() -> None:
    assert {(c.ticker, c.cik, c.earlier_cik, c.first_day) for c in EARLIER_NUMBERS} == {
        ("XOM", "0002115436", "0000034088", date(2026, 7, 1)),
        ("BLK", "0002012383", "0001364742", date(2024, 10, 1)),
        ("SYY", "0002134688", "0000096021", date(2026, 12, 15)),
    }
    for change in EARLIER_NUMBERS:
        assert change.source.startswith(
            f"https://www.sec.gov/Archives/edgar/data/{int(change.cik)}/"
        )
        assert numbers(change.cik) == (change.cik, change.earlier_cik)
    assert numbers("0001341439") == ("0001341439",)


@pytest.fixture
def exxon(submissions, company_facts, joined):
    """What the SEC answers: the ticker list, then the new number, then the earlier one."""

    def report(filing, revenue, profit, period, cik=OLD):
        figures = (("Revenues", revenue, *period), ("NetIncomeLoss", profit, *period))
        return company_facts(*figures, cik=int(cik), number=filing[0], filed=filing[2])

    autumn = ("2026-07-01", "2026-09-30")
    return (
        LISTED,
        submissions(NEW, AUGUST),
        report(AUGUST, 200, 20, SUMMER, NEW),
        submissions(OLD, NOVEMBER, AUGUST, MAY),
        joined(
            report(MAY, 100, 10, SPRING),
            report(AUGUST, 200, 20, SUMMER),
            # The old company can go on filing, for the owners of its bonds. Not our company.
            report(NOVEMBER, 999, 99, autumn),
        ),
    )


@pytest.fixture
def stored(web, edgar, exxon, session_factory):
    web.reply(*exxon)
    summary = fetch_financials(["XOM"], session_factory, edgar)
    assert list(summary.stored) == ["XOM"], summary
    return summary.stored["XOM"]


@pytest.fixture
def read(session_factory):
    def run(function, what, at=datetime(2026, 12, 30, tzinfo=UTC)):
        with session_factory() as session:
            return function(BacktestReader(session, at), "XOM", what)

    return run


def test_the_older_reports_are_kept_under_the_number_they_were_filed_with(
    stored, session_factory
) -> None:
    with session_factory() as session:
        filings = session.execute(select(Filing.cik, Filing.accession_number)).all()
    # The report filed under both numbers is there once, and nothing of the old one's after it.
    assert sorted(filings) == [(OLD, "old-may"), (NEW, "both-august")]
    assert (stored.filings, stored.margins) == (2, 2)


def test_the_history_goes_on_across_the_change(stored, read) -> None:
    history = read(figure_history, Figure.REVENUE)
    assert [(row.value, row.period_end) for row in history] == [
        (200, date(2026, 6, 30)),
        (100, date(2026, 3, 31)),
    ]
    assert f"/data/{int(OLD)}/" in history[1].url
    assert [row.period_end.month for row in read(margin_history, Margin.NET)] == [6, 3]


def test_the_newest_report_is_the_one_of_that_moment(stored, read) -> None:
    before = read(latest_figure, Figure.REVENUE, datetime(2026, 7, 15, tzinfo=UTC))
    assert ([row.value for row in before.rows], before.report.period_end) == (
        [100],
        date(2026, 3, 31),
    )
    assert [row.value for row in read(latest_figure, Figure.REVENUE).rows] == [200]


def test_storing_it_again_adds_nothing(stored, web, edgar, exxon, session_factory) -> None:
    web.reply(*exxon)
    again = fetch_financials(["XOM"], session_factory, edgar).stored["XOM"]
    assert (again.filings, again.facts, again.margins, again.totals) == (0, 0, 0, 0)


@pytest.mark.parametrize(
    ("answered", "then"), [(3, (500, {})), (4, (500, {})), (3, (404, {})), (4, (404, {}))]
)
def test_nothing_is_stored_if_the_earlier_number_gives_no_answer(
    web, edgar, exxon, session_factory, sleeps, answered, then
) -> None:
    """Otherwise the company would look as if it had started this year. "Not found" is no answer
    either: these companies did report figures."""
    web.reply(*exxon[:answered], then)
    summary = fetch_financials(["XOM"], session_factory, edgar)
    assert (list(summary.unavailable), summary.stored) == (["XOM"], {})
    with session_factory() as session:
        assert session.scalars(select(Filing.accession_number)).all() == []
