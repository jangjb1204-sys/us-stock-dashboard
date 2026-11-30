"""Market-hours ranking and price refresh keys. Run: python -m pytest tests/test_korea_live.py"""
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import korea_market_dashboard as kd  # noqa: E402
import korea_signal_engine as eng  # noqa: E402


def at(*args):
    return datetime(*args, tzinfo=eng.KST)


def test_krx_open_hours():
    assert eng.krx_open_now(at(2026, 12, 1, 9, 0))
    assert eng.krx_open_now(at(2026, 12, 1, 15, 35))          # closing auction
    assert not eng.krx_open_now(at(2026, 12, 1, 8, 59))
    assert not eng.krx_open_now(at(2026, 12, 1, 15, 40))
    assert not eng.krx_open_now(at(2026, 12, 5, 11, 0))       # Saturday
    assert not eng.krx_open_now(at(2026, 12, 25, 11, 0))      # Christmas


def test_rank_live_drops_funds_and_ranks_by_value():
    items = [
        {"itemCode": "000660", "stockName": "SK하이닉스", "stockEndType": "stock", "closePrice": "1,111,000",
         "fluctuationsRatio": "5.51", "accumulatedTradingValue": "3,266,758", "localTradedAt": "2026-12-01T10:40:00+09:00"},
        {"itemCode": "069500", "stockName": "KODEX 200", "stockEndType": "etf", "closePrice": "81,665",
         "fluctuationsRatio": "1.0", "accumulatedTradingValue": "9,999,999"},
        {"itemCode": "005930", "stockName": "삼성전자", "stockEndType": "stock", "closePrice": "179,500",
         "fluctuationsRatio": "-0.5", "accumulatedTradingValue": "4,000,000"},
    ]
    top = eng.rank_live(pd.DataFrame(eng.parse_naver_stocks(items, "KOSPI")))
    assert list(top["name"]) == ["삼성전자", "SK하이닉스"] and list(top["rank"]) == [1, 2]
    assert top.loc[1, "close"] == 1_111_000 and top.loc[0, "change_pct"] == -0.5


def test_merge_scan_keeps_live_ranks_and_adds_signals():
    live = pd.DataFrame({"rank": [1, 2], "code": ["005930", "999999"], "name": ["삼성전자", "신규"],
                         "change_pct": [1.0, 2.0], "value_mil": [5.0, 4.0], "market": ["KOSPI", "KOSDAQ"]})
    scan = pd.DataFrame({"code": ["005930"], "theme": ["HBM"], "weight": [0.0], "next_weight": [0.5], "status": ["ok"]})
    out = kd.merge_scan(live, scan)
    assert list(out["rank"]) == [1, 2] and out.loc[0, "theme"] == "HBM" and pd.isna(out.loc[1, "status"])
    rows = [kd.flow_row(r) for r in out.itertuples()]
    assert rows[0]["n"] == "50%" and rows[1]["n"] == ""


def test_live_key_is_the_date_outside_market_hours(monkeypatch):
    monkeypatch.setattr(eng, "krx_open_now", lambda now=None: False)
    assert kd.live_key("2026-12-01") == "2026-12-01" and kd.live_label() == ""
    monkeypatch.setattr(eng, "krx_open_now", lambda now=None: True)
    assert kd.live_key("2026-12-01").startswith("2026-12-01T") and "장중" in kd.live_label()
