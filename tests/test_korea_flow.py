"""Mobile 1-minute flow: themes, rank climbers, weather card, short-range price chart.
Run: python -m pytest tests/test_korea_flow.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import korea_market_dashboard as kd  # noqa: E402
import korea_signal_engine as eng  # noqa: E402


def scan(rows):
    return pd.DataFrame(rows, columns=["rank", "code", "name", "change_pct", "value_mil", "theme"])


TODAY = scan([
    (1, "000660", "SK하이닉스", 5.5, 3_000_000, "HBM"),
    (2, "005930", "삼성전자", 4.8, 2_500_000, "HBM"),
    (3, "277810", "레인보우로보틱스", 13.9, 220_000, "로봇"),
    (4, "445090", "로보티즈", 8.4, 160_000, "로봇"),
    (5, "053300", "라온시큐어", 20.1, 90_000, None),
    (6, "999999", "신규", 1.0, 80_000, ""),
])
PREV = scan([
    (1, "000660", "SK하이닉스", 1.0, 1, "HBM"),
    (2, "005930", "삼성전자", 1.0, 1, "HBM"),
    (21, "277810", "레인보우로보틱스", 1.0, 1, "로봇"),
    (30, "445090", "로보티즈", 1.0, 1, "로봇"),
    (72, "053300", "라온시큐어", 1.0, 1, "딥페이크"),
])


def test_theme_summary_groups_and_falls_back_to_sector():
    out = kd.theme_summary(TODAY, sectors={"053300": "보안", "999999": "소재"})
    assert list(out["theme"][:2]) == ["HBM", "로봇"]
    hbm = out.set_index("theme").loc["HBM"]
    assert hbm["value"] == 5_500_000 and hbm["n"] == 2 and hbm["lead"] == "SK하이닉스"
    assert np.isclose(hbm["chg"], (5.5 + 4.8) / 2)
    assert {"보안", "소재"} <= set(out["theme"])            # missing/blank theme -> KRX sector
    assert kd.theme_summary(pd.DataFrame()).empty


def test_theme_map_html_has_every_tile():
    html = kd.theme_map_html(kd.theme_summary(TODAY))
    assert html.count("<b>") == 2 and "SK하이닉스 외 1" in html and "+5.2%" in html
    assert kd.theme_map_html(pd.DataFrame()) == ""


def test_rank_jumps_orders_by_climb_and_skips_new_names():
    jumps = kd.rank_jumps(TODAY, PREV)
    assert list(jumps["name"]) == ["라온시큐어", "로보티즈", "레인보우로보틱스"]
    assert list(jumps["prev"]) == [72, 30, 21]
    assert "신규" not in set(jumps["name"])
    assert kd.rank_jumps(TODAY, pd.DataFrame()).empty
    assert "72→<b>5위</b>" in kd.jumps_html(jumps)


def series(closes, start="2022-01-03"):
    return pd.DataFrame({"Date": pd.bdate_range(start, periods=len(closes)), "Close": np.asarray(closes, float)})


def test_weather_card_and_next_step():
    rng = np.random.default_rng(5)
    daily = series(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, 900)))
    st_ = eng.current_status("KOSPI", daily, label="코스피")
    html = kd.weather_card(st_, selected=True)
    assert "코스피" in html and "kr-wcard sel" in html and kd.weight_text(st_.final_weight) in html
    text = kd.next_step_text(st_)
    assert "%" in text


def test_price_chart_short_range():
    rng = np.random.default_rng(6)
    daily = series(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, 900)))
    st_ = eng.current_status("KOSPI", daily, label="코스피")
    monthly = eng.monthly_signals(daily).dropna(subset=["Signal"])
    fig = kd.build_price_chart(monthly, daily, st_, months=3)
    close_x = pd.to_datetime(pd.Series(fig.data[0].x))
    assert close_x.min() >= st_.last_date - pd.DateOffset(months=3)
    assert any("100% 선" in (a.text or "") for a in fig.layout.annotations)
    assert len(fig.layout.shapes) >= 3                      # a weight band per month


def test_risk_line_wording():
    hot = {"ratio": 3.7, "hot_drop": 45.0, "base_drop": 20.0}
    calm = {"ratio": 1.0, "hot_drop": 45.0, "base_drop": 20.0}
    assert "45%" in kd.risk_line({"KOSPI": hot, "KOSDAQ": calm}) and "hot" in kd.risk_line({"KOSPI": hot})
    assert "평소 수준" in kd.risk_line({"KOSPI": calm})
    assert kd.risk_line({"KOSPI": None}) == ""


def test_theme_payload_lists_each_themes_names():
    data = TODAY.assign(market="KOSPI", status="ok", weight=0.0, next_weight=0.0)
    payload = kd.theme_payload(data, sectors={"053300": "보안"})
    hbm = payload[0]
    assert hbm["theme"] == "HBM" and [r["name"] for r in hbm["rows"]] == ["SK하이닉스", "삼성전자"]
    assert hbm["rows"][0]["code"] == "000660" and hbm["rows"][0]["market"] == "KOSPI"
    assert hbm["rows"][0]["n"] == "0%" and "거래대금" in hbm["rows"][0]["sub"] and hbm["rows"][0]["theme"] == "HBM"
    assert sum(len(t["rows"]) for t in payload) == sum(t["n"] for t in payload)


def test_stack_chart_shares_one_date_axis():
    rng = np.random.default_rng(8)
    daily = series(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, 900)))
    st_ = eng.current_status("KOSPI", daily, label="코스피")
    monthly = eng.monthly_signals(daily).dropna(subset=["Signal"])
    pmi = pd.Series(52.0, index=pd.period_range("2020-01", periods=60, freq="M"))
    short = kd.build_stack_chart(monthly, daily, st_, months=6, pmi=pmi)
    assert {t.yaxis for t in short.data} == {"y", "y2", "y3"}            # PMI only from 1Y
    year = kd.build_stack_chart(monthly, daily, st_, months=12, pmi=pmi)
    assert {t.yaxis for t in year.data} == {"y", "y2", "y3", "y4"}
    assert {year.layout.xaxis.matches, year.layout.xaxis2.matches, year.layout.xaxis3.matches} == {"x4"}   # one shared date axis
    first = pd.to_datetime(pd.Series(year.data[0].x)).min()
    assert first >= st_.last_date - pd.DateOffset(months=12)


def test_risk_line_shows_last_year_comparison():
    hot = {"ratio": 3.7, "ratio_1y": 1.1, "hot_drop": 45.0, "base_drop": 20.0}
    line = kd.risk_line({"KOSPI": hot})
    assert "최근 1년 대비 1.1배" in line and "갑자기 커진 것은 아님" in line
    sudden = {"ratio": 3.7, "ratio_1y": 2.5, "hot_drop": 45.0, "base_drop": 20.0}
    assert "갑자기" not in kd.risk_line({"KOSPI": sudden})
    assert "최근 1년 대비 1.1배" in kd.stock_risk_line({**hot, "hot_days": 100})


def test_swing_risk_last_year_ratio():
    rng = np.random.default_rng(9)
    rets = np.concatenate([rng.normal(0, 0.01, 2000), rng.normal(0, 0.04, 300)])   # a wild last year
    daily = series(100 * np.cumprod(1 + rets), start="2015-01-05")
    risk = eng.swing_risk(daily)
    assert risk["ratio"] > 2.5 and 0.6 < risk["ratio_1y"] < 1.5


def test_idle_money_goes_to_cd_rate():
    assert kd.idle_text(0.0) == "주식 · 나머지 CD금리"
    assert kd.idle_text(0.5) == "주식 · 50% CD금리"
    assert kd.idle_text(1.0) == "주식"
