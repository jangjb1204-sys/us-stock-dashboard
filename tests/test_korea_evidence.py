"""'과거엔 어땠나': states of the daily readings and what followed. Run: python -m pytest tests/test_korea_evidence.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import korea_market_dashboard as kd  # noqa: E402
import korea_signal_engine as eng  # noqa: E402


def series(closes, start="2010-01-04") -> pd.DataFrame:
    return pd.DataFrame({"Date": pd.bdate_range(start, periods=len(closes)), "Close": np.asarray(closes, dtype="float64")})


def noisy(n=2500, seed=1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(0.0003, 0.012, n)
    rets[1500:1530] = rng.normal(-0.01, 0.05, 30)        # one wild stretch
    return series(100 * np.cumprod(1 + rets))


def test_states_use_only_the_past():
    daily = noisy()
    full = eng.reading_states(daily)
    cut = eng.reading_states(daily.iloc[:2000])
    cols = ["trend", "mom", "vol"]
    pd.testing.assert_frame_equal(full[cols].iloc[:2000], cut[cols], check_dtype=False)


def test_forward_window_matches_definition():
    daily = series(np.linspace(100, 200, 400))
    st = eng.reading_states(daily)
    i = 50
    assert np.isclose(st["fwd"].iloc[i], daily["Close"].iloc[i + eng.EVIDENCE_DAYS] / daily["Close"].iloc[i] - 1)
    assert st["worst"].iloc[i] > 0                         # a steady riser never falls further
    assert st["fwd"].iloc[-eng.EVIDENCE_DAYS:].isna().all()  # the last 3 months have no outcome yet


def test_evidence_rows_cover_every_counted_day():
    daily = noisy()
    states = eng.reading_states(daily)
    for kind in ("trend", "mom", "vol"):
        ev = eng.evidence(daily, kind, 0, states)
        assert sum(r["days"] for r in ev["rows"]) == ev["days"]
        assert 0 <= ev["base_drop"] <= 100
    assert eng.evidence(daily, "vol", 2, states)["rows"][2]["days"] > 0   # the wild stretch is counted


def test_evidence_needs_history():
    assert eng.evidence(series(np.linspace(100, 110, 300)), "vol", 0) is None


def test_evidence_html_marks_current_state():
    daily = noisy()
    html = kd.evidence_html(eng.evidence(daily, "trend", 2))
    assert "● 두 선 위" in html and "과거엔 어땠나" in html
    assert kd.evidence_html(None) == ""


def test_verdict_words():
    assert kd.evidence_verdict(45, 20)[0] == "hi"
    assert kd.evidence_verdict(10, 20)[0] == "lo"
    assert kd.evidence_verdict(22, 20)[0] == "eq"
