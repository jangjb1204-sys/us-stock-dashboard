"""Next-day execution, decision-day range, daily readings. Run: python tests/test_korea_daily.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import korea_signal_engine as eng  # noqa: E402


def series(values, start="2015-01-02") -> pd.DataFrame:
    dates = pd.bdate_range(start, periods=len(values))
    return pd.DataFrame({"Date": dates, "Close": np.asarray(values, dtype="float64")})


def rising(n=6 * 252, step=1.0008) -> pd.DataFrame:
    return series(100 * step ** np.arange(n))


def wavy(n=8 * 252) -> pd.DataFrame:
    t = np.arange(n)
    return series(100 * np.exp(0.0003 * t + 0.25 * np.sin(t / 90)))


def test_next_day_execution_is_the_default():
    assert eng.EXEC_LAG_DAYS == 1
    daily = wavy()
    default = eng.run_backtest(daily)
    lagged = eng.run_backtest(daily, exec_lag=1)
    same = eng.run_backtest(daily, exec_lag=0)
    assert np.isclose(default["system"]["total"], lagged["system"]["total"])
    assert not np.isclose(lagged["system"]["total"], same["system"]["total"])   # the lag matters
    assert np.isclose(lagged["hold"]["total"], same["hold"]["total"])           # holding does not


def test_lag_shifts_the_weight_by_one_day():
    """Day t's return is earned by the weight decided at close t-2 (lag 1) instead of t-1."""
    daily = wavy()
    same = eng.run_backtest(daily, exec_lag=0, trade_cost=0.0)["curve"]
    lag = eng.run_backtest(daily, exec_lag=1, trade_cost=0.0)["curve"]
    ret = same["Close"].pct_change()
    w = same["Weight"]
    expect_same = (1 + w.shift(1) * ret).iloc[1:].prod()
    expect_lag = (1 + w.shift(2).fillna(0.0) * ret).iloc[1:].prod()
    assert np.isclose(same["System"].iloc[-1], expect_same)
    assert np.isclose(lag["System"].iloc[-1], expect_lag)


def test_decision_day_range():
    luck = eng.decision_day_range(wavy())
    assert luck["runs"] == eng.LUCK_BLOCK_DAYS
    assert luck["cagr_min"] <= luck["cagr_median"] <= luck["cagr_max"]
    assert luck["mdd_worst"] <= luck["mdd_best"] <= 0


def test_daily_view_on_a_riser():
    view = eng.daily_view(rising())
    assert view.trend == "green"
    assert view.mom_up == view.mom_total == 4
    assert view.dist_short > 0 and view.dist_long > view.dist_short


def test_daily_view_on_a_fall():
    up, down = 100 * 1.0008 ** np.arange(600), None
    down = up[-1] * 0.997 ** np.arange(1, 200)
    view = eng.daily_view(series(np.concatenate([up, down])))
    assert view.trend == "red"
    assert view.mom_up < view.mom_total


def test_daily_view_volatility_ratio():
    rng = np.random.default_rng(0)
    calm = rng.normal(0, 0.005, 1000)
    wild = rng.normal(0, 0.03, 20)
    view = eng.daily_view(series(100 * np.cumprod(1 + np.concatenate([calm, wild]))))
    assert view.vol_ratio is not None and view.vol_ratio > 3


def test_daily_view_short_history():
    view = eng.daily_view(rising(n=80))
    assert view.trend is None and view.ma_long is None
    assert view.mom_total == 2            # 1- and 3-month only


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
