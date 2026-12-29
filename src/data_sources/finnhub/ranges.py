"""Asks for a range of days, and gets the articles that Finnhub left out of a long answer.

Finnhub is said to cut long answers off without a word. Neither that nor the limit is confirmed. So
after a long answer with n articles, the two halves of its days are asked for as well. If the long
answer was complete, the limit is at least n. If it was cut off, the limit is n. Either way a half
with fewer than n is complete. A half with n is split again, down to one day, which is reported
because it can't be split. This works whichever end of an answer is missing. It assumes that the
limit is a fixed number of articles.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from data_sources.client import SourceUnavailable
from data_sources.finnhub.articles import Reading, read_answer
from data_sources.finnhub.client import FinnhubClient

# A real answer (ORCL, 2026-12-29) had 60 articles. So the limit is at least 60, and an answer with
# fewer is complete.
SEEN_IN_ONE_ANSWER = 60

Days = tuple[date, date]


@dataclass
class Asked:
    days: Days
    readings: list[Reading] = field(default_factory=list)  # overlapping, in the order they came
    unanswered: list[Days] = field(default_factory=list)  # no answer, or only a part of it
    reason: str = ""
    # Days with so many articles that some may be missing. One day can't be split further.
    maybe_cut: list[date] = field(default_factory=list)


class Questions:
    """Used for a whole run, because it learns which answers are short enough to be complete."""

    def __init__(self, client: FinnhubClient, cache_for: timedelta) -> None:
        self._client = client
        self._cache_for = cache_for
        self._complete_below = SEEN_IN_ONE_ANSWER

    def ask(self, ticker: str, first: date, last: date) -> Asked:
        """After a question without an answer nothing more is asked about this ticker. Days whose
        answer is then still in doubt are written down as such."""
        asked = Asked((first, last))
        to_check: list[tuple[Days, Reading]] = []
        days = (first, last)
        try:
            to_check.append((days, self._get(ticker, days, asked)))
            while to_check:
                days, whole = to_check.pop()
                if self._is_complete(whole):
                    continue
                if days[0] == days[1]:
                    asked.maybe_cut.append(days[0])
                    continue
                middle = days[0] + (days[1] - days[0]) // 2
                newer_days, older_days = (middle + timedelta(days=1), days[1]), (days[0], middle)
                newer = self._get(ticker, newer_days, asked)
                older = self._get(ticker, older_days, asked)
                self._complete_below = whole.size
                to_check += [(older_days, older), (newer_days, newer)]
        except SourceUnavailable as exc:
            asked.reason = exc.reason
            open_checks = [d for d, reading in to_check if not self._is_complete(reading)]
            asked.unanswered = sorted([days, *open_checks])
            if asked.readings:  # without any, the failed question itself says it all
                for first, last in asked.unanswered:
                    self._client.record_doubt(ticker, first, last, "a long answer not checked")
        return asked

    def _get(self, ticker: str, days: Days, asked: Asked) -> Reading:
        reading = read_answer(
            self._client.company_news(ticker, *days, self._cache_for), first=days[0]
        )
        asked.readings.append(reading)
        return reading

    def _is_complete(self, reading: Reading) -> bool:
        return reading.size < self._complete_below
