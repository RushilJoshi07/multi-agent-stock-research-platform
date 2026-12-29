"""When a filing became public, and the link to it."""

from datetime import UTC, date, datetime

from data_sources.edgar.filings import available_at, index_url, read_filings


def test_a_filing_is_public_when_the_sec_accepted_it(oracle) -> None:
    filing = read_filings(oracle[0])["0001193125-26-497485"]
    assert (filing.form, filing.filed_date) == ("10-Q", date(2026, 12, 15))
    # Not the end of the quarter it describes.
    assert filing.period_end == date(2026, 11, 30)
    assert filing.available_at == datetime(2026, 12, 15, 21, 10, 12, tzinfo=UTC)


def test_a_filing_sent_in_the_evening_is_public_only_the_next_day(oracle) -> None:
    # Oracle's, accepted on 14 September 2020 at 17:34 in New York, with 15 September as its date.
    filing = read_filings(oracle[0])["0001564590-20-043448"]
    assert filing.accepted_at == datetime(2020, 9, 14, 21, 34, 48, tzinfo=UTC)
    assert filing.available_at == datetime(2020, 9, 16, 4, 0, tzinfo=UTC)  # midnight in New York


def test_the_day_is_compared_in_new_york() -> None:
    # Sandisk's 10-K of 2025: 20:31 in New York on 20 August is already 21 August in UTC, but the
    # filing date is still later than the New York day.
    accepted = datetime(2025, 8, 21, 0, 31, 19, tzinfo=UTC)
    assert available_at(accepted, date(2025, 8, 21)) == datetime(2025, 8, 22, 4, 0, tzinfo=UTC)
    assert available_at(accepted, date(2025, 8, 20)) == accepted


def test_without_a_usable_time_it_counts_from_the_end_of_the_filing_date(submissions) -> None:
    answer = submissions(
        "1",
        ("none", "10-Q", "2026-12-15", "", "2026-11-30"),
        ("no-zone", "10-Q", "2026-12-15", "2026-12-15T16:10:12", ""),
    )
    for filing in read_filings(answer).values():
        assert filing.accepted_at is None
        assert filing.available_at == datetime(2026, 12, 16, 5, 0, tzinfo=UTC)
    assert read_filings(answer)["no-zone"].period_end is None


def test_the_link_is_the_index_page() -> None:
    # The SEC's own list of the files in this folder has a page with this name.
    assert index_url("0001341439", "0001193125-26-497485") == (
        "https://www.sec.gov/Archives/edgar/data/1341439/000119312526497485/"
        "0001193125-26-497485-index.html"
    )
