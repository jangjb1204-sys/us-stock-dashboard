"""Pictures for the daily helper readings. Run: python -m pytest tests/test_korea_daily_visual.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import korea_market_dashboard as kd  # noqa: E402
import korea_signal_engine as eng  # noqa: E402


def series(closes) -> pd.DataFrame:
    dates = pd.bdate_range("2020-01-02", periods=len(closes))
    return pd.DataFrame({"Date": dates, "Close": closes})


def test_trend_frame_matches_engine_averages():
    daily = series(100 * 1.001 ** np.arange(600))
    frame, view = kd.trend_frame(daily), eng.daily_view(daily)
    assert len(frame) == 252
    assert abs(frame["MA_S"].iloc[-1] - view.ma_short) < 1e-9
    assert abs(frame["MA_L"].iloc[-1] - view.ma_long) < 1e-9


def test_trend_frame_short_history_has_no_long_average():
    frame = kd.trend_frame(series(np.linspace(100, 120, 150)))
    assert len(frame) == 150 and frame["MA_L"].isna().all() and frame["MA_S"].notna().any()


def test_trend_sentence_follows_weight():
    up = eng.daily_view(series(100 * 1.001 ** np.arange(600)))
    down = eng.daily_view(series(100 * 0.999 ** np.arange(600)))
    assert kd.trend_sentence(up) == "지수가 두 평균선 모두 위 → 매일 기준 100%"
    assert kd.trend_sentence(down, "주가") == "주가가 두 평균선 아래 → 매일 기준 0%"
    assert "짧음" in kd.trend_sentence(eng.daily_view(series(np.linspace(100, 120, 80))))


def test_momentum_bars_go_up_and_down():
    html = kd.momentum_html([(21, -4.0), (63, 2.0), (126, None), (252, 10.0)])
    assert html.count("class='bar'") == 3
    assert html.count(kd.UP_BAR) == 2 and html.count(kd.DOWN_BAR) == 1
    assert "-4.0%" in html and "+10.0%" in html and "num na" in html
    assert kd.momentum_html([(21, None)]) == ""


def test_vol_gauge_zone_and_clamp():
    assert [kd.vol_zone(r) for r in (0.8, 1.5, 3.7)] == ["평소", "큼", "매우 큼"]
    html = kd.vol_gauge_html(3.7)
    assert "seg on' style='flex:2.00" in html and "<div class='on' style='flex:2.00 1 0'>매우 큼" in html and "3.7배" in html
    assert "left:100.0%" in kd.vol_gauge_html(6.0)   # pin stops at the end of the gauge
