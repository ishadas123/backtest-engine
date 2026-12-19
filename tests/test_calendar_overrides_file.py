"""The shipped overrides file must parse and say what the evidence says."""
from datetime import date
from pathlib import Path

from bt.calendar import load_overrides

FILE = Path(__file__).resolve().parents[1] / "calendar_overrides.csv"


def test_shipped_overrides_parse_and_match_the_evidence():
    ov = {o["trade_date"]: o for o in load_overrides(FILE)}
    assert ov[date(2021, 3, 30)]["is_trading_day"] is True and "MISSING" in ov[date(2021, 3, 30)]["note"]
    for d in (date(2021, 11, 4), date(2022, 10, 24), date(2024, 11, 1), date(2025, 10, 21)):
        assert ov[d]["is_trading_day"] is False and "Muhurat" in ov[d]["note"]
    assert len(ov) == 5
