"""Reports that are too old for the SEC's list of filings, so it doesn't say what period they are
about. What they don't give has to be marked as missing all the same."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from data_sources.as_of import BacktestReader
from data_sources.edgar.fetch import fetch_financials
from data_sources.edgar.figures import NO_LABEL
from data_sources.edgar.read import figure_history, latest_figure
from data_sources.formats import Figure
from data_sources.models import FinancialFact

QUARTER = ("2013-07-01", "2013-09-30")
END = date(2013, 9, 30)
AFTER = datetime(2014, 1, 15, tzinfo=UTC)
NEW = ("new", "10-Q", "2026-11-05", "2026-11-05T21:00:00.000Z", "2026-09-30")


@pytest.fixture
def fetch(web, edgar, tickers, submissions, company_facts, joined, session_factory, tmp_path):
    """Store Oracle with one new report, and an old one that the list doesn't have."""

    def go(*figures, listed=(NEW,), **old) -> None:
        for file in tmp_path.rglob("*.json.gz"):
            file.unlink()
        filing = {"number": "old", "filed": "2013-11-08", **old}
        facts = joined(
            company_facts(*figures, **filing),
            company_facts(
                ("Revenues", 9, "2026-07-01", "2026-09-30"), number="new", filed="2026-11-05"
            ),
        )
        web.reply(tickers, submissions("1341439", *listed), facts)
        assert not (summary := fetch_financials(["ORCL"], session_factory, edgar)).failed
        return summary.stored["ORCL"]

    return go


def old_rows(session_factory, figure: Figure) -> list[FinancialFact]:
    with session_factory() as session:
        query = select(FinancialFact).where(FinancialFact.accession_number == "old")
        return list(session.scalars(query.where(FinancialFact.figure == figure)))


def test_a_missing_revenue_is_marked_in_a_report_too_old_for_the_list(
    fetch, session_factory
) -> None:
    fetch(("NetIncomeLoss", 5, *QUARTER), ("StockholdersEquity", 7, None, "2013-09-30"))
    [row] = old_rows(session_factory, Figure.REVENUE)
    assert (row.value, row.period_end, row.missing_reason) == (None, END, NO_LABEL)
    with session_factory() as session:
        reader = BacktestReader(session, AFTER)
        [seen] = figure_history(reader, "ORCL", Figure.REVENUE)
        latest = latest_figure(reader, "ORCL", Figure.REVENUE)
        assert (seen.value, seen.period_end, seen.missing_reason) == (None, END, NO_LABEL)
        assert (latest.missing_reason, latest.report.form) == (NO_LABEL, "10-Q")
        # And not before the report was filed.
        early = BacktestReader(session, datetime(2013, 11, 1, tzinfo=UTC))
        assert figure_history(early, "ORCL", Figure.REVENUE) == []


def test_running_again_adds_nothing(fetch, session_factory) -> None:
    fetch(("NetIncomeLoss", 5, *QUARTER))
    again = fetch(("NetIncomeLoss", 5, *QUARTER))
    assert (again.facts, again.missing) == (0, 0)


def test_a_given_revenue_is_not_marked(fetch, session_factory) -> None:
    fetch(("NetIncomeLoss", 5, *QUARTER), ("Revenues", 50, *QUARTER))
    assert [row.value for row in old_rows(session_factory, Figure.REVENUE)] == [50]


@pytest.mark.parametrize("form", ["10-Q/A", "8-K"])
def test_only_a_full_report_has_missing_figures(fetch, session_factory, form) -> None:
    fetch(("NetIncomeLoss", 5, *QUARTER), form=form)
    assert old_rows(session_factory, Figure.REVENUE) == []


def test_a_report_whose_period_cannot_be_told_is_named(fetch, session_factory) -> None:
    stored = fetch(("NetIncomeLoss", 5, "2011-07-01", "2011-09-30"))
    assert old_rows(session_factory, Figure.REVENUE) == []
    assert "old: the period it is about isn't known, so nothing is marked as missing" in (
        stored.notes
    )


def test_a_report_date_that_no_figure_is_near_is_not_used(fetch, session_factory) -> None:
    """Some companies gave the SEC the filing date instead."""
    listed = ("old", "10-Q", "2013-11-08", "2013-11-08T21:00:00.000Z", "2013-11-08")
    fetch(("NetIncomeLoss", 5, *QUARTER), listed=(NEW, listed))
    [row] = old_rows(session_factory, Figure.REVENUE)
    assert (row.value, row.period_end) == (None, END)
    with session_factory() as session:
        reader = BacktestReader(session, AFTER)
        assert latest_figure(reader, "ORCL", Figure.REVENUE).missing_reason == NO_LABEL
        latest = latest_figure(reader, "ORCL", Figure.NET_INCOME)
        assert [(row.value, row.period_end) for row in latest.rows] == [(5, END)]
        assert latest.report.period_end is None  # not the day of filing


def test_a_date_of_the_list_that_can_be_right_is_not_overruled(fetch, session_factory) -> None:
    """One company attached the figures of the quarter before. They aren't about this report."""
    listed = ("old", "10-Q", "2013-11-08", "2013-11-08T21:00:00.000Z", "2013-10-31")
    stored = fetch(("NetIncomeLoss", 5, *QUARTER), listed=(NEW, listed))
    assert old_rows(session_factory, Figure.REVENUE) == []
    assert any("isn't known" in note for note in stored.notes)


def test_a_report_with_no_figure_that_fathom_reads_is_marked_too(fetch, session_factory) -> None:
    fetch(("Goodwill", 5, None, "2013-09-30"), ("InventoryNet", 5, None, "2013-09-30"))
    [row] = old_rows(session_factory, Figure.REVENUE)
    assert (row.value, row.period_end, row.missing_reason) == (None, END, NO_LABEL)


@pytest.mark.parametrize("extra", [0, 2])
def test_nothing_is_marked_if_the_figures_and_the_other_labels_disagree(
    fetch, session_factory, extra
) -> None:
    """Fathom reads only a figure of the year before, whichever day has more labels."""
    others = ("Goodwill", "InventoryNet", "Assets")
    stored = fetch(
        *[(label, 5, None, "2013-09-30") for label in others],
        *[(label, 5, None, "2012-12-31") for label in ("Goodwill", "StockholdersEquity")],
        *[(label, 5, None, "2012-12-31") for label in ("Land", "Buildings")[:extra]],
    )
    assert old_rows(session_factory, Figure.REVENUE) == []
    assert any("isn't known" in note for note in stored.notes)


def test_the_lists_date_is_used_if_fathom_reads_no_figure_in_the_report(
    fetch, session_factory
) -> None:
    listed = ("old", "10-Q", "2013-11-08", "2013-11-08T21:00:00.000Z", "2013-09-30")
    fetch(("Goodwill", 5, None, "2012-12-31"), listed=(NEW, listed))
    [row] = old_rows(session_factory, Figure.REVENUE)
    assert (row.value, row.period_end) == (None, END)


def test_a_later_event_does_not_push_a_given_figure_out(fetch, session_factory) -> None:
    fetch(
        ("Revenues", 50, *QUARTER),
        ("NetIncomeLoss", 5, *QUARTER),
        ("SubsequentEventAmount", 1, None, "2013-10-20"),
    )
    with session_factory() as session:
        latest = latest_figure(BacktestReader(session, AFTER), "ORCL", Figure.REVENUE)
    assert [(row.value, row.period_end) for row in latest.rows] == [(50, END)]
