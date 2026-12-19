import io
import zipfile
from datetime import date

from bt.eod_audit import classify, inspect_zip, summarise, url_for, weekdays


def test_url_switches_format_on_udiff_date():
    assert "BhavCopy_NSE_FO_0_0_0_20260105_F_0000.csv.zip" in url_for(date(2026, 1, 5))
    assert url_for(date(2024, 7, 5)).endswith("fo05JUL2024bhav.csv.zip")


def test_weekdays_skip_weekends():
    assert [d.day for d in weekdays(date(2026, 11, 26), date(2026, 12, 1))] == [26, 27, 30, 1]


def test_classify():
    assert classify(200, b"PK\x03\x04") == "FOUND"
    assert classify(200, b"<htm") == "BAD_CONTENT"
    assert classify(404, b"") == "NOT_FOUND"
    assert classify(403, b"") == "BLOCKED"
    assert classify(None, b"", "timeout") == "ERROR"


def test_inspect_zip_counts_underlying_rows_by_type():
    csv_text = "TckrSymb,FinInstrmTp,StrkPric\nNIFTY,IDO,25000\nNIFTY,IDO,25050\nNIFTY,IDF,\nBANKNIFTY,IDO,50000\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", csv_text)
    info = inspect_zip(buf.getvalue())
    assert info["rows"] == 4 and info["NIFTY_rows_by_type"] == {"IDO": 2, "IDF": 1}


def test_summarise():
    s = summarise([(date(2026, 11, 26), "FOUND"), (date(2026, 11, 27), "NOT_FOUND")])
    assert s["counts"] == {"FOUND": 1, "NOT_FOUND": 1} and s["first_found"] == date(2026, 11, 26)
