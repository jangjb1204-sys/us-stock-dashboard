"""Korea Market Signals — KOSPI / KOSDAQ stock-vs-cash allocation.

Opened from main.py with ?dashboard=korea. The rule and all numbers live in
korea_signal_engine.py; this file only fetches (cached) and draws.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from html import escape
from io import StringIO
import os
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import streamlit.components.v1 as components
from plotly.subplots import make_subplots

import korea_signal_engine as engine
import ui_theme as ui

CACHE_TTL_SECONDS = 60 * 60 * 3
STOCK_COST = 0.003   # stocks pay the sell tax on top of commission; ETFs and indexes use engine.TRADE_COST
LISTING_PATH = Path(__file__).resolve().parent / "korea_stock_list.csv"
ETF_LIST_PATH = Path(__file__).resolve().parent / "korea_etf_list.csv"

# Allocation levels as greys (Tesla-style monochrome): brighter = more stock.
SIGNAL_COLOR = {"green": ui.LEVEL_FULL, "yellow": ui.LEVEL_HALF, "red": ui.LEVEL_NONE}
# Validated pair on the chart surface (dataviz validator): blue + neutral grey
# stay apart in normal and color-blind vision; the old blue/violet pair did not.
# Same muted blue / amber as the US chart's MA20 / MA60, so the 10-month line
# no longer looks like the grey month-end threshold lines.
CLOSE_COLOR, MA5_COLOR, MA10_COLOR = ui.TEXT, "#4C8DF0", "#BA852B"
# Month-end threshold lines: solid, told apart by color (validated with the
# two averages; the averages are dotted, which is the secondary cue).
LINE_FULL, LINE_NONE = "#46A36A", "#B862B0"
RANGE_YEARS = {"1Y": 1, "2Y": 2, "5Y": 5, "10Y": 10}
PLOT_CONFIG = {"displayModeBar": False, "responsive": True, "scrollZoom": False, "doubleClick": False}

# Page-only pieces; everything else comes from ui_theme.BASE_CSS.
PAGE_CSS = ui.html(f"""
<style>
.kr-panels {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); column-gap:44px; row-gap:22px; margin:0 0 .4rem; }}
.kr-panels.single {{ grid-template-columns:minmax(0,1fr); max-width:560px; }}
.kr-panel {{ padding-top:22px; border-top:1px solid {ui.LINE}; min-width:0; }}
.kr-panel .top {{ display:flex; justify-content:space-between; gap:12px; color:{ui.MUTED}; font-size:12px; font-weight:560; text-transform:uppercase; letter-spacing:.04em; }}
.kr-panel .weight {{ margin-top:.55rem; font-variant-numeric:tabular-nums; font-size:48px; font-weight:650; letter-spacing:-0.026em; line-height:1; color:{ui.TEXT}; }}
.kr-panel .weight small {{ margin-left:10px; font-size:.95rem; font-weight:500; letter-spacing:0; color:rgba(255,255,255,.56); }}
.kr-panel {{ transition: border-color .15s ease; }}
.kr-panel:not(.sel) .weight, .kr-panel:not(.sel) .meta {{ opacity:.45; }}
.kr-panel.sel {{ border-top-color:rgba(242,245,248,.85); }}
div[data-testid="stColumn"]:has([class*="st-key-kr_card_"]) {{ position:relative; }}
div[data-testid="stColumn"]:has([class*="st-key-kr_card_"]):hover .kr-panel:not(.sel) .weight,
div[data-testid="stColumn"]:has([class*="st-key-kr_card_"]):hover .kr-panel:not(.sel) .meta {{ opacity:.75; }}
[class*="st-key-kr_card_"] {{ position:absolute!important; inset:0; width:100%!important; height:100%!important; z-index:3; margin:0!important; }}
[class*="st-key-kr_card_"] button {{ width:100%!important; height:100%!important; opacity:0; cursor:pointer; }}
.kr-panel .meta {{ margin-top:.8rem; color:rgba(255,255,255,.5); font-size:.84rem; }}
.kr-panel .meta b {{ color:{ui.TEXT}; font-weight:600; }}
.kr-level {{ display:inline-flex; align-items:center; gap:7px; font-variant-numeric:tabular-nums; }}
.kr-level i {{ width:8px; height:8px; border-radius:2px; display:inline-block; }}
.kr-sentence {{ margin:1.3rem 0 1.6rem; color:rgba(255,255,255,.72); font-size:.92rem; line-height:1.65; }}
.kr-sentence b {{ color:{ui.TEXT}; }}
.kr-rule {{ color:rgba(255,255,255,.72); font-size:.88rem; line-height:1.7; }}
.kr-rule b {{ color:{ui.TEXT}; }}
.kr-zone {{ margin:1.8rem 0 1.9rem; }}
.kr-zone-head {{ display:flex; justify-content:space-between; gap:12px; flex-wrap:wrap; color:{ui.MUTED}; font-size:12px; font-weight:560; letter-spacing:.03em; margin-bottom:.7rem; }}
.kr-zone-head b {{ color:{ui.TEXT}; font-size:.95rem; font-variant-numeric:tabular-nums; }}
.kr-bar {{ position:relative; display:grid; grid-template-columns:1fr 2fr 1fr; gap:3px; height:30px; }}
.kr-bar .seg {{ display:flex; align-items:center; justify-content:center; border-radius:6px; font-size:.78rem; font-weight:600;
    color:rgba(255,255,255,.40); background:rgba(255,255,255,.045); font-variant-numeric:tabular-nums; }}
.kr-bar .seg.on {{ background:rgba(255,255,255,.16); color:{ui.TEXT}; }}
.kr-marker {{ position:absolute; top:-6px; bottom:-6px; width:3px; margin-left:-1.5px; border-radius:2px; background:{ui.TEXT}; box-shadow:0 0 0 2px {ui.BG}; }}
.kr-ticks {{ position:relative; height:1.4rem; margin-top:.35rem; font-variant-numeric:tabular-nums; font-size:.8rem; color:rgba(255,255,255,.62); }}
.kr-ticks span {{ position:absolute; transform:translateX(-50%); white-space:nowrap; }}
.kr-zone-foot {{ margin-top:.35rem; color:rgba(255,255,255,.5); font-size:.8rem; }}
.kr-bt {{ margin:-0.9rem 0 1.9rem; color:rgba(255,255,255,.46); font-size:.8rem; font-variant-numeric:tabular-nums; }}
.kr-bt b {{ color:{ui.TEXT}; font-weight:600; }}
.kr-bt .sep {{ margin:0 8px; color:rgba(255,255,255,.22); }}
.st-key-kr_range div[role="radiogroup"] {{ margin-left:auto; }}
.st-key-kr_range label[data-testid="stRadioOption"] {{ min-height:30px!important; height:30px!important; padding:0 10px!important; }}
.kr-section {{ margin:2.6rem 0 .6rem; color:{ui.TEXT}; font-size:1.05rem; font-weight:650; }}
.kr-zone-foot b {{ color:{ui.TEXT}; font-weight:600; }}
.kr-bt .luck {{ display:block; margin-top:.25rem; }}
.kr-daily {{ margin:0 0 1.9rem; }}
.kr-daily.top {{ margin:0; }}
.kr-dsec {{ padding:.95rem 0 0; border-top:1px solid {ui.LINE}; }}
.kr-dsec + .kr-dsec {{ margin-top:1.2rem; }}
.kr-dsec .lab {{ color:{ui.MUTED}; font-size:12px; font-weight:560; letter-spacing:.03em; }}
.kr-dsec .say {{ margin:.3rem 0 .75rem; color:{ui.TEXT}; font-size:.98rem; font-weight:620; line-height:1.4; }}
.kr-dsec .help {{ margin:.25rem 0 0; color:rgba(255,255,255,.5); font-size:.8rem; line-height:1.5; }}
.kr-dsec .say small {{ color:rgba(255,255,255,.56); font-size:.82rem; font-weight:500; }}
.kr-daily .foot {{ margin-top:.5rem; color:rgba(255,255,255,.56); font-size:.8rem; font-variant-numeric:tabular-nums; line-height:1.5; }}
.kr-key {{ display:flex; flex-wrap:wrap; gap:4px 14px; color:rgba(255,255,255,.62); font-size:.78rem; }}
.kr-key i {{ display:inline-block; width:14px; height:2px; border-radius:1px; margin-right:5px; vertical-align:middle; }}
.kr-mom-plot .half {{ display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); }}
.kr-mom-plot .half > div {{ display:flex; flex-direction:column; align-items:center; }}
.kr-mom-plot .up > div {{ justify-content:flex-end; }}
.kr-mom-plot .dn > div {{ justify-content:flex-start; }}
.kr-mom-plot .bar {{ width:42%; max-width:46px; min-height:2px; }}
.kr-mom-plot .up .bar {{ border-radius:4px 4px 0 0; }}
.kr-mom-plot .dn .bar {{ border-radius:0 0 4px 4px; }}
.kr-mom-plot .num {{ height:20px; line-height:20px; font-size:.82rem; font-weight:620; color:{ui.TEXT}; font-variant-numeric:tabular-nums; white-space:nowrap; }}
.kr-mom-plot .num.na {{ color:rgba(255,255,255,.36); font-weight:500; }}
.kr-mom-plot .zero {{ height:1px; background:rgba(255,255,255,.34); }}
.kr-mom-x {{ display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); margin-top:.35rem; text-align:center; color:rgba(255,255,255,.62); font-size:.8rem; }}
.kr-gauge {{ position:relative; margin-top:1.9rem; }}
.kr-gauge .segs {{ display:flex; gap:3px; height:18px; }}
.kr-gauge .seg {{ border-radius:5px; background:rgba(255,255,255,.07); }}
.kr-gauge .seg.on {{ background:rgba(255,255,255,.24); }}
.kr-gauge .pin {{ position:absolute; top:-6px; height:30px; width:3px; margin-left:-1.5px; border-radius:2px; background:{ui.TEXT}; box-shadow:0 0 0 2px {ui.BG}; }}
.kr-gauge .zones {{ display:flex; gap:3px; margin-top:.45rem; font-size:.78rem; color:rgba(255,255,255,.44); text-align:center; white-space:nowrap; }}
.kr-gauge .zones .on {{ color:{ui.TEXT}; font-weight:620; }}
.kr-gauge .tag {{ position:absolute; top:-1.75rem; transform:translateX(-50%); padding:1px 7px; border-radius:5px; background:{ui.TEXT}; color:{ui.BG};
    font-size:.76rem; font-weight:700; font-variant-numeric:tabular-nums; white-space:nowrap; }}
.kr-gauge .ticks {{ position:relative; height:1.2rem; margin-top:.15rem; font-size:.74rem; color:rgba(255,255,255,.5); font-variant-numeric:tabular-nums; }}
.kr-gauge .ticks span {{ position:absolute; transform:translateX(-50%); white-space:nowrap; }}
.kr-gauge .ticks span:first-child {{ transform:none; }}
.kr-gauge .ticks span:last-child {{ transform:translateX(-100%); }}
.kr-ev {{ margin-top:1rem; padding:.75rem .8rem .65rem; border-radius:8px; background:rgba(255,255,255,.035); }}
.kr-ev .h {{ color:rgba(255,255,255,.5); font-size:.74rem; font-weight:600; letter-spacing:.02em; }}
.kr-ev .t {{ margin-top:.3rem; font-size:.84rem; color:rgba(255,255,255,.72); line-height:1.5; }}
.kr-ev .t b {{ color:{ui.TEXT}; }}
.kr-ev .verdict {{ display:inline-block; margin-left:4px; padding:0 6px; border-radius:4px; font-size:.74rem; font-weight:640; white-space:nowrap; }}
.kr-ev .verdict.hi {{ background:rgba(224,101,106,.22); color:#F4A9AC; }}
.kr-ev .verdict.lo {{ background:rgba(76,141,240,.2); color:#A6C6F8; }}
.kr-ev .verdict.eq {{ background:rgba(255,255,255,.08); color:rgba(255,255,255,.72); }}
.kr-ev .row {{ display:grid; grid-template-columns:6.6rem minmax(0,1fr) 2.7rem; align-items:center; gap:8px; margin-top:.42rem; font-size:.78rem; color:rgba(255,255,255,.58); }}
.kr-ev .row.now {{ color:{ui.TEXT}; font-weight:640; }}
.kr-ev .row .lb {{ white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.kr-ev .row.now .lb {{ color:#E0A43A; }}
.kr-ev .track {{ position:relative; height:10px; border-radius:3px; background:rgba(255,255,255,.06); }}
.kr-ev .fill {{ position:absolute; left:0; top:0; bottom:0; border-radius:3px; background:rgba(255,255,255,.26); }}
.kr-ev .row.now .fill {{ background:#E0A43A; }}
.kr-ev .base {{ position:absolute; top:-4px; bottom:-4px; width:2px; margin-left:-1px; background:rgba(255,255,255,.6); }}
.kr-ev .pct {{ text-align:right; font-variant-numeric:tabular-nums; }}
.kr-ev .cap {{ margin-top:.55rem; font-size:.72rem; color:rgba(255,255,255,.42); line-height:1.45; }}
@media (max-width:640px) {{ .kr-panels {{ grid-template-columns:1fr; }} .kr-panel .weight {{ font-size:40px; }} }}
</style>
""")

# ── Data (cached) ──────────────────────────────────────────────────────────────
# day_key (the KST date) is part of every cache key so each new day refetches.
@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS)
def load_history(symbol: str, start_year: int, day_key: str) -> tuple[pd.DataFrame, dict]:
    return engine.fetch_history(symbol, start_year)


def load_daily(key: str, day_key: str) -> pd.DataFrame:
    cfg = engine.INDEXES[key]
    return load_history(cfg["symbol"], cfg["start_year"], day_key)[0]


@st.cache_data(show_spinner=False, ttl=60 * 60 * 24)
def load_listing(day_key: str) -> tuple[pd.DataFrame, bool]:
    """Every KOSPI/KOSDAQ company (KRX KIND) and every Korean ETF (Naver), as
    (listing, both_live). Each half falls back to the copy shipped in the repo
    when its source can't be reached."""
    live = True
    try:
        companies = engine.fetch_krx_listing()
    except Exception:
        companies, live = engine.load_listing_csv(LISTING_PATH), False
    try:
        etfs = engine.fetch_etf_listing()
    except Exception:
        etfs, live = engine.load_listing_csv(ETF_LIST_PATH), False
    return pd.concat([companies, etfs], ignore_index=True).drop_duplicates("code"), live


@st.cache_data(show_spinner=False, ttl=60 * 60 * 24)
def load_etf_search(query_key: str, query: str, day_key: str) -> pd.DataFrame:
    """Korean ETFs matching the query on Yahoo's symbol search (empty on failure)."""
    try:
        return engine.search_yahoo_etfs(query)
    except Exception:
        return pd.DataFrame(columns=engine.LISTING_COLUMNS)


@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS)
def load_stock(code: str, market: str, day_key: str) -> dict | None:
    """First Yahoo symbol for this KRX code that has data, or None."""
    for symbol in engine.yahoo_candidates(code, market or None):
        try:
            daily, meta = load_history(symbol, engine.STOCK_START_YEAR, day_key)
        except engine.SymbolNotFound:
            continue
        if not daily.empty:
            return {"symbol": symbol, "daily": daily,
                    "yahoo_name": meta.get("shortName") or meta.get("longName") or code}
    return None


@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS)
def load_backtests(symbol: str, start_year: int, day_key: str, gate_key: str | None = None, cost: float = engine.TRADE_COST) -> dict:
    daily = load_history(symbol, start_year, day_key)[0]
    gate = engine.index_gate_series(load_daily(gate_key, day_key)) if gate_key else None
    luck = None
    if gate is None and symbol in {cfg["symbol"] for cfg in engine.INDEXES.values()}:
        try:   # how much the result depends on the decision day (indexes only)
            luck = engine.decision_day_range(daily, engine.DEV_THRESHOLD, trade_cost=cost)
        except Exception:
            luck = None
    return {
        "overlay": engine.run_backtest(daily, engine.DEV_THRESHOLD, trade_cost=cost, market_gate=gate),
        "filtered": bool(gate_key),
        "luck": luck,
    }


kr_list_component = components.declare_component(
    "kr_list", path=str(Path(__file__).resolve().parent / "kr_list_component"))
SCAN_BASE = os.environ.get("KR_SCAN_BASE") or "https://raw.githubusercontent.com/jangjb1204-sys/us-stock-dashboard/kr-scans/"
SCAN_FILES = {"stock": "kr_top100_latest.csv", "etf": "kr_etf30_latest.csv"}
ETF_KIND_LABEL = {"index": "지수형", "leverage": "레버리지", "inverse": "인버스", "own": "섹터·해외"}


@st.cache_data(show_spinner=False, ttl=60 * 30)
def load_top100(kind: str = "stock") -> pd.DataFrame:
    """Today's top stocks (100) or ETFs (30) by trading value with the rule
    applied, written by the weekday GitHub Actions scan (scripts/kr_top100_scan.py)."""
    try:
        resp = requests.get(SCAN_BASE + SCAN_FILES[kind], headers={"User-Agent": "30s-tech-j-streamlit"}, timeout=12)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        return pd.read_csv(StringIO(resp.text), dtype={"code": str})
    except Exception:
        return pd.DataFrame()


# ── Formatting helpers ─────────────────────────────────────────────────────────
def fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    return f"{value:,.{digits}f}"


def fmt_pct(value: float | None, digits: int = 1, sign: bool = True) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    return f"{value:+.{digits}f}%" if sign else f"{value:.{digits}f}%"


def price_digits(key: str) -> int:
    """Index levels keep two decimals; stock prices are whole won."""
    return 2 if key in engine.INDEXES else 0


def weight_text(weight: float) -> str:
    return f"{int(round(weight * 100))}%"


def level_name(signal: str) -> str:
    """A signal is named by what it means: the stock weight."""
    return f"주식 {weight_text(engine.SIGNAL_WEIGHT[signal])}"


def signal_chip(signal: str, prefix: str = "") -> str:
    return (f"<span class='kr-level'><i style='background:{SIGNAL_COLOR[signal]}'></i>"
            f"{escape(prefix)}{weight_text(engine.SIGNAL_WEIGHT[signal])}</span>")


def month_label(period: pd.Period) -> str:
    return f"{period.month}월"


def closed_weekdays_text(last_date, today: date) -> str:
    """Weekdays between the last close and today with no data — market
    holidays (e.g. Chuseok) — as '9/24~9/25 휴장', or ''."""
    last = pd.Timestamp(last_date).date()
    gap, cur = [], last + timedelta(days=1)
    while cur < today:
        if cur.weekday() < 5:
            gap.append(cur)
        cur += timedelta(days=1)
    if not gap:
        return ""
    span = f"{gap[0].month}/{gap[0].day}" + (f"~{gap[-1].month}/{gap[-1].day}" if len(gap) > 1 else "")
    return f"{span} 휴장"


def _style(fig: go.Figure, height: int) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 10, "r": 10, "t": 36, "b": 24},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "right", "x": 1, "font": {"size": 11}},
        hovermode="x unified",
        dragmode=False,
        **ui.PLOT_LAYOUT,
    )
    fig.update_xaxes(fixedrange=True, tickfont={"color": "rgba(245,245,247,0.54)", "size": 10}, **ui.X_GRID)
    fig.update_yaxes(fixedrange=True, tickfont={"color": "rgba(245,245,247,0.46)", "size": 10}, **ui.Y_GRID)
    return fig


def signal_runs(data: pd.DataFrame) -> list[dict]:
    """Consecutive months with the same signal, merged: {sig, start, end, months}."""
    runs: list[dict] = []
    for month, sig in zip(data["Month"], data["Signal"]):
        start = month.to_timestamp(how="start")
        end = month.to_timestamp(how="end").normalize() + pd.Timedelta(days=1)
        if runs and runs[-1]["sig"] == sig:
            runs[-1]["end"], runs[-1]["months"] = end, runs[-1]["months"] + 1
        else:
            runs.append({"sig": sig, "start": start, "end": end, "months": 1})
    return runs


def panel_label(fig: go.Figure, row: int, text: str, middle: bool = False) -> None:
    axis = "" if row == 1 else str(row)
    fig.add_annotation(xref=f"x{axis} domain", yref=f"y{axis} domain", x=0.005, y=0.5 if middle else 0.97,
                       xanchor="left", yanchor="middle" if middle else "top", showarrow=False, text=text,
                       font={"color": "rgba(245,245,247,0.78)", "size": 11}, bgcolor="rgba(5,7,13,0.72)", borderpad=2)


def build_combined_chart(monthly: pd.DataFrame, daily: pd.DataFrame, status: engine.IndexStatus,
                         years: int = 2, digits: int = 2) -> go.Figure:
    """One chart, three panels on a shared date axis, read top to bottom:
    month-end close with its 5/10-month averages and this month's two
    threshold lines; the 60-day disparity with overheated days as dots; and
    each month's stock weight as a ribbon."""
    yfmt = f"%{{y:,.{digits}f}}"
    cutoff = status.confirmed_month - 12 * years
    data = monthly[monthly["Month"] >= cutoff].copy()
    x = data["Month"].dt.to_timestamp(how="end").dt.normalize()
    month_start = status.last_date.to_period("M").to_timestamp(how="start")
    month_end = (status.last_date + pd.offsets.MonthEnd(0)).normalize()
    last_confirmed_x = x.iloc[-1]
    seg_end = month_end + pd.Timedelta(days=25)  # a little room so this month's lines read as lines
    sig_text = data["Signal"].map(lambda sgn: f"다음 달 {level_name(sgn)}")
    disp = engine.add_disparity(daily)
    disp = disp[disp["Date"] >= x.iloc[0] - pd.Timedelta(days=31)]
    hot = disp[disp["Disparity"] >= engine.DEV_THRESHOLD]

    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.64, 0.28, 0.08], vertical_spacing=0.035)
    line = lambda color, dash="solid", width=2: {"color": color, "width": width, "dash": dash, "shape": "linear"}

    # 1) month-end close (solid) and the two averages (dotted)
    fig.add_trace(go.Scatter(x=x, y=data["Close"], name="월말 종가", mode="lines", line=line(CLOSE_COLOR, width=2.2),
                             customdata=sig_text,
                             hovertemplate="월말 종가 " + yfmt + "<br>%{customdata}<extra></extra>"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=data["MA5"], name="5개월선", mode="lines", line=line(MA5_COLOR, "dot", 1.8),
                             hovertemplate="5개월선 " + yfmt + "<extra></extra>"), row=1, col=1)
    fig.add_trace(go.Scatter(x=x, y=data["MA10"], name="10개월선", mode="lines", line=line(MA10_COLOR, "dot", 1.8),
                             hovertemplate="10개월선 " + yfmt + "<extra></extra>"), row=1, col=1)
    # this month so far: a faint link from last month-end, one dot for the latest close
    fig.add_trace(go.Scatter(x=[last_confirmed_x, status.last_date], y=[data["Close"].iloc[-1], status.last_close],
                             mode="lines", line={"color": "rgba(242,245,248,0.38)", "width": 2, "dash": "dot"},
                             hoverinfo="skip", showlegend=False), row=1, col=1)
    fig.add_trace(go.Scatter(x=[status.last_date], y=[status.last_close], mode="markers",
                             marker={"size": 10, "color": ui.TEXT, "line": {"width": 2, "color": ui.PLOT_BG}},
                             hovertemplate="이번 달 최근 종가 " + yfmt + "<extra></extra>", showlegend=False), row=1, col=1)
    # the two lines this month's close has to clear (solid, told apart by color)
    for level, color, name, text in ((status.green_above, LINE_FULL, "100% 기준", f"이달 말 100% 기준 ≥ {status.green_above:,.{digits}f}"),
                                     (status.red_below, LINE_NONE, "0% 기준", f"이달 말 0% 기준 < {status.red_below:,.{digits}f}")):
        fig.add_trace(go.Scatter(x=[last_confirmed_x, seg_end], y=[level, level], mode="lines",
                                 line={"color": color, "width": 2.4}, name=name, hovertemplate=text + "<extra></extra>"),
                      row=1, col=1)

    # 2) 60-day disparity; overheated days (>= threshold) as dots
    fig.add_trace(go.Scatter(x=disp["Date"], y=disp["Disparity"], name="60일 이격도", mode="lines",
                             line={"color": "rgba(242,245,248,0.62)", "width": 1.4}, showlegend=False,
                             hovertemplate="%{x|%Y-%m-%d}<br>이격도 %{y:.1f}<extra></extra>"), row=2, col=1)
    fig.add_trace(go.Scatter(x=hot["Date"], y=hot["Disparity"], mode="markers", name=f"과열({engine.DEV_THRESHOLD:.0f}↑)",
                             marker={"size": 5, "color": MA5_COLOR},
                             hovertemplate="%{x|%Y-%m-%d}<br>과열 · 이격도 %{y:.1f}<extra></extra>"), row=2, col=1)
    fig.add_hline(y=engine.DEV_THRESHOLD, line={"color": "rgba(255,255,255,0.5)", "width": 1, "dash": "dash"}, row=2, col=1)
    fig.add_hline(y=100, line={"color": "rgba(255,255,255,0.18)", "width": 1}, row=2, col=1)

    # 3) stock-weight ribbon: one segment per run, this month's faded
    for run in signal_runs(data):
        span = run["end"] - run["start"]
        fig.add_trace(go.Bar(
            x=[run["start"] + span / 2], y=[1], width=[(span - pd.Timedelta(days=2)).total_seconds() * 1000],
            marker={"color": SIGNAL_COLOR[run["sig"]], "line": {"width": 0}},
            hovertemplate=f"{level_name(run['sig'])} · {run['months']}개월<extra></extra>", showlegend=False,
        ), row=3, col=1)
    span = month_end + pd.Timedelta(days=1) - month_start
    fig.add_trace(go.Bar(
        x=[month_start + span / 2], y=[1], width=[(span - pd.Timedelta(days=2)).total_seconds() * 1000],
        marker={"color": SIGNAL_COLOR[status.live_signal], "opacity": 0.35, "line": {"width": 0}},
        hovertemplate="이번 달 진행 중<extra></extra>", showlegend=False,
    ), row=3, col=1)

    panel_label(fig, 1, "월봉")
    disp_now = f"{status.disparity:.1f}" if status.disparity is not None else "N/A"
    panel_label(fig, 2, f"이격도 <b>{disp_now}</b> · {engine.DEV_THRESHOLD:.0f} 과열")
    panel_label(fig, 3, "비중", middle=True)

    _style(fig, 440)
    fig.update_layout(bargap=0, margin={"l": 10, "r": 12, "t": 36, "b": 24})
    fig.update_xaxes(showgrid=False, tickformat="%y.%m",
                     range=[x.iloc[0] - pd.Timedelta(days=20), seg_end + pd.Timedelta(days=5)])
    # log scale: a 10% move is the same height early and late in the range
    fig.update_yaxes(type="log", tickformat=",.0f", nticks=5, row=1, col=1)
    fig.update_yaxes(tickvals=[100, engine.DEV_THRESHOLD], row=2, col=1)
    fig.update_yaxes(visible=False, range=[0, 1], showgrid=False, row=3, col=1)
    return fig


def signal_key_html() -> str:
    """One-line key for the signal ribbon, as page text so it wraps on phones."""
    swatch = lambda sig: (f"<span style='display:inline-block;width:10px;height:10px;border-radius:2px;"
                          f"background:{SIGNAL_COLOR[sig]};margin:0 5px 0 10px;vertical-align:-1px'></span>")
    items = "".join(f"{swatch(sig)}{weight_text(engine.SIGNAL_WEIGHT[sig])}" for sig in ("green", "yellow", "red"))
    return f"<div class='tj-caption' style='margin-top:-.2rem'>월별 주식 비중{items} · 로그 눈금</div>"


# ── Sections ───────────────────────────────────────────────────────────────────
def md(markup: str) -> None:
    st.markdown(ui.html(markup), unsafe_allow_html=True)


def index_panel(status: engine.IndexStatus, tag: str | None = None, selected: bool = False) -> str:
    disp = fmt_num(status.disparity, 1)
    heat = f"<b>이격도 {disp} 과열 · 한 단계 낮춤</b>" if status.overlay_active else f"이격도 {disp}"
    meta = f"{signal_chip(status.signal, '5·10개월선 ')}<span style='margin:0 9px;color:rgba(255,255,255,.24)'>·</span>{heat}"
    if status.uncapped_weight is not None and status.final_weight < status.uncapped_weight:
        meta += (f"<span style='margin:0 9px;color:rgba(255,255,255,.24)'>·</span>"
                 f"<b>{escape(status.market_label or '')} {weight_text(status.market_weight)}로 제한</b>")
    cash = 1 - status.final_weight
    name = f"{status.label} {status.key}" + (f" · {tag}" if tag else "")
    return f"""
      <div class="kr-panel{' sel' if selected else ''}">
        <div class="top"><span>{escape(name)}</span><span>{month_label(status.confirmed_month + 1)} 비중 · {month_label(status.confirmed_month)} 말 확정</span></div>
        <div class="weight">{weight_text(status.final_weight)}<small>주식 · 현금 {weight_text(cash)}</small></div>
        <div class="meta">{meta}</div>
      </div>
    """


def render_banners(statuses: list[engine.IndexStatus], monthly_by_key: dict, today: date) -> None:
    confirmed = [s for s in statuses if s.just_confirmed]
    if confirmed:
        changes, same = [], []
        for s in confirmed:
            monthly = monthly_by_key[s.key]
            prev = monthly.iloc[-2]["Signal"] if len(monthly) >= 2 else None
            if prev and prev != s.signal:
                changes.append(f"{s.label} {weight_text(engine.SIGNAL_WEIGHT[prev])} → {weight_text(engine.SIGNAL_WEIGHT[s.signal])}")
            else:
                same.append(s.label)
        if changes:
            md(f"<div class='tj-note warn'>{month_label(confirmed[0].confirmed_month)} 신호 변경 · {escape(', '.join(changes))}</div>")
        if same:
            md(f"<div class='tj-note ok'>{month_label(confirmed[0].confirmed_month)} 신호 확정 · {escape(', '.join(same))} 유지</div>")
    if engine.is_last_trading_day_of_month(today):
        md("<div class='tj-note warn'>오늘 종가로 다음 달 비중 확정</div>")


def zone_position(price: float, red: float, green: float) -> float:
    """Where a price sits on the zone bar, in % of its width. The yellow zone
    (red..green) is the middle half; red and green get a quarter each."""
    span = (green - red) or price * 0.1
    if price < red:
        pos = 25 - (red - price) / (span * 0.5) * 25
    elif price >= green:
        pos = 75 + (price - green) / (span * 0.5) * 25
    else:
        pos = 25 + (price - red) / span * 50
    return max(3.0, min(97.0, pos))


def render_detail(status: engine.IndexStatus, today: date, eyebrow: str) -> None:
    """This month at a glance: one bar showing which signal the latest close
    would give at month-end, with the two prices that separate the zones."""
    d = price_digits(status.key)
    left = engine.trading_days_left_in_month(today)
    red, green, close = status.red_below, status.green_above, status.last_close
    pos = zone_position(close, red, green)
    live = status.live_signal
    w = lambda sig: weight_text(engine.SIGNAL_WEIGHT[sig])
    to_green = (green / close - 1) * 100
    to_red = (red / close - 1) * 100
    foot = [f"100%까지 {fmt_pct(to_green)}" if close < green else "100% 구간",
            f"0%까지 {fmt_pct(to_red)}" if close >= red else "0% 구간"]
    if status.disparity_trigger:
        foot.append(f"과열 {fmt_num(status.disparity_trigger, d)} ({fmt_pct((status.disparity_trigger / close - 1) * 100)})")
    if 0 < left <= 5:
        foot.append(f"<b style='white-space:nowrap'>월말까지 {left}거래일</b>")
    heat = ""
    if status.overlay_active:
        heat = (f"<div class='tj-note warn' style='margin:.9rem 0 0'>이격도 {fmt_num(status.disparity, 1)} 과열 · "
                f"주식 {weight_text(status.final_weight)}로 한 단계 낮춤</div>")
    cap = ""
    if status.uncapped_weight is not None and status.final_weight < status.uncapped_weight:
        cap = (f"<div class='tj-note warn' style='margin:.9rem 0 0'>시장 필터 · {escape(status.market_label or '')} 이번 달 비중 "
               f"{weight_text(status.market_weight)} → 이 종목은 {weight_text(status.final_weight)}까지만 "
               f"(자체 신호 {weight_text(status.uncapped_weight)})</div>")
    md(f"""
        <div class="kr-zone" id="kr-detail">
          <div class="kr-zone-head"><span>{month_label(status.last_date.to_period("M") + 1)} 비중 예상 · 이달 말 종가 기준</span>
            <span>현재 <b>{fmt_num(close, d)}</b> · {ui.kdate(status.last_date)}</span></div>
          <div class="kr-bar">
            <div class="seg{' on' if live == 'red' else ''}">{w('red')}</div>
            <div class="seg{' on' if live == 'yellow' else ''}">{w('yellow')}</div>
            <div class="seg{' on' if live == 'green' else ''}">{w('green')}</div>
            <div class="kr-marker" style="left:{pos:.1f}%"></div>
          </div>
          <div class="kr-ticks">
            <span style="left:25%">{fmt_num(red, d)}</span>
            <span style="left:75%">{fmt_num(green, d)}</span>
          </div>
          <div class="kr-zone-foot">{' · '.join(foot)}</div>
          {heat}{cap}
        </div>
    """)


def backtest_line(backtests: dict) -> str:
    """Past results of the rule vs just holding, for whatever is on screen."""
    over = backtests["overlay"]
    rule, hold = over["system"], over["hold"]
    pct = lambda v: fmt_pct(v * 100, 1, sign=False)
    tail = "<span class='sep'>·</span>시장 필터 적용" if backtests.get("filtered") else ""
    luck = backtests.get("luck")
    luck_line = ""
    if luck:
        luck_line = (f"<span class='luck'>판단하는 날을 월말 대신 다른 날로 바꾸면 연 {pct(luck['cagr_min'])}~{pct(luck['cagr_max'])}"
                     f" · 최대 낙폭 {pct(luck['mdd_best'])}~{pct(luck['mdd_worst'])} ({luck['runs']}가지)</span>")
    return (f"<div class='kr-bt'>과거 성과 {over['start']:%Y}~{tail}<span class='sep'>·</span>다음 날 종가 체결"
            f"<span class='sep'>·</span>이 규칙 연 <b>{pct(rule['cagr'])}</b> · 최대 낙폭 {pct(rule['mdd'])}"
            f"<span class='sep'>|</span>그냥 보유 연 {pct(hold['cagr'])} · 최대 낙폭 {pct(hold['mdd'])}{luck_line}</div>")


UP_BAR, DOWN_BAR = "#4C8DF0", "#E0656A"   # same blue-up / red-down as the US page's candles
VOL_ZONES = ((1.3, "평소"), (2.0, "큼"), (4.0, "매우 큼"))   # upper edge of each zone, as a multiple of the usual swing
VOL_MAX = 4.0


def trend_frame(daily: pd.DataFrame, days: int = 252) -> pd.DataFrame:
    """Last `days` closes with the 105- and 210-day averages (NaN until enough history)."""
    close = daily["Close"].astype("float64").reset_index(drop=True)
    frame = pd.DataFrame({
        "Date": pd.to_datetime(daily["Date"]).reset_index(drop=True),
        "Close": close,
        "MA_S": close.rolling(engine.DAILY_MA_SHORT).mean(),
        "MA_L": close.rolling(engine.DAILY_MA_LONG).mean(),
    })
    return frame.iloc[-days:].reset_index(drop=True)


def trend_sentence(view: engine.DailyView, subject: str = "지수") -> str:
    """'지수가 두 평균선 아래 → 매일 기준 0%' style line, or a short-history note."""
    if not view.trend:
        return "평균선을 그리기엔 기간이 짧음"
    above_s, above_l = view.last_close > view.ma_short, view.last_close > view.ma_long
    where = ("두 평균선 모두 위" if above_s and above_l else
             "두 평균선 아래" if not above_s and not above_l else
             "105일선 위 · 210일선 아래" if above_s else "210일선 위 · 105일선 아래")
    return f"{subject}가 {where} → 매일 기준 {weight_text(engine.SIGNAL_WEIGHT[view.trend])}"


def build_trend_chart(frame: pd.DataFrame, digits: int = 2) -> go.Figure:
    yfmt = f"%{{y:,.{digits}f}}"
    fig = go.Figure()
    for col, name, color, width in (("MA_L", "210일선", MA10_COLOR, 1.6), ("MA_S", "105일선", MA5_COLOR, 1.6),
                                    ("Close", "종가", CLOSE_COLOR, 1.8)):
        if frame[col].notna().any():
            fig.add_trace(go.Scatter(x=frame["Date"], y=frame[col], name=name, mode="lines",
                                     line={"color": color, "width": width},
                                     hovertemplate=f"{name} {yfmt}<extra></extra>"))
    last = frame.iloc[-1]
    fig.add_trace(go.Scatter(x=[last["Date"]], y=[last["Close"]], mode="markers", showlegend=False, hoverinfo="skip",
                             marker={"size": 8, "color": CLOSE_COLOR}))
    fig.update_layout(height=200, margin={"l": 4, "r": 4, "t": 6, "b": 22}, showlegend=False,
                      hovermode="x unified", dragmode=False, **ui.PLOT_LAYOUT)
    fig.update_xaxes(fixedrange=True, tickformat="%-m월", hoverformat="%Y-%m-%d", nticks=6,
                     tickfont={"color": "rgba(245,245,247,0.54)", "size": 10}, **ui.X_GRID)
    fig.update_yaxes(fixedrange=True, side="right", nticks=4, tickformat=",.0f",
                     tickfont={"color": "rgba(245,245,247,0.46)", "size": 10}, **ui.Y_GRID)
    return fig


def momentum_html(momentum: list[tuple[int, float | None]], bar_px: int = 92) -> str:
    """1·3·6·12-month changes as diverging bars around a zero line (gains up, losses down)."""
    if not any(p is not None for _, p in momentum):
        return ""
    known = [p for _, p in momentum if p is not None]
    top, bot = max([p for p in known if p > 0], default=0.0), max([-p for p in known if p < 0], default=0.0)
    span = (top + bot) or 1.0
    label = 20
    up_h = bar_px * top / span + label if top else 4
    dn_h = bar_px * bot / span + label if bot else 4
    ups, dns, xs = [], [], []
    for days, pct in momentum:
        xs.append(f"<span>{days // 21}개월</span>")
        if pct is None:
            ups.append("<div><span class='num na'>–</span></div>" if top else "<div></div>")
            dns.append("<div></div>" if top else "<div><span class='num na'>–</span></div>")
            continue
        h = max(bar_px * abs(pct) / span, 2)
        num = f"<span class='num'>{fmt_pct(pct)}</span>"
        if pct > 0:
            ups.append(f"<div>{num}<span class='bar' style='height:{h:.0f}px;background:{UP_BAR}'></span></div>")
            dns.append("<div></div>")
        else:
            ups.append("<div></div>")
            dns.append(f"<div><span class='bar' style='height:{h:.0f}px;background:{DOWN_BAR}'></span>{num}</div>")
    return (f"<div class='kr-mom-plot'><div class='half up' style='height:{up_h:.0f}px'>{''.join(ups)}</div>"
            f"<div class='zero'></div><div class='half dn' style='height:{dn_h:.0f}px'>{''.join(dns)}</div></div>"
            f"<div class='kr-mom-x'>{''.join(xs)}</div>")


def momentum_sentence(up: int, total: int) -> str:
    """'4개 기간 중 1개만 이익 → 대체로 하락 흐름' style line."""
    if total == 0:
        return "데이터 부족"
    share = up / total
    mood = ("모든 기간 이익 → 강한 상승 흐름" if share == 1 else
            "대체로 상승 흐름" if share > 0.5 else
            "엇갈림" if share == 0.5 else
            "모든 기간 손실 → 강한 하락 흐름" if share == 0 else "대체로 하락 흐름")
    return f"{total}개 기간 중 {up}개 이익 → {mood}" if 0 < share < 1 and share != 0.5 else f"{total}개 기간 중 {up}개 이익 · {mood}"


EV_LABELS = {"trend": dict(enumerate(engine.TREND_STATES)),
             "mom": {k: f"{k}/4 이익" for k in range(5)},
             "vol": {0: "평소(1.3배↓)", 1: "큼(1.3~2배)", 2: "매우 큼(2배↑)"}}


def evidence_verdict(drop: float, base: float) -> tuple[str, str]:
    """How the current state compared with an ordinary day, in plain words."""
    gap = drop - base
    if gap >= 8:
        return "hi", "평소보다 위험했음"
    if gap <= -8:
        return "lo", "평소보다 안전했음"
    return "eq", "평소와 큰 차이 없음"


def evidence_html(ev: dict | None) -> str:
    """What happened next in each state of this reading, from this name's own past.
    Bars = share of days followed by a 10%+ further fall within 3 months; the white
    tick = the same share over all days; the current state is highlighted."""
    if not ev:
        return ""
    rows = [r for r in ev["rows"] if r["days"] > 0]
    top = max([r["drop"] for r in rows] + [ev["base_drop"]]) or 1.0
    scale = lambda v: v / top * 100
    cur = next((r for r in rows if r["code"] == ev["current"]), None)
    text = ""
    if cur:
        tone, word = evidence_verdict(cur["drop"], ev["base_drop"])
        text = (f"<div class='t'>지금과 같은 상태였던 <b>{cur['days']:,}일</b> 중 <b>{cur['drop']:.0f}%</b>는 3개월 안에 10% 넘게 더 빠졌습니다"
                f" (아무 날이나 {ev['base_drop']:.0f}%)<span class='verdict {tone}'>{word}</span><br>"
                f"3개월 뒤 평균 등락 {fmt_pct(cur['avg'])} (아무 날이나 {fmt_pct(ev['base_avg'])})</div>")
    bars = "".join(
        f"<div class='row{' now' if r['code'] == ev['current'] else ''}'>"
        f"<span class='lb'>{'● ' if r['code'] == ev['current'] else ''}{EV_LABELS[ev['kind']][r['code']]}</span>"
        f"<span class='track'><span class='fill' style='width:{scale(r['drop']):.1f}%'></span>"
        f"<span class='base' style='left:{scale(ev['base_drop']):.1f}%'></span></span>"
        f"<span class='pct'>{r['drop']:.0f}%</span></div>"
        for r in rows)
    cap = (f"막대 = 그 상태였던 날 중 3개월 안에 10% 넘게 더 빠진 비율 · <b style='color:#E0A43A'>● 노란 막대 = 지금</b> · 흰 세로선 = 아무 날이나 {ev['base_drop']:.0f}% · "
           f"{ev['start']:%Y.%m}~{ev['end']:%Y.%m} 이 종목·지수 자체 기록 · 같은 하락장의 여러 날이 겹쳐 셈")
    return f"<div class='kr-ev'><div class='h'>과거엔 어땠나</div>{text}{bars}<div class='cap'>{cap}</div></div>"


def vol_zone(ratio: float) -> str:
    for edge, name in VOL_ZONES:
        if ratio < edge:
            return name
    return VOL_ZONES[-1][1]


def vol_gauge_html(ratio: float) -> str:
    """0x..4x of the usual swing in three zones, with a pin at today's ratio."""
    zone, lo, segs, names = vol_zone(ratio), 0.0, [], []
    for edge, name in VOL_ZONES:
        on, flex = " on" if name == zone else "", f"flex:{edge - lo:.2f} 1 0"
        segs.append(f"<div class='seg{on}' style='{flex}'></div>")
        names.append(f"<div class='{on.strip()}' style='{flex}'>{name}</div>")
        lo = edge
    pos = min(max(ratio, 0.0), VOL_MAX) / VOL_MAX * 100
    tag_pos = min(max(pos, 9.0), 91.0)
    shown = f"{ratio:.1f}배" if ratio <= VOL_MAX else f"{ratio:.1f}배 ▸"
    ticks = "".join(f"<span style='left:{v / VOL_MAX * 100:.1f}%'>{'0' if v == 0 else f'{v:g}배'}</span>" for v in (0, 1, 2, 3, 4))
    return (f"<div class='kr-gauge'><div class='tag' style='left:{tag_pos:.1f}%'>{shown}</div>"
            f"<div class='segs'>{''.join(segs)}</div><div class='pin' style='left:{pos:.1f}%'></div>"
            f"<div class='zones'>{''.join(names)}</div><div class='ticks'>{ticks}</div></div>")


def render_daily(view: engine.DailyView, status: engine.IndexStatus, daily: pd.DataFrame | None = None,
                 digits: int = 2) -> None:
    """Readings that move every day, so a turn is visible before month-end.
    They never change the weight; the monthly rule stays the decision."""
    subject = "지수" if status.key in engine.INDEXES else "주가"
    head = (f"<div class='kr-zone-head'><span>매일 보는 보조 지표 · 비중은 바꾸지 않음</span>"
            f"<span>{ui.kdate(view.last_date)} 종가</span></div>")

    # 1) trend: price against the two daily averages
    frame = trend_frame(daily) if daily is not None and len(daily) >= 20 else None
    key = ("<div class='kr-key'><span><i style='background:{c}'></i>종가</span>"
           "<span><i style='background:{s}'></i>105일선</span><span><i style='background:{l}'></i>210일선</span></div>"
           ).format(c=CLOSE_COLOR, s=MA5_COLOR, l=MA10_COLOR)
    md(f"<div class='kr-daily top'>{head}<div class='kr-dsec'><div class='lab'>① 추세 · 오르는 중인가, 내리는 중인가</div>"
       f"<div class='help'>{subject}가 최근 약 5개월(105일)·10개월(210일) 평균 가격보다 위면 상승 추세, 아래면 하락 추세</div>"
       f"<div class='say'>{trend_sentence(view, subject)}</div>{key if frame is not None else ''}</div></div>")
    if frame is not None:
        st.plotly_chart(build_trend_chart(frame, digits), use_container_width=True, config=PLOT_CONFIG,
                        key="kr_daily_trend")

    evs = {}
    if daily is not None and len(daily) > engine.VOL_NORMAL_DAYS + engine.EVIDENCE_DAYS:
        try:
            states = engine.reading_states(daily)
            last = states.iloc[-1]
            for kind in ("trend", "mom", "vol"):
                now = None if pd.isna(last[kind]) else int(last[kind])
                evs[kind] = engine.evidence(daily, kind, now, states)
        except Exception:
            evs = {}

    parts = []
    if view.trend:
        parts.append(f"<div class='foot' style='margin-top:0'>105일선 대비 {fmt_pct(view.dist_short)}"
                     f" · 210일선 대비 {fmt_pct(view.dist_long)}</div>")
        parts.append(evidence_html(evs.get("trend")))

    # 2) momentum: 1, 3, 6, 12-month change
    if view.mom_total:
        parts.append(f"<div class='kr-dsec'><div class='lab'>② 기간별 수익률 · 그때 샀다면 지금 이익일까</div>"
                     f"<div class='help'>막대 하나 = 1·3·6·12개월 전에 샀다면 지금 수익률. 위로 뻗으면 이익, 아래로 뻗으면 손실</div>"
                     f"<div class='say'>{momentum_sentence(view.mom_up, view.mom_total)}</div>"
                     f"{momentum_html(view.momentum)}{evidence_html(evs.get('mom'))}</div>")

    # 3) swing: last 20 days against the usual year
    ratio = view.vol_ratio
    if ratio is None:
        parts.append("<div class='kr-dsec'><div class='lab'>③ 흔들림 · 요즘 하루하루 얼마나 크게 움직이나</div><div class='say'>데이터 부족</div></div>")
    else:
        zone = vol_zone(ratio)
        say = "평소 수준" if zone == "평소" else f"평소의 {ratio:.1f}배 · {zone}"
        day_now, day_usual = view.vol / 252 ** 0.5, view.vol_normal / 252 ** 0.5
        parts.append(f"<div class='kr-dsec'><div class='lab'>③ 흔들림 · 요즘 하루하루 얼마나 크게 움직이나</div>"
                     f"<div class='help'>1배 = 평소. 아래 '과거엔 어땠나'에 이럴 때 실제로 어떻게 됐는지 표시</div>"
                     f"<div class='say'>{say}</div>"
                     f"{vol_gauge_html(ratio)}"
                     f"<div class='foot'>요즘 하루 평균 ±{day_now:.1f}% 움직임 · 평소는 ±{day_usual:.1f}% (최근 20일 vs 지난 1년 중간값)</div>"
                     f"{evidence_html(evs.get('vol'))}</div>")

    note = ""
    if view.trend:
        daily_w, month_w = engine.SIGNAL_WEIGHT[view.trend], status.final_weight
        nxt = month_label(status.last_date.to_period("M"))
        if daily_w > month_w:
            note = (f"<div class='tj-note ok' style='margin:1rem 0 0'>매일 기준으로는 {weight_text(daily_w)} 수준까지 회복 · "
                    f"비중은 {nxt} 말 종가로 판정</div>")
        elif daily_w < month_w:
            note = (f"<div class='tj-note warn' style='margin:1rem 0 0'>매일 기준으로는 {weight_text(daily_w)}로 약해짐 · "
                    f"월말 전 하락 경고 ({nxt} 말 종가로 판정)</div>")
    md(f"<div class='kr-daily'>{''.join(parts)}{note}</div>")


def render_rule() -> None:
    with st.expander("규칙"):
        md(
            f"""
            <div class="kr-rule">
            <b>기본 비중 · 5·10개월선</b><br>
            월말 종가가 5개월·10개월 월말 평균 둘 다 위 100%, 하나만 위 50%, 둘 다 아래 0%. 다음 달 내내 유지.<br><br>
            <b>과열 · 60일 이격도 {engine.DEV_THRESHOLD:.0f}</b><br>
            이격도 = 종가 ÷ 60거래일 평균 × 100. {engine.DEV_THRESHOLD:.0f} 이상인 동안 한 단계 낮춤(100→50, 50→0).<br><br>
            <b>근거</b><br>
            『돈을 불러오는 TIP』의 비중 규칙(이격도 130, 5개월선, 주봉 RSI 70)을 코스피 2004~·코스닥 2001~ 일봉으로 검증.
            5개월선이 뼈대, 이격도는 120에서 수익률·낙폭 모두 개선(코스닥은 130 도달 이력 없음). RSI 70은 과다 발동으로 제외.
            (120은 같은 기간 데이터로 고른 값이라 실제 효과는 이보다 작을 수 있음.)<br><br>
            <b>과거 성과 계산</b><br>
            월말 종가는 장이 끝나야 알 수 있으므로 매매는 <b>다음 날 종가</b>로 계산합니다(당일 종가 매매는 미래 정보를 쓴 셈이라
            성과가 부풀려짐 · Zakamulin 2018). 거래비용 지수·ETF 0.1%, 개별 종목 0.3%. 배당 미포함, 현금 이자 0.<br>
            판단하는 날이 하루만 달라도 결과가 크게 바뀝니다. 그래서 '월말' 대신 21거래일 단위로 판단일을 21가지로 바꿔 돌린
            범위를 함께 표시합니다(Hoffstein·Faber·Braun, Rebalance Timing Luck). 대표 수치가 범위 위쪽이면 판단일 운이 섞인 것입니다.
            추세 규칙은 대체로 <b>수익보다 낙폭을 줄이는 도구</b>입니다(Faber 2007 · Zakamulin 2018).<br><br>
            <b>매일 보는 보조 지표 (비중은 바꾸지 않음)</b><br>
            월말 판정 사이에도 흐름이 보이도록 매일 갱신합니다.<br>
            · 추세: 105·210거래일 평균(≈5·10개월선의 일간판)으로 같은 규칙을 매일 적용했을 때의 비중.
            일간 신호는 헛신호가 더 많아 판정 대신 경고로만 씁니다.<br>
            · 기간별 수익률: 1·3·6·12개월 전에 샀다면 지금 이익인지, 이익인 기간의 개수. 여러 기간을 함께 보면 한 기간보다 잡음이 적습니다(Levine·Pedersen 2016).<br>
            · 흔들림: 최근 20일 변동성 ÷ 평소(1년 변동성 중앙값). 변동성이 클 때 큰 손실이 몰립니다(Moreira·Muir 2017 · Harvey 외 2018).<br>
            · 매일 기준과 월 비중이 다르면 위에 '회복' 또는 '하락 경고'로 표시합니다.<br>
            · <b>과거엔 어땠나</b>: 화면에 보이는 지수·종목 자체의 과거에서, 각 상태였던 날 이후 3개월 안에 10% 넘게 더 빠진 비율과
            3개월 뒤 평균 등락. 상태 판정은 그날까지의 데이터만 사용(미래 정보 없음). 하락장 하나가 여러 날로 겹쳐 세지므로
            표본이 적은 상태(예: 흔들림 2배 이상)는 참고 수준입니다. 코스피 기준으로는 흔들림의 차이가 가장 컸고,
            기간별 수익률은 차이가 작았습니다.<br><br>
            <b>시장 필터 (개별 종목)</b><br>
            종목의 비중은 그 종목이 속한 시장(코스피 또는 코스닥)의 비중을 넘지 않습니다. 지수가 50%면 종목도 최대 50%,
            0%면 0%. 현재 상장 종목 무작위 100개씩 두 번 확인했을 때, 규칙을 써도 손해 보는 종목이 약 49% → 38%,
            최대 낙폭 중앙값이 -70·-73% → -59·-61%로 줄었습니다(수익 중앙값도 연 0.2~0.4% → 1.2~1.8%). 그래도 그냥 보유한 수익률보다는 낮았습니다.<br><br>
            <b>개별 종목</b><br>
            같은 계산 적용. 규칙은 지수 기준으로 검증됐습니다. 현재 상장된 종목 무작위 99개(2008~, 거래비용 0.3%)로 확인하니
            낙폭이 줄어든 종목은 89%였지만 수익이 그냥 보유보다 높았던 종목은 34%였습니다. 즉 개별 종목에서는 수익을 늘리기보다
            하락폭을 줄이는 도구에 가깝습니다(상장폐지 종목이 빠진 표본이라 실제는 이보다 나쁠 수 있음). 종목 아래 '과거 성과'를 함께 확인하세요.
            종목은 KRX(KIND), ETF는 네이버 금융 목록(매일 갱신).<br><br>
            <b>한계</b><br>
            월중 급락은 피할 수 없음 · 헛신호 있음 · 투자 권유 아님.
            </div>
            """
        )


# KRX(KIND) 업종 → short sector names (KSIC labels are long and generic).
SECTOR_SHORT = [
    ("반도체", "반도체"), ("전자부품", "전자부품"), ("특수 목적용 기계", "산업장비"), ("일반 목적용 기계", "기계"),
    ("이차전지", "2차전지"), ("절연선", "전선·케이블"), ("전동기", "전력기기"), ("기타 전기장비", "전기장비"),
    ("통신 및 방송 장비", "통신장비"), ("전기 통신", "통신"), ("화학", "화학"), ("항공기", "항공우주"),
    ("석유 정제", "정유"), ("자동차 신품 부품", "자동차부품"), ("자동차", "자동차"), ("선박", "조선"),
    ("무기", "방산"), ("의약", "제약·바이오"), ("의료용", "의료기기"), ("소프트웨어", "소프트웨어"),
    ("포털", "인터넷"), ("자료처리", "인터넷"), ("건설", "건설"), ("보험", "보험"), ("은행", "은행"),
    ("증권", "증권"), ("기타 금융", "지주·금융"), ("철강", "철강"), ("항공 여객", "항공"), ("연구개발", "연구개발"),
    ("정밀기기", "정밀기기"), ("엔지니어링", "엔지니어링"), ("도매", "유통"), ("소매", "유통"),
    ("게임", "게임"), ("영화", "미디어"), ("방송", "미디어"), ("식료품", "식품"), ("음료", "식품"),
    ("화장품", "화장품"), ("운송장비", "운송장비"), ("해상 운송", "해운"),
    ("컴퓨터 프로그래밍", "소프트웨어"), ("컴퓨터", "IT기기"), ("회사 본부", "지주"), ("전기업", "유틸리티"),
    ("가스", "유틸리티"), ("부동산", "부동산"), ("광고", "광고"), ("교육", "교육"), ("학원", "교육"),
    ("플라스틱", "소재"), ("고무", "소재"), ("유리", "소재"), ("시멘트", "소재"), ("비철금속", "비철금속"),
    ("금속", "금속"), ("의복", "의류"), ("섬유", "섬유"), ("신발", "의류"), ("영상", "미디어"),
    ("출판", "미디어"), ("숙박", "레저"), ("오락", "레저"), ("여행", "레저"), ("화물 운송", "물류"),
    ("운송관련", "물류"), ("금융 지원", "금융"), ("신탁", "금융"), ("음향", "IT기기"), ("조명", "전기장비"),
]


def short_sector(industry) -> str:
    text = " ".join(str(industry or "").split())
    if not text or text.lower() == "nan":
        return ""
    for key, label in SECTOR_SHORT:
        if key in text:
            return label
    # fallback: drop generic words and keep whole words only (no mid-word cuts)
    for junk in ("그외 ", "기타 ", " 제조업", " 서비스업"):
        text = text.replace(junk, " ")
    text = text.split(";")[0].replace(" 및 ", " ").strip()
    first = text.split()[0] if text.split() else ""
    return first[:-1] if first.endswith("업") and len(first) > 2 else first


@st.cache_data(show_spinner=False, ttl=60 * 60 * 24)
def sector_map(day_key: str) -> dict:
    """code → short sector, from the KRX company list (falls back to the bundled copy)."""
    listing, _ = load_listing(day_key)
    return {str(c): short_sector(i) for c, i in zip(listing["code"], listing["industry"])}


def fmt_value_mil(value) -> str:
    """Naver's trading value is in 백만원: 3,141,812 → 3.14조, 446,733 → 4,467억."""
    if value is None or pd.isna(value):
        return "—"
    v = float(value)
    return f"{v / 1_000_000:.2f}조" if v >= 1_000_000 else f"{v / 100:,.0f}억"


def bt_lines(r) -> list[str]:
    """Rule vs buy-and-hold on this name's own history, as two short lines.
    Empty when the scan has no figures (older scan files) or under 3 years of history."""
    vals = [getattr(r, k, None) for k in ("bt_years", "bt_rule_cagr", "bt_hold_cagr", "bt_rule_mdd", "bt_hold_mdd")]
    if any(v is None or pd.isna(v) for v in vals) or float(vals[0]) < 3:
        return []
    _, rc, hc, rm, hm = (float(v) for v in vals)
    return [f"규칙 연 {rc * 100:+.1f}% · 낙폭 {rm * 100:.0f}%",
            f"보유 연 {hc * 100:+.1f}% · 낙폭 {hm * 100:.0f}%"]


def bt_years_note(r) -> str:
    years = getattr(r, "bt_years", None)
    return f" · {float(years):.0f}년" if years is not None and pd.notna(years) and float(years) >= 3 else ""


def top100_row(r, sectors: dict | None = None) -> dict:
    """One list row as plain values for kr_list_component."""
    ok = r.status == "ok"
    kind = getattr(r, "kind", None)
    theme = getattr(r, "theme", "")
    theme = theme if isinstance(theme, str) and theme and theme.lower() != "nan" else ""
    sector = theme or (sectors or {}).get(str(r.code), "")  # today's theme; KRX sector when none
    meta = f"{r.code} · {engine.MARKET_LABEL.get(r.market, r.market)}"
    if isinstance(kind, str):
        meta = f"{r.code} · {ETF_KIND_LABEL.get(kind, kind)} · {getattr(r, 'basis', '') or ''} 기준"
    if ok and bt_lines(r):
        meta += bt_years_note(r)
    color = lambda v: SIGNAL_COLOR[{1.0: "green", 0.5: "yellow", 0.0: "red"}[float(v)]] if ok and pd.notna(v) else ""
    chg = float(r.change_pct) if pd.notna(r.change_pct) else None
    note = getattr(r, "note", None)
    return {
        "code": str(r.code),
        "rank": int(r.rank),
        "name": str(r.name),
        "meta": meta,
        "price": f"{r.close:,.0f}" if pd.notna(getattr(r, "close", None)) else "—",
        "chg": f"{chg:+.2f}%" if chg is not None else "",
        "tone": "up" if chg and chg > 0 else ("down" if chg and chg < 0 else ""),
        "value": fmt_value_mil(r.value_mil),
        "w": weight_text(r.weight) if ok else "—",
        "w_color": color(r.weight),
        "n": weight_text(r.next_weight) if ok else "—",
        "n_color": color(r.next_weight),
        "up": bool(ok and float(r.next_weight) > float(r.weight)),
        "disp": f"{r.disparity:.1f}" if ok and pd.notna(r.disparity) else "—",
        "hot": bool(ok and str(r.overheated).lower() == "true"),
        "note": str(note) if isinstance(note, str) and note else "",
        "sector": sector,
        "bt": bt_lines(r) if ok else [],
        **line_fields(r, ok),
    }


def line_fields(r, ok: bool) -> dict:
    """The 100% line in price terms and how far today's close sits above it.
    Index-based ETFs have no line of their own (their signal is the index's)."""
    close = getattr(r, "close", None)
    line = getattr(r, "full_line", None)
    if (line is None or pd.isna(line)) and ok and pd.notna(getattr(r, "to_full_pct", None)) and pd.notna(close):
        if str(getattr(r, "basis", "") or "").endswith("지수"):
            return {"line": "", "near": False}
        line = float(close) * (1 + float(r.to_full_pct) / 100)
    if not ok or line is None or pd.isna(line) or not pd.notna(close) or float(line) <= 0:
        return {"line": "", "near": False}
    margin = (float(close) / float(line) - 1) * 100
    return {"line": f"선 {float(line):,.0f} · {margin:+.1f}%", "near": margin < 1.0}


def render_top100() -> None:
    md("<div class='kr-section'>신호 100% 종목</div>")
    kind = st.radio("종류", ["stock", "etf"], format_func={"stock": "주식", "etf": "ETF"}.get,
                    horizontal=True, key="kr_top_kind", label_visibility="collapsed")
    data = load_top100(kind)
    if data.empty:
        md("<div class='tj-caption'>목록 준비 중 · 평일 장 마감 후 갱신</div>")
        return
    day = pd.Timestamp(data["date"].iloc[0])
    this_m, next_m = (day.to_period("M")), (day.to_period("M") + 1)
    scope = "" if kind == "stock" else "<br>채권·금리형 제외 · 지수형은 지수 신호 · 레버리지는 100%일 때만"
    universe = "거래대금 상위 100 주식" if kind == "stock" else "거래대금 상위 30 ETF"
    md(f"<div class='tj-caption' style='margin:-.1rem 0 .9rem'>{ui.kdate(day)} 종가 · {universe} 중 {next_m.month}월 예상 100% · 과열 아님 · "
       f"상승 전환 먼저 · 누르면 상세{scope}</div>")
    filt = "시장 필터: 종목 비중은 코스피·코스닥 신호를 넘지 않습니다. " if kind == "stock" else ""
    md("<div class='tj-caption' style='margin:-.5rem 0 .9rem'>" + filt + "이 규칙은 지수에서 검증됐습니다. 개별 종목은 수익을 늘리기보다 하락폭을 줄이는 쪽이라, "
       "종목 아래의 <b>과거 성과</b>(규칙 vs 그냥 보유)를 함께 보세요. 매수 추천이 아닙니다.</div>")
    ok = data[data["status"] == "ok"].copy()
    hot_mask = ok["overheated"].astype(str).str.lower().eq("true") if "overheated" in ok else pd.Series(False, index=ok.index)
    # Candidates: projected 100% next month and not overheated; upgrades first,
    # then the ones that crossed the 100% line most recently (closest above it).
    cand = ok[(ok["next_weight"] == 1.0) & ~hot_mask].copy()
    cand["_up"] = (cand["next_weight"] > cand["weight"]).astype(int)
    sort_cols, ascending = ["_up", "to_full_pct"] if "to_full_pct" in cand else ["_up"], [False, False]
    if kind == "etf" and "kind" in cand:
        cand["_k"] = cand["kind"].map({"index": 0, "own": 1, "leverage": 2}).fillna(3)
        sort_cols, ascending = ["_k"] + sort_cols, [True] + ascending
    cand = cand.sort_values(sort_cols, ascending=ascending[:len(sort_cols)])
    if cand.empty:
        md(f"<div class='tj-caption'>오늘 신호 100% 종목 없음{market_filter_reason(ok, hot_mask)}</div>")
        render_unrated(data)
        return
    sectors = {}
    if kind == "stock":
        try:
            sectors = sector_map(engine.kst_today().isoformat())
        except Exception:
            sectors = {}
    labels = [top100_row(r, sectors)["sector"] for r in cand.itertuples()]
    mix = pd.Series(labels).replace("", pd.NA).dropna().value_counts()
    picked = kr_list_component(
        mix=[[str(name), int(n)] for name, n in mix.head(8).items()],
        rows=[top100_row(r, sectors) for r in cand.itertuples()],
        head={"w": f"{this_m.month}월 비중", "n": f"{next_m.month}월 예상"},
        selected=str(st.session_state.get("kr_query") or "").strip(),
        key=f"kr_list_{kind}", default=None,
    )
    # A tap opens that stock in this page. The search box is created after this
    # (see main), so setting it here takes effect in the same run.
    if isinstance(picked, dict) and picked.get("nonce") != st.session_state.get("_kr_pick_nonce"):
        st.session_state["_kr_pick_nonce"] = picked.get("nonce")
        st.session_state["kr_query"] = str(picked.get("code") or "")
    render_unrated(data)


def market_filter_reason(ok: pd.DataFrame, hot_mask: pd.Series) -> str:
    """Why a list is empty when the market filter is the cause: what it would have shown without it."""
    if "raw_next_weight" not in ok or "mkt_next" not in ok:
        return ""
    stocks = ok[ok["mkt_label"].notna()]
    before = int(((stocks["raw_next_weight"] == 1.0) & ~hot_mask.reindex(stocks.index, fill_value=False)).sum())
    if before == 0:
        return ""
    state = stocks.drop_duplicates("mkt_label").set_index("mkt_label")["mkt_next"]
    parts = " · ".join(f"{name} {weight_text(float(w))}" for name, w in state.items())
    return (f"<br>지수 신호가 100%가 아니라 종목도 100%가 될 수 없습니다 ({parts} 예상). "
            f"시장 필터를 쓰지 않으면 {before}개입니다.")


def render_unrated(data: pd.DataFrame) -> None:
    """Names in today's top list the rule cannot be applied to (newly listed:
    fewer than 10 month-end closes), so they don't silently vanish from the list."""
    status = data["status"].astype(str)
    # "ref" (inverse ETFs) is reference-only by design, not a failure: leave those out.
    skipped = data[(status == "short") | status.str.startswith("error")]
    if skipped.empty:
        return
    with st.expander(f"규칙 적용 불가 {len(skipped)}개 · 신규 상장 등 데이터 부족"):
        rows = []
        for r in skipped.itertuples():
            why = "상장 1년 미만" if r.status == "short" else "데이터 오류"
            rows.append(f"<div class='tj-caption' style='margin:.25rem 0'>{int(r.rank)}위 · {escape(str(r.name))} "
                        f"<span style='opacity:.6'>{escape(str(r.code))}</span> · {fmt_value_mil(r.value_mil)} · {why}</div>")
        md("".join(rows))


# ── Search ─────────────────────────────────────────────────────────────────────
@dataclass
class Target:
    """Whatever the detail section is showing: an index or a searched stock."""
    status: engine.IndexStatus
    daily: pd.DataFrame
    monthly: pd.DataFrame
    symbol: str
    start_year: int
    market: str | None = None

    @property
    def is_stock(self) -> bool:
        return self.status.key not in engine.INDEXES


def market_text(market: str | None) -> str:
    return engine.MARKET_LABEL.get(market or "", "코드로 조회")


def resolve_search(query: str, today: date, day_key: str) -> Target | None:
    """Turn the search box into a stock Target, showing any message itself."""
    q = query.strip()
    listing, live = load_listing(day_key)
    hits = engine.search_listing(listing, q)
    if engine.should_search_etfs(q, hits):
        hits = engine.combine_hits(hits, load_etf_search(engine.normalize_text(q), q, day_key))
    code = q.upper().replace(" ", "")

    if hits.empty:
        if not engine.CODE_PATTERN.match(code):
            hint = "" if live else " · 저장된 목록 기준(최근 상장 종목은 6자리 코드로 검색)"
            st.info(f"'{q}' 검색 결과 없음 · 이름 일부(나스닥100, 코스닥150) 또는 6자리 코드(069500){hint}")
            return None
        pick = {"code": code, "name": "", "market": ""}
    elif len(hits) == 1:
        pick = hits.iloc[0].to_dict()
    else:
        # An exact name/code match opens right away; the rest stay in the list.
        wanted = "".join(engine.query_tokens(q))
        exact_first = (engine.normalize_text(hits.at[0, "name"]) == wanted) or (hits.at[0, "code"].lower() == wanted)
        label = f"검색 결과 {len(hits)}개" + (" · 이름을 더 입력하면 좁혀짐" if len(hits) >= 30 else "")
        idx = st.selectbox(
            label, list(hits.index), index=0 if exact_first else None, placeholder="종목 선택",
            format_func=lambda i: f"{hits.at[i, 'name']} · {hits.at[i, 'code']} · {market_text(hits.at[i, 'market'])}",
            key=f"kr_pick_{engine.normalize_text(q)}",
        )
        if idx is None:
            return None
        pick = hits.loc[idx].to_dict()

    with st.spinner(f"{pick['name'] or pick['code']} 불러오는 중"):
        try:
            found = load_stock(pick["code"], pick.get("market") or "", day_key)
        except Exception:
            found = None
    if found is None:
        st.warning(f"{pick['name'] or pick['code']} 시세 없음")
        return None

    name = pick["name"] or found["yahoo_name"]
    try:
        status = engine.current_status(pick["code"], found["daily"], today, label=name)
    except engine.HistoryTooShort:
        st.info(f"{name} · 데이터 부족 (월말 종가 10개월, 60거래일 필요)")
        return None
    monthly = engine.monthly_signals(found["daily"], today).dropna(subset=["Signal"])
    return Target(status, found["daily"], monthly, found["symbol"], engine.STOCK_START_YEAR, pick.get("market") or None)


def pick_index(key: str) -> None:
    """Card tap: show that index and leave search mode."""
    st.session_state["kr_index"] = key
    st.session_state["kr_query"] = ""


def sync_query_param(query: str) -> None:
    """Keep ?q= in the address bar equal to the search, so the URL can be shared."""
    current = st.query_params.get("q") or ""
    if query == current:
        return
    if query:
        st.query_params["q"] = query
        st.session_state["_kr_q_seen"] = query
    elif "q" in st.query_params:
        del st.query_params["q"]


_fragment = getattr(st, "fragment", None) or (lambda func: func)


@_fragment
def render_charts(status: engine.IndexStatus, daily: pd.DataFrame, monthly: pd.DataFrame, digits: int, today: date) -> None:
    """The combined chart with its own range picker (like the US page);
    changing the range reruns only this part."""
    _, range_col = st.columns([1, 1.2])
    with range_col:
        label = st.radio("기간", list(RANGE_YEARS), index=1, horizontal=True, key="kr_range",
                         label_visibility="collapsed")
    years = RANGE_YEARS[label]
    st.plotly_chart(build_combined_chart(monthly, daily, status, years=years, digits=digits),
                    use_container_width=True, config=PLOT_CONFIG)
    md(signal_key_html())
    export = monthly.copy()
    export["Month"] = export["Month"].astype(str)
    export["Date"] = pd.to_datetime(export["Date"]).dt.strftime("%Y-%m-%d")
    st.download_button(
        label="월별 기록 CSV",
        data=export.to_csv(index=False, encoding="utf-8-sig"),
        file_name=f"{status.key}_monthly_signals_{today:%Y%m%d}.csv",
        mime="text/csv",
    )


# ── Page ───────────────────────────────────────────────────────────────────────
def main() -> None:
    today = engine.kst_today()
    day_key = today.isoformat()

    st.markdown(ui.BASE_CSS, unsafe_allow_html=True)
    ui.inject_pwa()
    st.markdown(PAGE_CSS, unsafe_allow_html=True)
    st.markdown(ui.nav_html("korea"), unsafe_allow_html=True)
    hero_slot = st.empty()
    hero_slot.markdown(ui.hero_html("Korea Market Signals", "불러오는 중", self_key="korea"), unsafe_allow_html=True)

    dailies, statuses, monthly_by_key, errors = {}, {}, {}, []
    with st.spinner("불러오는 중"):
        for key in engine.INDEXES:
            try:
                daily = load_daily(key, day_key)
                if daily.empty:
                    raise ValueError("empty")
                dailies[key] = daily
                statuses[key] = engine.current_status(key, daily, today)
                monthly_by_key[key] = engine.monthly_signals(daily, today).dropna(subset=["Signal"])
            except Exception:
                errors.append(engine.INDEXES[key]["label"])

    updated = max((s.last_date for s in statuses.values()), default=None)
    hero_slot.markdown(ui.hero_html(
        "Korea Market Signals",
        (f"{ui.kdate(updated)} 종가" + (f" · {closed}" if (closed := closed_weekdays_text(updated, today)) else ""))
        if updated is not None else "불러오기 실패",
        dot="live" if statuses else "closed", self_key="korea",
    ), unsafe_allow_html=True)

    if errors:
        st.warning(f"{', '.join(errors)} 데이터 불러오기 실패 · 잠시 후 새로고침")
    if not statuses:
        st.stop()

    render_banners(list(statuses.values()), monthly_by_key, today)
    # ?q= (shared link) opens that search once.
    shared_q = st.query_params.get("q")
    if shared_q and st.session_state.get("_kr_q_seen") != shared_q:
        st.session_state["_kr_q_seen"] = shared_q
        st.session_state["kr_query"] = str(shared_q)[:40]

    keys = list(statuses.keys())
    if st.session_state.get("kr_index") not in keys:
        st.session_state["kr_index"] = keys[0]

    # Upper part (cards, search, detail, chart) is drawn above the candidate
    # list, but the list runs first: a tap on a candidate then sets the search
    # box in this same run — one rerun, nothing inserted, nothing reloaded.
    upper, lower = st.container(), st.container()
    with lower:
        render_top100()
    with upper:
        render_upper(statuses, dailies, monthly_by_key, keys, today, day_key)

    render_rule()
    st.markdown(ui.footer_html(), unsafe_allow_html=True)


def render_upper(statuses: dict, dailies: dict, monthly_by_key: dict, keys: list, today: date, day_key: str) -> None:
    searching = bool(str(st.session_state.get("kr_query") or "").strip())

    # The index cards are the picker: a tap selects (an invisible button covers each card).
    for col, key in zip(st.columns(len(keys), gap="large"), keys):
        with col:
            md(index_panel(statuses[key], selected=(key == st.session_state["kr_index"] and not searching)))
            st.button(f"{engine.INDEXES[key]['label']} 보기", key=f"kr_card_{key}", on_click=pick_index, args=(key,))

    query = st.text_input(
        "종목 · ETF 검색", key="kr_query", label_visibility="collapsed",
        placeholder="종목 · ETF 검색 · 삼성전자, 005930, KODEX 레버리지",
    )
    sync_query_param(query.strip())
    if query.strip():
        target = resolve_search(query, today, day_key)
        if target is None:
            return
        gate_key = target.market if target.is_stock and target.market in statuses else None
        if gate_key:   # same market filter as the list, so a name looks the same in both places
            target = replace(target, status=engine.cap_to_market(target.status, statuses[gate_key]))
        md("<div class='kr-panels single'>" + index_panel(target.status, market_text(target.market), selected=True) + "</div>")
        md("<div class='tj-caption' style='margin:.2rem 0 0'>규칙은 지수 기준으로 검증 · 아래 과거 성과 참고</div>")
        eyebrow = ""
    else:
        gate_key = None
        selected = st.session_state["kr_index"]
        cfg = engine.INDEXES[selected]
        target = Target(statuses[selected], dailies[selected], monthly_by_key[selected], cfg["symbol"], cfg["start_year"], selected)
        eyebrow = ""

    status, daily, monthly = target.status, target.daily, target.monthly
    digits = price_digits(status.key)
    render_detail(status, today, eyebrow)

    try:
        backtests = load_backtests(target.symbol, target.start_year, day_key, gate_key,
                                   STOCK_COST if target.is_stock and target.market in engine.INDEXES else engine.TRADE_COST)
    except Exception:
        backtests = None
    if backtests:
        md(backtest_line(backtests))

    try:
        render_daily(engine.daily_view(daily), status, daily, digits)
    except Exception:
        pass

    render_charts(status, daily, monthly, digits, today)
