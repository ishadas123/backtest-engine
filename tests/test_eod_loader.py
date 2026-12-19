"""End-of-day loader tests. Synthetic files built to the column layouts of the two NSE formats; prices are made up."""
from datetime import date, datetime
from decimal import Decimal

import pytest

from bt.calendar import write_calendar
from bt.contracts import DataTier, Segment, Side
from bt.costs import ZeroCostModel
from bt.eod_loader import EodDataProvider, ProviderError, build_eod_rows, parse_eod_prices
from bt.engine import Engine, EngineConfig
from bt.instruments import InstrumentBuilder, LotRule, LotSizeTable, MasterCatalog, ParseError, parse_bhavcopy
from bt.store import Store
from helpers_engine import Script, at, calendar, order
from test_instruments import OLD_HEAD, UDIFF_HEAD

D1, D2 = date(2026, 9, 1), date(2026, 9, 2)
D = Decimal


def udiff_p(day, rows):
    """rows: (type, sym, expiry, strike, opt, lot, o, h, l, c, settle, oi, volume)"""
    lines = [UDIFF_HEAD]
    for tp, sym, exp, strike, opt, lot, o, h, l, c, st, oi, vol in rows:
        lines.append(f"{day},{day},FO,NSE,{tp},1,,{sym},,{exp},{exp},{strike},{opt},X,{o},{h},{l},{c},{c},{c},0,{st},{oi},0,{vol},0,0,F1,{lot},,,,,")
    return "\n".join(lines) + "\n"


def old_p(day, rows):
    """rows: (type, sym, expiry, strike, opt, o, h, l, c, settle, contracts, oi)"""
    lines = [OLD_HEAD]
    for tp, sym, exp, strike, opt, o, h, l, c, st, con, oi in rows:
        lines.append(f"{tp},{sym},{exp},{strike},{opt},{o},{h},{l},{c},{st},{con},0,{oi},0,{day},")
    return "\n".join(lines).replace(",\n", "\n") + "\n"


CE = ("IDO", "NIFTY", "2026-09-29", "24650.00", "CE", 75, "100.00", "112.50", "95.00", "110.00", "109.50", 5000, 7500)


def master(*, lot=75):
    """Instrument master built from one UDIFF day with a future, a CE and a PE."""
    text = udiff_p("2026-09-01", [
        ("IDF", "NIFTY", "2026-09-29", "", "", lot, "24700.00", "24800.00", "24650.00", "24750.00", "24750.00", 1000, 750),
        ("IDO", "NIFTY", "2026-09-29", "24650.00", "CE", lot, "100.00", "112.50", "95.00", "110.00", "109.50", 5000, 750),
        ("IDO", "NIFTY", "2026-09-29", "24650.00", "PE", lot, "80.00", "85.00", "70.00", "72.00", "72.50", 6000, 750),
    ])
    b = InstrumentBuilder(index_names=["NIFTY"])
    b.add_day(parse_bhavcopy(text, D1))
    return b.result().instruments


# ------------------------------------------------------------------ parsing
def test_udiff_prices_settle_volume_oi_are_read_exactly():
    p = parse_eod_prices(udiff_p("2026-09-01", [CE]), D1)
    assert p.fmt == "UDIFF" and len(p.rows) == 1 and p.no_trade == 0 and not p.rejects
    r = p.rows[0]
    assert (r.open, r.high, r.low, r.close, r.settle) == (D("100.00"), D("112.50"), D("95.00"), D("110.00"), D("109.50"))
    assert (r.volume_raw, r.oi) == (7500, 5000)
    assert r.key == ("NIFTY", "OPT", date(2026, 9, 29), D("24650.00"), "CE")


def test_old_format_prices_and_contracts_are_read():
    p = parse_eod_prices(old_p("2026-09-01", [("OPTIDX", "NIFTY", "29-SEP-2026", "24650.00", "CE", "100.00", "112.50", "95.00", "110.00", "109.50", 100, 5000)]), D1)
    assert p.fmt == "OLD" and len(p.rows) == 1
    r = p.rows[0]
    assert (r.open, r.close, r.settle, r.volume_raw, r.oi) == (D("100.00"), D("110.00"), D("109.50"), 100, 5000)


def test_other_underlyings_and_stock_options_are_ignored_not_stored():
    other = ("IDO", "BANKNIFTY", "2026-09-29", "55000.00", "CE", 30, "1", "2", "1", "2", "2", 1, 30)
    stock = ("STO", "NIFTY", "2026-09-29", "24650.00", "CE", 75, "1", "2", "1", "2", "2", 1, 75)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, other, stock]), D1)
    assert len(p.rows) == 1 and p.other_rows == 2


def test_a_contract_that_did_not_trade_is_counted_and_not_stored():
    dead = ("IDO", "NIFTY", "2026-09-29", "30000.00", "CE", 75, "0", "0", "0", "0", "0.05", 0, 0)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, dead]), D1)
    assert len(p.rows) == 1 and p.no_trade == 1 and not p.rejects


def test_real_file_untraded_contract_with_a_carried_forward_close_is_not_a_price():
    # shaped like a real 27 Nov 2026 row: open, high, low 0.00; close 95.65 carried from the day before; volume 0; settle 17.53
    carried = ("IDO", "NIFTY", "2031-06-24", "16500.00", "PE", 65, "0.00", "0.00", "0.00", "95.65", "17.53", 0, 0)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, carried]), D1)
    assert len(p.rows) == 1 and p.no_trade == 1 and not p.rejects


def test_prices_with_zero_volume_are_rejected_not_hidden():
    odd = ("IDO", "NIFTY", "2026-09-29", "24700.00", "CE", 75, "100.00", "105.00", "95.00", "100.00", "100.00", 10, 0)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, odd]), D1)
    assert len(p.rows) == 1 and p.no_trade == 0 and len(p.rejects) == 1 and "without volume" in p.rejects[0][1]


@pytest.mark.parametrize("o,h,l,c,st,why", [
    ("100", "90", "95", "92", "92", "inconsistent"),        # high below low
    ("100", "105", "95", "110", "110", "inconsistent"),      # close above high
    ("90", "105", "95", "100", "100", "inconsistent"),       # open below low
    ("100", "105", "0", "100", "100", "zero"),               # one price zero, others not
    ("100", "105", "95", "100", "0", "settlement"),          # traded with no settlement price
])
def test_inconsistent_rows_are_rejected_and_listed_not_repaired(o, h, l, c, st, why):
    bad = ("IDO", "NIFTY", "2026-09-29", "24700.00", "CE", 75, o, h, l, c, st, 10, 75)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, bad]), D1)
    assert len(p.rows) == 1 and len(p.rejects) == 1 and why in p.rejects[0][1]
    assert p.rejects[0][0][3] == D("24700.00")


def test_negative_volume_or_open_interest_is_rejected():
    neg_vol = ("IDO", "NIFTY", "2026-09-29", "24700.00", "CE", 75, "100", "105", "95", "100", "100", 10, -75)
    neg_oi = ("IDO", "NIFTY", "2026-09-29", "24750.00", "CE", 75, "100", "105", "95", "100", "100", -10, 75)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, neg_vol, neg_oi]), D1)
    assert len(p.rows) == 1 and len(p.rejects) == 2 and all("negative" in why for _, why in p.rejects)


def test_more_than_two_decimals_is_an_error():
    odd = ("IDO", "NIFTY", "2026-09-29", "24650.00", "CE", 75, "100.001", "112.50", "95.00", "110.00", "109.50", 5000, 75)
    with pytest.raises(ParseError, match="more than 2 decimals"):
        parse_eod_prices(udiff_p("2026-09-01", [odd]), D1)


def test_missing_price_column_wrong_date_and_duplicates_are_errors():
    text = udiff_p("2026-09-01", [CE]).replace("SttlmPric", "SettleX")
    with pytest.raises(ParseError, match="no column"):
        parse_eod_prices(text, D1)
    with pytest.raises(ParseError, match="wrong file"):
        parse_eod_prices(udiff_p("2026-09-01", [CE]), D2)
    with pytest.raises(ParseError, match="twice"):
        parse_eod_prices(udiff_p("2026-09-01", [CE, CE]), D1)


# ------------------------------------------------------------------ building rows
def test_udiff_volume_is_taken_as_units_and_the_multiple_check_counts_the_exceptions():
    ok = ("IDO", "NIFTY", "2026-09-29", "24650.00", "PE", 75, "80", "85", "70", "72", "72.5", 6000, 150)       # 2 lots
    odd = ("IDF", "NIFTY", "2026-09-29", "", "", 75, "24700", "24800", "24650", "24750", "24750", 1000, 100)    # not a multiple of 75
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, ok, odd]), D1)
    b = build_eod_rows(p, master())
    assert b.volume_not_lot_multiple == 1 and b.not_in_master == 0
    vols = sorted(r["volume"] for r in b.rows)
    assert vols == [100, 150, 7500]                                                  # stored as given, in units


def test_old_format_contracts_become_units_using_the_master_lot_size():
    # master lot 75 (from a UDIFF day); the old-format row says 100 contracts -> 7,500 units
    p = parse_eod_prices(old_p("2026-09-01", [("OPTIDX", "NIFTY", "29-SEP-2026", "24650.00", "CE", "100.00", "112.50", "95.00", "110.00", "109.50", 100, 5000)]), D1)
    b = build_eod_rows(p, master())
    (r,) = b.rows
    assert r["volume"] == 7500 and r["oi"] == 5000 and r["origin"] == "OBSERVED"
    assert r["trade_date"] == D1 and r["settle"] == D("109.50")


def test_a_contract_missing_from_the_master_is_counted_and_left_out():
    extra = ("IDO", "NIFTY", "2026-09-29", "24700.00", "CE", 75, "90", "95", "85", "92", "92", 10, 75)
    p = parse_eod_prices(udiff_p("2026-09-01", [CE, extra]), D1)
    b = build_eod_rows(p, master())
    assert len(b.rows) == 1 and b.not_in_master == 1


# ------------------------------------------------------------------ provider and engine
def stored(tmp_path):
    store = Store(tmp_path / "data")
    write_calendar(store, [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in (D1, D2)])
    inst = master()
    store.write_partition("instruments", inst, mode="replace")
    store.write_partition("instrument_seen", [dict(instrument_id=i["instrument_id"], first_seen=D1, last_seen=D2) for i in inst], mode="replace")
    ce_id = next(i["instrument_id"] for i in inst if i["option_type"] == "CE")
    rows = []
    for day, (o, h, l, c) in ((D1, ("100.00", "112.50", "95.00", "110.00")), (D2, ("120.00", "130.00", "118.00", "125.00"))):
        rows.append(dict(instrument_id=ce_id, trade_date=day, open=D(o), high=D(h), low=D(l), close=D(c), settle=D(c), volume=7500, oi=5000, origin="OBSERVED"))
    for year in {2026}:
        store.write_partition("eod_prices", rows, underlying="NIFTY", year=year, mode="create")
    return store, ce_id


def test_provider_serves_one_bar_per_day_stamped_at_the_last_minute_and_labelled_tier_a(tmp_path):
    store, ce = stored(tmp_path)
    prov = EodDataProvider(store, MasterCatalog.from_store(store, calendar(D1, D2))._calendar)
    assert prov.data_tier() is DataTier.A_EOD
    bars = prov.bars(ce, datetime(2026, 9, 1, 9, 15), datetime(2026, 9, 1, 15, 30), 1)
    (b,) = bars
    assert b.ts == datetime(2026, 9, 1, 15, 29) and (b.open, b.high, b.low, b.close) == (D("100.00"), D("112.50"), D("95.00"), D("110.00"))
    assert len(prov.bars(ce, datetime(2026, 9, 1, 9, 15), datetime(2026, 9, 3, 0, 0), 1)) == 2
    assert prov.bars(9999, datetime(2026, 9, 1, 9, 15), datetime(2026, 9, 2, 15, 30), 1) == []
    with pytest.raises(ProviderError):
        prov.bars(ce, datetime(2026, 9, 1, 9, 15), datetime(2026, 9, 1, 15, 30), 5)


def test_a_price_row_on_a_non_trading_day_is_an_error_not_silently_dropped(tmp_path):
    store, ce = stored(tmp_path)
    from bt.calendar import TradingCalendar
    cal = TradingCalendar([dict(trade_date=D1, is_trading_day=True, session_start="09:15", session_end="15:30", note=""),
                           dict(trade_date=D2, is_trading_day=False, session_start=None, session_end=None, note="holiday")])
    prov = EodDataProvider(store, cal)
    with pytest.raises(ProviderError, match="not a trading day"):
        prov.bars(ce, datetime(2026, 9, 2, 9, 15), datetime(2026, 9, 2, 15, 30), 1)


def test_engine_on_daily_bars_decides_after_the_close_and_fills_at_the_next_days_open(tmp_path):
    store, ce = stored(tmp_path)
    cat = MasterCatalog.from_store(store, calendar(D1, D2))
    cal = calendar(D1, D2)
    s = Script({at(D1, 15, 30): [order(1, ce, Side.BUY, 1)], at(D2, 15, 30): [order(2, ce, Side.SELL, 1)]})
    res = Engine(EodDataProvider(store, cal), cat.instruments(), ZeroCostModel(), s, cal,
                 EngineConfig(timeframe_minutes=1)).run(D1, D2, [ce])
    # the strategy first sees day 1's bar at 15:30 on day 1, never earlier
    assert [v.now for v in s.views] == [at(D1, 15, 30), at(D2, 15, 30)]
    assert s.views[0].history[ce][-1].close == D("110.00")
    # buy decided at the day-1 close fills at day 2's OPEN (120.00), not day 1's close (110.00)
    assert [(f.order_id, f.price) for f in res.fills] == [(1, D("120.00"))]
    assert res.orders[1].status == "UNFILLED_AT_END"          # the day-2 sell would fill on day 3: no data, so it stays unfilled
    assert res.final_positions == {ce: 1}
