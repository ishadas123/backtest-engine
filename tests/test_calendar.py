import csv
from datetime import date

import pytest

from bt.calendar import (CalendarError, TradingCalendar, apply_overrides, load_overrides,
                         rows_from_audit_csv, write_calendar)
from bt.store import Store


def audit_csv(path, results):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "url", "http_status", "result", "bytes", "error"])
        for d, r in results:
            w.writerow([d, "u", 200 if r == "FOUND" else 404, r, 0, ""])


# Mon 2026-03-02 .. Fri 2026-03-06; 03-03 missing file (holiday), 03-05 blocked (unknown)
RESULTS = [("2026-03-02", "FOUND"), ("2026-03-03", "NOT_FOUND"), ("2026-03-04", "FOUND"),
           ("2026-03-05", "BLOCKED"), ("2026-03-06", "FOUND")]


def test_audit_rows_and_unknowns(tmp_path):
    p = tmp_path / "a.csv"
    audit_csv(p, RESULTS)
    res = rows_from_audit_csv(p)
    assert [(r["trade_date"], r["is_trading_day"]) for r in res.rows] == \
           [(date(2026, 3, 2), True), (date(2026, 3, 3), False), (date(2026, 3, 4), True), (date(2026, 3, 6), True)]
    assert res.unknown == [(date(2026, 3, 5), "BLOCKED")]
    assert (res.first, res.last) == (date(2026, 3, 2), date(2026, 3, 6))
    holiday = res.rows[1]
    assert "unconfirmed" in holiday["note"] and holiday["session_start"] is None


def test_calendar_lookups_and_refusals(tmp_path):
    p = tmp_path / "a.csv"
    audit_csv(p, [r for r in RESULTS if r[1] != "BLOCKED"])
    cal = TradingCalendar(rows_from_audit_csv(p).rows)
    assert cal.is_trading_day(date(2026, 3, 2)) and not cal.is_trading_day(date(2026, 3, 3))
    assert cal.session(date(2026, 3, 2)) == ("09:15", "15:30") and cal.session(date(2026, 3, 3)) is None
    assert list(cal.trading_days(date(2026, 3, 2), date(2026, 3, 4))) == [date(2026, 3, 2), date(2026, 3, 4)]
    with pytest.raises(CalendarError):
        list(cal.trading_days(date(2026, 3, 2), date(2026, 3, 6)))   # the range crosses the undecided 5 Mar
    with pytest.raises(CalendarError):
        cal.is_trading_day(date(2026, 3, 9))                   # outside the covered range: no guessing
    with pytest.raises(CalendarError):
        cal.is_trading_day(date(2026, 3, 14))                  # a Saturday outside the range is refused too
    with pytest.raises(CalendarError):
        cal.is_trading_day(date(2026, 3, 5))                   # weekday inside the range with no row


def test_weekend_inside_range_is_not_a_trading_day():
    cal = TradingCalendar([dict(trade_date=date(2026, 3, 2), is_trading_day=True, session_start="09:15", session_end="15:30", note=""),
                           dict(trade_date=date(2026, 3, 9), is_trading_day=True, session_start="09:15", session_end="15:30", note="")])
    assert not cal.is_trading_day(date(2026, 3, 7)) and not cal.is_trading_day(date(2026, 3, 8))


def test_overrides_win_and_can_add_a_weekend_session(tmp_path):
    p, o = tmp_path / "a.csv", tmp_path / "o.csv"
    audit_csv(p, [r for r in RESULTS if r[1] != "BLOCKED"])
    o.write_text("date,is_trading_day,session_start,session_end,note\n"
                 "2026-03-07,true,09:15,15:30,Special Saturday session\n"
                 "2026-03-03,false,,,Holi (confirmed)\n", encoding="utf-8")
    rows = apply_overrides(rows_from_audit_csv(p).rows, load_overrides(o))
    cal = TradingCalendar(rows)
    assert cal.is_trading_day(date(2026, 3, 7)) and cal.session(date(2026, 3, 7)) == ("09:15", "15:30")
    assert [r["note"] for r in rows if r["trade_date"] == date(2026, 3, 3)] == ["Holi (confirmed)"]


def test_bad_override_flag_rejected(tmp_path):
    o = tmp_path / "o.csv"
    o.write_text("date,is_trading_day,session_start,session_end,note\n2026-03-07,maybe,,,x\n", encoding="utf-8")
    with pytest.raises(CalendarError):
        load_overrides(o)


def test_write_read_merge_and_conflict(tmp_path):
    p = tmp_path / "a.csv"
    audit_csv(p, [r for r in RESULTS if r[1] != "BLOCKED"])
    rows = rows_from_audit_csv(p).rows
    store = Store(tmp_path / "data")
    assert write_calendar(store, rows) == "created"
    cal = TradingCalendar.from_store(store)
    assert cal.is_trading_day(date(2026, 3, 4)) and not cal.is_trading_day(date(2026, 3, 3))
    assert write_calendar(store, rows) == "unchanged"
    later = [dict(rows[0], trade_date=date(2026, 3, 9))]
    assert write_calendar(store, later) == "merged"
    changed = [dict(rows[0], is_trading_day=False, session_start=None, session_end=None)]
    with pytest.raises(CalendarError):
        write_calendar(store, changed)                         # same date, different value: needs a deliberate correction


def test_rebuild_replaces_a_stored_date_that_an_override_corrects(tmp_path):
    p, o = tmp_path / "a.csv", tmp_path / "o.csv"
    audit_csv(p, [r for r in RESULTS if r[1] != "BLOCKED"])
    audit_rows = rows_from_audit_csv(p).rows
    store = Store(tmp_path / "data")
    write_calendar(store, audit_rows)
    o.write_text("date,is_trading_day,session_start,session_end,note\n"
                 "2026-03-04,false,,,Muhurat evening session only\n", encoding="utf-8")
    fixed = apply_overrides(audit_rows, load_overrides(o))
    with pytest.raises(CalendarError):
        write_calendar(store, fixed)                           # a plain merge refuses to change a stored date
    assert write_calendar(store, fixed, rebuild=True) == "replaced"
    cal = TradingCalendar.from_store(store)
    assert not cal.is_trading_day(date(2026, 3, 4)) and cal.is_trading_day(date(2026, 3, 2))
