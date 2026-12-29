"""An answer that was cut off without a word is noticed."""

from datetime import timedelta

import pytest
from finnhub_fake import article, day, noon

from data_sources.finnhub.ranges import SEEN_IN_ONE_ANSWER, Questions

FULL = SEEN_IN_ONE_ANSWER


def fill(finnhub, per_day: dict[int, int]) -> set[int]:
    """`per_day`: how many articles there were so many days ago."""
    finnhub.articles["ORCL"] = [
        article(days_ago * 1000 + n + 1, noon(days_ago) + timedelta(seconds=n))
        for days_ago, count in per_day.items()
        for n in range(count)
    ]
    return {given["id"] for given in finnhub.articles["ORCL"]}


def ask(client, first: int, last: int):
    asked = Questions(client, timedelta(0)).ask("ORCL", day(first), day(last))
    return asked, {row["article_id"] for reading in asked.readings for row in reading.rows}


def test_a_short_answer_costs_one_request(finnhub, news_client) -> None:
    everything = fill(finnhub, {2: FULL - 1})
    asked, found = ask(news_client, 8, 1)
    assert (found, len(finnhub.asked)) == (everything, 1)
    assert (asked.maybe_cut, asked.unanswered) == ([], [])


def test_a_long_answer_that_is_complete_costs_two_more(finnhub, news_client) -> None:
    everything = fill(finnhub, {2: 50, 6: 40})
    asked, found = ask(news_client, 8, 1)
    assert (found, len(finnhub.asked), asked.maybe_cut) == (everything, 3, [])


@pytest.mark.parametrize("keeps_newest", [True, False])
def test_articles_left_out_are_found_by_asking_for_fewer_days(
    finnhub, news_client, keeps_newest
) -> None:
    everything = fill(finnhub, dict.fromkeys(range(1, 31), 20))
    finnhub.limit, finnhub.keeps_newest = 100, keeps_newest
    asked, found = ask(news_client, 30, 1)
    assert found == everything
    assert (asked.maybe_cut, asked.unanswered) == ([], [])


def test_a_day_with_too_many_articles_is_reported(finnhub, news_client) -> None:
    everything = fill(finnhub, {1: 20, 3: 150, 5: 20})
    finnhub.limit = 100
    asked, found = ask(news_client, 8, 1)
    assert found < everything
    assert asked.maybe_cut == [day(3)]


def test_a_day_with_too_many_articles_and_nothing_around_it_is_reported(
    finnhub, news_client
) -> None:
    """The days around it can't give the cut away."""
    fill(finnhub, {3: 150})
    finnhub.limit = 100
    assert ask(news_client, 8, 1)[0].maybe_cut == [day(3)]


def test_one_long_day_asked_for_alone_is_reported(finnhub, news_client) -> None:
    """Nothing to compare it with, so it can't be called complete."""
    fill(finnhub, {3: FULL})
    assert ask(news_client, 3, 3)[0].maybe_cut == [day(3)]


def test_what_a_check_teaches_is_used_for_the_next_stock(finnhub, news_client) -> None:
    fill(finnhub, {2: 50, 6: 40})
    questions = Questions(news_client, timedelta(0))
    questions.ask("ORCL", day(8), day(1))
    finnhub.articles["JPM"] = finnhub.articles["ORCL"][1:]  # 89: less than one known as complete
    questions.ask("JPM", day(8), day(1))
    assert [symbol for symbol, _, _ in finnhub.asked] == ["ORCL"] * 3 + ["JPM"]


def test_the_length_of_an_answer_counts_its_repeated_and_useless_entries(web, news_client) -> None:
    web.reply([None] * FULL)
    assert ask(news_client, 3, 3)[0].maybe_cut == [day(3)]


def test_after_a_question_without_an_answer_nothing_more_is_asked(finnhub, news_client) -> None:
    fill(finnhub, {2: 50, 6: 40})
    finnhub.fails = lambda params: params["to"] != day(1).isoformat()
    asked, found = ask(news_client, 8, 1)
    assert (len(finnhub.asked), len(found)) == (3, 90)
    assert (asked.unanswered, asked.reason) == ([(day(8), day(1))], "HTTP 401")
