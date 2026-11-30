"""PMI backdrop: parsing, merging, index-vs-PMI frame, lead/lag. Run: python -m pytest tests/test_korea_pmi.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import korea_signal_engine as eng  # noqa: E402


def test_bundled_file_parses():
    pmi = eng.parse_pmi_csv((ROOT / "ism_pmi.csv").read_text(encoding="utf-8"))
    assert pmi.index.freqstr.startswith("M") and pmi.index.is_monotonic_increasing
    assert pmi.between(25, 80).all() and len(pmi) > 900


def test_source_format_parses_and_merges():
    src = eng.parse_pmi_csv("Date,PMI,New Orders\n2026-09-01,54.5,55\n2026-10-01,56.0,57\n")
    bundled = eng.parse_pmi_csv("month,pmi\n2026-08,54.6\n2026-10,55.5\n")
    merged = eng.merge_pmi(src, bundled)
    assert list(merged.index.astype(str)) == ["2026-08", "2026-09", "2026-10"]
    assert merged[pd.Period("2026-10", "M")] == 56.0          # the source wins
    assert eng.merge_pmi(None, bundled).equals(bundled)


def test_index_vs_pmi_yearly_change():
    dates = pd.bdate_range("2004-01-01", "2008-12-31")
    daily = pd.DataFrame({"Date": dates, "Close": 100 * 1.10 ** ((dates - dates[0]).days / 365.25)})
    pmi = pd.Series(52.0, index=pd.period_range("2005-01", "2008-10", freq="M"))
    frame = eng.index_vs_pmi(daily, pmi)
    assert frame["Month"].iloc[0] == pd.Period("2005-01", "M")
    assert np.allclose(frame["yoy"], 10.0, atol=0.6)            # a steady +10%/yr riser
    assert frame["pmi"].isna().sum() == 2                        # Nov, Dec 2008 not released yet


def test_lead_lag_finds_who_moves_first():
    months = pd.period_range("2005-01", periods=200, freq="M")
    wave = np.sin(np.arange(206) / 7)
    pmi = pd.Series(50 + 5 * wave[:200], index=months)
    frame = pd.DataFrame({"Month": months, "yoy": 20 * wave[3:203], "pmi": pmi.to_numpy()})   # index = PMI 3 months early
    lag, corr = eng.lead_lag(frame)
    assert lag == 3 and corr > 0.99


def test_lead_lag_needs_history():
    frame = pd.DataFrame({"Month": pd.period_range("2020-01", periods=10, freq="M"),
                          "yoy": np.arange(10.0), "pmi": np.arange(10.0)})
    assert eng.lead_lag(frame) is None


def test_ism_release_titles_parse():
    html = ('<a href="/news-releases/manufacturing-pmi-at-55-5-october-2026-ism-manufacturing-pmi-report-302925617.html">'
            '<a href="/news-releases/manufacturing-pmi-at-48-7-january-2026-ism-report-1.html">'
            '<a href="/news-releases/services-pmi-at-52-0-october-2026-ism-services-pmi-report-1.html">')
    pmi = eng.parse_ism_releases(html)
    assert pmi.to_dict() == {pd.Period("2026-01", "M"): 48.7, pd.Period("2026-10", "M"): 55.5}   # services ignored
    assert eng.parse_ism_releases("<html></html>").empty


def test_fred_and_bundled_cli_parse():
    fred = eng.parse_fred_csv("observation_date,KORLOLITOAASTSAM\n2026-09-01,102.22\n2026-10-01,101.98\n")
    assert fred[pd.Period("2026-10", "M")] == 101.98
    bundled = eng.parse_fred_csv((ROOT / "korea_cli.csv").read_text(encoding="utf-8"))
    assert len(bundled) > 400 and bundled.between(80, 120).all()


def test_swing_risk_counts_wild_days():
    rng = np.random.default_rng(3)
    rets = rng.normal(0.0003, 0.01, 2500)
    rets[1500:1540] = rng.normal(-0.004, 0.04, 40)          # one wild stretch, 4x the usual
    daily = pd.DataFrame({"Date": pd.bdate_range("2010-01-04", periods=2500), "Close": 100 * np.cumprod(1 + rets)})
    risk = eng.swing_risk(daily)
    assert risk["hot_days"] > 0 and 0 <= risk["base_drop"] <= 100
    assert 0.5 < risk["ratio"] < 1.6                         # calm again at the end
    ratio = eng.swing_ratio(daily)
    pd.testing.assert_series_equal(ratio.iloc[:2000], eng.swing_ratio(daily.iloc[:2000]))   # no look-ahead
    assert eng.swing_risk(daily.iloc[:300]) is None


def test_chart_period_cut():
    import korea_market_dashboard as kd
    frame = pd.DataFrame({"Date": pd.bdate_range("2020-01-01", "2026-11-30"), "ratio": 1.0})
    cut = kd.last_months(frame, "Date", 3)
    assert cut["Date"].iloc[0] > pd.Timestamp("2026-08-30") and cut["Date"].iloc[-1] == frame["Date"].iloc[-1]
    assert len(kd.last_months(frame, "Date", None)) == len(frame)
    fig = kd.build_risk_chart(frame, 3)
    assert len(fig.data[0].x) == len(cut)
