"""Spot table: CSV loader and the extractor for the new NSE file layout. Synthetic files."""
import io
import zipfile
from datetime import date
from decimal import Decimal as D

import pytest

from bt.instruments import ParseError
from bt.spot import SpotError, extract_udiff_spot, load_spot_csv, spot_on
from test_instruments import UDIFF_HEAD


def udiff_u(day, rows):
    """rows: (type, symbol, underlying_price_text). Same column layout as the loader tests; UndrlygPric is the 15th."""
    lines = [UDIFF_HEAD]
    for tp, sym, u in rows:
        lines.append(f"{day},{day},FO,NSE,{tp},1,,{sym},,2026-09-29,2026-09-29,24650.00,CE,X,100,110,95,105,105,100,{u},104,5000,0,7500,0,0,F1,75,,,,,")
    return "\n".join(lines) + "\n"


D1 = date(2026, 9, 1)


def test_single_underlying_value_on_every_option_row_is_taken():
    v, why = extract_udiff_spot(udiff_u("2026-09-01", [("IDO", "NIFTY", "25607.2"), ("IDO", "NIFTY", "25607.20"), ("IDO", "BANKNIFTY", "55000.00")]).encode(), D1)
    assert (v, why) == (D("25607.20"), "")


def test_different_values_or_no_values_leave_the_day_out_with_a_reason():
    v, why = extract_udiff_spot(udiff_u("2026-09-01", [("IDO", "NIFTY", "25607.20"), ("IDO", "NIFTY", "25000.00")]).encode(), D1)
    assert v is None and "2 different" in why
    v, why = extract_udiff_spot(udiff_u("2026-09-01", [("IDO", "NIFTY", "")]).encode(), D1)
    assert v is None and "no option rows" in why
    v, why = extract_udiff_spot(udiff_u("2026-09-01", [("IDF", "NIFTY", "25607.20")]).encode(), D1)      # futures rows are not used
    assert v is None
    v, why = extract_udiff_spot(udiff_u("2026-09-01", [("IDO", "NIFTY", "0")]).encode(), D1)
    assert v is None and "underlying price" in why


def test_zip_wrong_date_and_old_format():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("f.csv", udiff_u("2026-09-01", [("IDO", "NIFTY", "25607.20")]))
    assert extract_udiff_spot(buf.getvalue(), D1)[0] == D("25607.20")
    with pytest.raises(ParseError):
        extract_udiff_spot(udiff_u("2026-09-01", [("IDO", "NIFTY", "1.00")]).encode(), date(2026, 9, 2))
    v, why = extract_udiff_spot(b"INSTRUMENT,SYMBOL,EXPIRY_DT\nOPTIDX,NIFTY,29-SEP-2026\n", D1)
    assert v is None and "not a new-format file" in why


def test_csv_round_trip_and_strict_checks(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("date,close,source\n2026-09-01,25607.20,x\n2026-09-02,25700.00,x\n", encoding="utf-8")
    s = load_spot_csv(p)
    assert s == {date(2026, 9, 1): D("25607.20"), date(2026, 9, 2): D("25700.00")}
    assert spot_on(s, date(2026, 9, 2)) == D("25700.00")
    with pytest.raises(SpotError):
        spot_on(s, date(2026, 9, 3))
    for body, frag in [("date,close\n2026-09-01,1.00\n", "header"),
                       ("date,close,source\n2026-09-01,1.00,x\n2026-09-01,2.00,x\n", "twice"),
                       ("date,close,source\n2026-09-01,0,x\n", "above zero"),
                       ("date,close,source\n2026-09-01,1.234,x\n", "2 decimals"),
                       ("date,close,source\nnot-a-date,1.00,x\n", "bad date"),
                       ("date,close,source\n2026-09-01,1.00\n", "3 columns")]:
        p.write_text(body, encoding="utf-8")
        with pytest.raises(SpotError, match=frag):
            load_spot_csv(p)
