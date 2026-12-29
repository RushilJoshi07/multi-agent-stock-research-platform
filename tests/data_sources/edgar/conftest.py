"""The files in fixtures/ are real SEC answers of 2026-12-29, cut down to a few filings and labels.
Everything built with `submissions` and `company_facts` below is made up."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from data_sources.edgar.client import EdgarClient

FIXTURES = Path(__file__).parent / "fixtures"


def real(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture
def tickers() -> dict[str, Any]:
    return real("company_tickers")


@pytest.fixture
def oracle() -> tuple[dict[str, Any], dict[str, Any]]:
    """The filings and the figures."""
    return real("submissions_oracle"), real("companyfacts_oracle")


@pytest.fixture
def skydance() -> dict[str, Any]:
    return real("submissions_skydance")


@pytest.fixture
def skydance_facts() -> dict[str, Any]:
    return real("companyfacts_skydance")


@pytest.fixture
def edgar(
    make_client: Callable, session_factory: sessionmaker[Session], tmp_path: Path
) -> EdgarClient:
    make_client()  # sets a pace that doesn't slow the tests
    return EdgarClient(SecretStr("Tests tests@fathom.invalid"), session_factory, tmp_path)


@pytest.fixture
def database_url(session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> None:
    """The commands use the test database."""
    url = session_factory.kw["bind"].url
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))


@pytest.fixture
def submissions() -> Callable:
    """Made up. Each filing: (number, form, filing date, acceptance time, report date)."""

    def build(cik: str, *filings: tuple[str, str, str, str, str]) -> dict[str, Any]:
        names = ("accessionNumber", "form", "filingDate", "acceptanceDateTime", "reportDate")
        columns = zip(*filings, strict=True) if filings else [[] for _ in names]
        recent = {name: list(column) for name, column in zip(names, columns, strict=True)}
        return {"cik": cik, "name": "Made Up Inc", "filings": {"recent": recent, "files": []}}

    return build


@pytest.fixture
def company_facts() -> Callable:
    """Made up. Each figure: (label, value, start or None, end), all from one filing."""

    def build(
        *figures: tuple[str, float, str | None, str],
        cik: int = 1341439,
        number: str = "made-up-1",
        form: str = "10-Q",
        filed: str = "2026-12-15",
        units: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        labels: dict[str, Any] = {}
        for label, value, start, end in figures:
            unit = "USD/shares" if label.startswith("EarningsPerShare") else "USD"
            unit = (units or {}).get(label, unit)
            row = {"accn": number, "form": form, "filed": filed, "end": end, "val": value}
            if start:
                row["start"] = start
            labels.setdefault(label, {"units": {}})["units"].setdefault(unit, []).append(row)
        return {"cik": cik, "entityName": "Made Up Inc", "facts": {"us-gaap": labels}}

    return build


@pytest.fixture
def joined() -> Callable:
    """Several made-up filings in one answer."""

    def build(*answers: dict[str, Any]) -> dict[str, Any]:
        labels: dict[str, Any] = {}
        for answer in answers:
            for label, content in answer["facts"]["us-gaap"].items():
                units = labels.setdefault(label, {"units": {}})["units"]
                for unit, rows in content["units"].items():
                    units.setdefault(unit, []).extend(rows)
        return {**answers[0], "facts": {"us-gaap": labels}}

    return build
