import io
import zipfile
from datetime import date
from decimal import Decimal

import pytest

from bt.contracts import OptionType, Segment
from bt.instruments import (InstrumentBuilder, InstrumentError, LotRule, LotSizeTable, MasterCatalog, ParseError,
                            canonical_symbol, date_from_filename, parse_bhavcopy, parse_date)
from bt.store import Store
from helpers_engine import calendar

UDIFF_HEAD = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,"
              "OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,"
              "ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4")
OLD_HEAD = "INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP"


def udiff(day, rows):
    """rows: (type, symbol, expiry, strike, opt, lot)"""
    lines = [UDIFF_HEAD]
    for tp, sym, exp, strike, opt, lot in rows:
        lines.append(f"{day},{day},FO,NSE,{tp},1,,{sym},,{exp},{exp},{strike},{opt},X,1,1,1,1,1,1,1,1,0,0,0,0,0,F1,{lot},,,,,")
    return "\n".join(lines) + "\n"


def old(day, rows):
    lines = [OLD_HEAD]
    for tp, sym, exp, strike, opt in rows:
        lines.append(f"{tp},{sym},{exp},{strike},{opt},1,1,1,1,1,1,1,0,0,{day},")
    return "\n".join(lines).replace(",\n", "\n") + "\n"


D1, D2 = date(2026, 9, 1), date(2026, 9, 2)
EXP1, EXP2 = date(2026, 9, 29), date(2026, 10, 27)


def udiff_day(day, iso):
    return parse_bhavcopy(udiff(iso, [
        ("IDF", "NIFTY", "2026-09-29", "", "", 75),
        ("IDO", "NIFTY", "2026-09-29", "24650.00", "CE", 75),
        ("IDO", "NIFTY", "2026-09-29", "24650.00", "PE", 75),
        ("IDO", "NIFTY", "2026-10-27", "24700", "CE", 75),
        ("IDO", "BANKNIFTY", "2026-09-29", "55000.00", "CE", 30),      # other underlying
        ("IDO", "NIFTYNXT50", "2026-09-29", "70000.00", "CE", 25),     # name starts with NIFTY but is not NIFTY
        ("STO", "NIFTY", "2026-09-29", "24650.00", "CE", 75),          # stock option type: ignore
    ]), day)


# ---------------------------------------------------------------- parsing
def test_parse_date_formats_and_refusal():
    assert parse_date("2026-09-29") == parse_date("20260929") == parse_date("29-SEP-2026") == parse_date("29-Sep-2026") == date(2026, 9, 29)
    for bad in ("29/09/2026", "09-29-2026", "", "2026-13-01x"):
        with pytest.raises(ParseError):
            parse_date(bad)


def test_udiff_parse_keeps_only_requested_index_contracts():
    r = udiff_day(D1, "2026-09-01")
    assert r.fmt == "UDIFF" and len(r.rows) == 4 and r.other_rows == 3
    fut = [x for x in r.rows if x.segment is Segment.FUT][0]
    assert fut.strike is None and fut.option_type is None and fut.lot_size == 75 and fut.expiry == EXP1
    ce = [x for x in r.rows if x.option_type is OptionType.CE and x.expiry == EXP1][0]
    assert ce.strike == Decimal("24650.00") and ce.underlying == "NIFTY"
    assert all(x.underlying == "NIFTY" for x in r.rows)           # NIFTYNXT50 must not leak in


def test_old_format_parse_has_no_lot_size():
    text = old("01-JAN-2021", [("FUTIDX", "NIFTY", "28-JAN-2021", "0", "XX"), ("OPTIDX", "NIFTY", "28-JAN-2021", "14000", "PE"),
                               ("OPTSTK", "RELIANCE", "28-JAN-2021", "2000", "CE")])
    r = parse_bhavcopy(text, date(2021, 1, 1))
    assert r.fmt == "OLD" and len(r.rows) == 2 and r.other_rows == 1
    assert all(x.lot_size is None for x in r.rows)
    assert {x.segment for x in r.rows} == {Segment.FUT, Segment.OPT}
    assert [x for x in r.rows if x.segment is Segment.OPT][0].strike == Decimal("14000.00")


def test_file_for_another_day_is_refused():
    with pytest.raises(ParseError, match="wrong file"):
        parse_bhavcopy(udiff("2026-09-02", [("IDF", "NIFTY", "2026-09-29", "", "", 75)]), D1)


def test_option_without_strike_and_future_with_strike_are_refused():
    with pytest.raises(ParseError):
        parse_bhavcopy(udiff("2026-09-01", [("IDO", "NIFTY", "2026-09-29", "", "CE", 75)]), D1)
    with pytest.raises(ParseError):
        parse_bhavcopy(udiff("2026-09-01", [("IDF", "NIFTY", "2026-09-29", "24650", "", 75)]), D1)


def test_unknown_layout_and_bad_values_are_refused():
    with pytest.raises(ParseError, match="layout"):
        parse_bhavcopy("A,B\n1,2\n", D1)
    with pytest.raises(ParseError, match="more than 2 decimals"):
        parse_bhavcopy(udiff("2026-09-01", [("IDO", "NIFTY", "2026-09-29", "24650.555", "CE", 75)]), D1)
    with pytest.raises(ParseError, match="lot"):
        parse_bhavcopy(udiff("2026-09-01", [("IDF", "NIFTY", "2026-09-29", "", "", 0)]), D1)


def test_zip_bytes_are_read():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", udiff("2026-09-01", [("IDF", "NIFTY", "2026-09-29", "", "", 75)]))
    r = parse_bhavcopy(buf.getvalue(), D1)
    assert len(r.rows) == 1


def test_date_from_filename_both_formats():
    assert date_from_filename("BhavCopy_NSE_FO_0_0_0_20260901_F_0000.csv.zip") == date(2026, 9, 1)
    assert date_from_filename("fo04JAN2021bhav.csv.zip") == date(2021, 1, 4)
    with pytest.raises(ParseError):
        date_from_filename("something.zip")


# ---------------------------------------------------------------- lot-size table
def rule(u="NIFTY", a=date(2021, 1, 1), b=date(2024, 6, 30), lot=50, note="NSE circular (test)"):
    return LotRule(u, a, b, lot, note)


def test_lot_table_lookup_and_validation():
    t = LotSizeTable([rule(), rule(a=date(2024, 7, 1), b=None, lot=25)])
    assert t.lookup("NIFTY", date(2021, 1, 28)) == 50
    assert t.lookup("NIFTY", date(2024, 6, 27)) == 50
    assert t.lookup("NIFTY", date(2024, 7, 25)) == 25
    assert t.lookup("NIFTY", date(2020, 12, 31)) is None
    assert t.lookup("BANKNIFTY", date(2021, 1, 28)) is None
    with pytest.raises(InstrumentError, match="source note"):
        LotSizeTable([rule(note=" ")])
    with pytest.raises(InstrumentError, match="overlapping"):
        LotSizeTable([rule(), rule(a=date(2024, 6, 30), b=None)])


def test_lot_table_csv(tmp_path):
    p = tmp_path / "lots.csv"
    p.write_text("underlying,expiry_from,expiry_to,lot_size,source_note\nNIFTY,2021-01-01,2021-12-31,50,circular X\n")
    assert LotSizeTable.from_csv(p).lookup("NIFTY", date(2021, 6, 30)) == 50
    p.write_text("underlying,expiry_from,expiry_to,lot_size,source_note\n")
    assert LotSizeTable.from_csv(p).rules == []


# ---------------------------------------------------------------- builder
def build(days, **kw):
    b = InstrumentBuilder(**kw)
    for d in days:
        b.add_day(d)
    return b.result()


def test_builder_assigns_ids_in_sorted_key_order_and_reads_lot_from_file():
    res = build([udiff_day(D1, "2026-09-01")], index_names=["NIFTY"])
    assert res.problems == [] and res.new_ids == 5          # index + fut + 2 options (sep) + 1 option (oct)
    by_sym = {r["tradingsymbol"]: r for r in res.instruments}
    assert set(by_sym) == {"NIFTY", "NIFTY-29SEP2026-FUT", "NIFTY-29SEP2026-24650-CE", "NIFTY-29SEP2026-24650-PE",
                           "NIFTY-27OCT2026-24700-CE"}
    assert by_sym["NIFTY"]["segment"] == "INDEX" and by_sym["NIFTY"]["lot_size"] == 1 and by_sym["NIFTY"]["expiry"] is None
    assert by_sym["NIFTY-29SEP2026-FUT"]["lot_size"] == 75
    assert sorted(r["instrument_id"] for r in res.instruments) == [1, 2, 3, 4, 5]


def test_builder_is_deterministic_regardless_of_day_order():
    a = build([udiff_day(D1, "2026-09-01"), udiff_day(D2, "2026-09-02")])
    b = build([udiff_day(D2, "2026-09-02"), udiff_day(D1, "2026-09-01")])
    assert a.instruments == b.instruments and a.seen == b.seen


def test_existing_ids_are_kept_and_new_contracts_get_the_next_ids():
    first = build([udiff_day(D1, "2026-09-01")])
    later = parse_bhavcopy(udiff("2026-09-02", [("IDO", "NIFTY", "2026-09-29", "25000", "CE", 75),
                                                ("IDF", "NIFTY", "2026-09-29", "", "", 75)]), D2)
    second = build([later], existing=first.instruments, existing_seen=first.seen)
    ids1 = {r["tradingsymbol"]: r["instrument_id"] for r in first.instruments}
    ids2 = {r["tradingsymbol"]: r["instrument_id"] for r in second.instruments}
    assert all(ids2[s] == i for s, i in ids1.items())                  # nothing renumbered
    assert ids2["NIFTY-29SEP2026-25000-CE"] == max(ids1.values()) + 1
    fut = ids1["NIFTY-29SEP2026-FUT"]
    seen = {r["instrument_id"]: r for r in second.seen}
    assert seen[fut]["first_seen"] == D1 and seen[fut]["last_seen"] == D2


def test_old_format_needs_the_lot_table_and_unknown_contracts_are_left_out():
    day = date(2021, 1, 4)
    parsed = parse_bhavcopy(old("04-JAN-2021", [("FUTIDX", "NIFTY", "28-JAN-2021", "0", "XX"),
                                                ("OPTIDX", "NIFTY", "28-JAN-2021", "14000", "CE"),
                                                ("OPTIDX", "NIFTY", "25-MAR-2021", "14000", "CE")]), day)
    without = build([parsed])
    assert without.instruments == [] and {p.kind for p in without.problems} == {"LOT_UNKNOWN"} and without.skipped_keys == 3
    table = LotSizeTable([rule(a=date(2021, 1, 1), b=date(2021, 2, 28), lot=75)])
    partial = build([parsed], lot_table=table)
    assert sorted(r["tradingsymbol"] for r in partial.instruments) == ["NIFTY-28JAN2021-14000-CE", "NIFTY-28JAN2021-FUT"]
    assert all(r["lot_size"] == 75 for r in partial.instruments)
    assert len(partial.problems) == 1 and partial.problems[0].kind == "LOT_UNKNOWN"      # the March contract


def test_file_and_table_disagreeing_is_a_problem_not_a_guess():
    table = LotSizeTable([rule(a=date(2026, 1, 1), b=None, lot=50)])
    res = build([udiff_day(D1, "2026-09-01")], lot_table=table)
    assert res.instruments == [] and {p.kind for p in res.problems} == {"LOT_CONFLICT"}


def test_lot_size_changing_between_days_or_runs_is_a_problem():
    d1 = parse_bhavcopy(udiff("2026-09-01", [("IDF", "NIFTY", "2026-09-29", "", "", 75)]), D1)
    d2 = parse_bhavcopy(udiff("2026-09-02", [("IDF", "NIFTY", "2026-09-29", "", "", 25)]), D2)
    assert {p.kind for p in build([d1, d2]).problems} == {"LOT_CHANGED"}
    first = build([d1])
    again = build([d2], existing=first.instruments, existing_seen=first.seen)
    assert [p.kind for p in again.problems] == ["LOT_CHANGED"]
    assert again.instruments[0]["lot_size"] == 75                      # the stored value is not overwritten


def test_canonical_symbols():
    assert canonical_symbol("NIFTY", "INDEX", None, None, None) == "NIFTY"
    assert canonical_symbol("NIFTY", "OPT", date(2026, 9, 29), Decimal("24650.00"), "CE") == "NIFTY-29SEP2026-24650-CE"
    assert canonical_symbol("NIFTY", "OPT", date(2026, 9, 29), Decimal("24650.50"), "PE") == "NIFTY-29SEP2026-24650.50-PE"
    assert canonical_symbol("NIFTY", "FUT", date(2026, 1, 6), None, None) == "NIFTY-06JAN2026-FUT"


# ---------------------------------------------------------------- store and catalog
def stored_catalog(tmp_path, cal=None):
    res = build([udiff_day(D1, "2026-09-01"), udiff_day(D2, "2026-09-02")], index_names=["NIFTY"])
    store = Store(tmp_path / "data")
    store.write_partition("instruments", res.instruments, mode="replace")
    store.write_partition("instrument_seen", res.seen, mode="replace")
    return store, MasterCatalog.from_store(store, cal or calendar(D1, D2))


def test_master_round_trips_through_the_store(tmp_path):
    store, cat = stored_catalog(tmp_path)
    ce = cat.resolve("NIFTY", Segment.OPT, EXP1, Decimal("24650"), OptionType.CE)
    assert ce is not None and ce.lot_size == 75 and ce.strike == Decimal("24650.00") and ce.tradingsymbol.endswith("-CE")
    assert cat.resolve("NIFTY", Segment.OPT, EXP1, Decimal("24650"), OptionType.PE).instrument_id != ce.instrument_id
    assert cat.resolve("NIFTY", Segment.OPT, EXP1, Decimal("99999"), OptionType.CE) is None
    assert cat.resolve("nifty", Segment.INDEX).lot_size == 1
    assert cat.resolve("NIFTY", Segment.FUT, EXP1).segment is Segment.FUT


def test_rewriting_the_master_with_the_same_content_is_unchanged(tmp_path):
    res = build([udiff_day(D1, "2026-09-01")])
    store = Store(tmp_path / "data")
    assert store.write_partition("instruments", res.instruments, mode="replace").status == "created"
    assert store.write_partition("instruments", res.instruments, mode="replace").status == "unchanged"


def test_expiries_only_include_contracts_already_seen_and_not_expired(tmp_path):
    later = parse_bhavcopy(udiff("2026-09-02", [("IDF", "NIFTY", "2026-09-29", "", "", 75),
                                                ("IDF", "NIFTY", "2026-12-29", "", "", 75)]), D2)
    res = build([udiff_day(D1, "2026-09-01"), later])
    store = Store(tmp_path / "data")
    store.write_partition("instruments", res.instruments, mode="replace")
    store.write_partition("instrument_seen", res.seen, mode="replace")
    cat = MasterCatalog.from_store(store, calendar(D1, D2))
    assert cat.expiries("NIFTY", D1) == [EXP1, EXP2]                      # Dec contract not listed yet on 1 Sep
    assert cat.expiries("NIFTY", D2) == [EXP1, EXP2, date(2026, 12, 29)]
    assert cat.expiries("NIFTY", date(2026, 9, 30)) == [EXP2, date(2026, 12, 29)]   # Sep expired
    assert cat.expiries("NIFTY", EXP1) == [EXP1, EXP2, date(2026, 12, 29)]   # a contract still exists on its expiry day
    assert cat.expiries("NIFTY", date(2026, 8, 31)) == []                  # before anything was seen
    assert cat.expiries("BANKNIFTY", D2) == []


def test_catalog_trading_days_come_from_the_calendar(tmp_path):
    _, cat = stored_catalog(tmp_path)
    assert cat.trading_days(D1, D2) == [D1, D2]
