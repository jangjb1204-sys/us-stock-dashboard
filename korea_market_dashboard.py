"""Korea Market Signals — KOSPI / KOSDAQ stock-vs-cash allocation.

Opened from main.py with ?dashboard=korea. The rule and all numbers live in
korea_signal_engine.py; this file only fetches (cached) and draws.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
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
PMI_PATH = Path(__file__).resolve().parent / "ism_pmi.csv"     # bundled copies; the sources are read daily on top
CLI_PATH = Path(__file__).resolve().parent / "korea_cli.csv"
PMI_COLOR = "#E0A43A"
RISK_COLOR = "#E0656A"
MACRO = {
    "pmi": {"name": "미국 제조업 PMI", "mid": 50.0, "ticks": [40, 45, 50, 55, 60],
            "read": "50 위 = 미국 제조업 확장, 아래 = 위축",
            "source": "ISM Report On Business (매달 첫 영업일 발표, 보도자료에서 자동 수집)"},
    "cli": {"name": "한국 경기선행지수", "mid": 100.0, "ticks": [96, 98, 100, 102, 104],
            "read": "100 위 = 한국 경기 평균 이상, 아래 = 평균 이하 (OECD 경기선행지수)",
            "source": "OECD 경기선행지수 · 미국 연준 FRED (매달 자동 갱신)"},
}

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
RANGE_YEARS = {"3M": 0.25, "6M": 0.5, "1Y": 1, "2Y": 2, "5Y": 5, "10Y": 10}
DAILY_CHART_MAX_YEARS = 1          # up to 1Y: daily closes with the weight as background; longer: month-end chart
UP_COLOR, DOWN_COLOR = "#6EA8FF", "#FF5A5F"    # same as the stock list (blue up, red down)
RISK_RANGES = {"3M": 3, "6M": 6, "1Y": 12, "5Y": 60, "전체": None}      # months
MACRO_RANGES = {"2Y": 24, "5Y": 60, "10Y": 120, "전체": None}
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
[class*="st-key-kr_card_"] > div, [class*="st-key-kr_card_"] > div > div {{ width:100%!important; height:100%!important; }}
[class*="st-key-kr_card_"] button {{ width:100%!important; height:100%!important; min-height:100%!important; opacity:0; cursor:pointer; }}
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
.st-key-kr_range div[role="radiogroup"], [class*="st-key-kr_flow_range"] div[role="radiogroup"] {{ margin-left:auto; }}
[class*="st-key-kr_flow_range"] label[data-testid="stRadioOption"] {{ min-height:30px!important; height:30px!important; padding:0 10px!important; }}
.kr-pick {{ margin:.9rem 0 .2rem; padding:12px 0 0; border-top:1px solid rgba(242,245,248,.35); }}
.kr-pick-head {{ color:{ui.MUTED}; font-size:.75rem; margin-bottom:.45rem; }}
[class*="st-key-kr_rr_"] div[role="radiogroup"], [class*="st-key-kr_mr_"] div[role="radiogroup"] {{ margin-left:auto; }}
[class*="st-key-kr_rr_"] label[data-testid="stRadioOption"], [class*="st-key-kr_mr_"] label[data-testid="stRadioOption"] {{ min-height:28px!important; height:28px!important; padding:0 9px!important; }}
.st-key-kr_range label[data-testid="stRadioOption"] {{ min-height:30px!important; height:30px!important; padding:0 10px!important; }}
.kr-section {{ margin:2.6rem 0 .6rem; color:{ui.TEXT}; font-size:1.05rem; font-weight:650; }}
.kr-zone-foot b {{ color:{ui.TEXT}; font-weight:600; }}
.kr-bt .luck {{ display:block; margin-top:.25rem; }}
.kr-daily {{ margin:0 0 1.9rem; }}
.kr-drow {{ display:flex; justify-content:space-between; align-items:baseline; gap:14px; padding:.6rem 0; border-top:1px solid {ui.LINE}; font-size:.86rem; }}
.kr-drow .k {{ color:{ui.MUTED}; white-space:nowrap; }}
.kr-drow .v {{ text-align:right; color:rgba(255,255,255,.72); font-variant-numeric:tabular-nums; }}
.kr-drow .v b {{ color:{ui.TEXT}; font-weight:600; }}
.kr-step {{ display:flex; justify-content:space-between; align-items:baseline; gap:10px; margin:2.1rem 0 .65rem; }}
.kr-step h3 {{ margin:0; padding:0; color:{ui.TEXT}; font-size:1.02rem; font-weight:680; }}
.kr-step h3 i {{ display:inline-block; width:21px; height:21px; margin-right:7px; border-radius:50%; background:rgba(255,255,255,.1);
    color:rgba(255,255,255,.8); font-style:normal; font-size:.72rem; line-height:21px; text-align:center; vertical-align:1px; }}
.kr-step span {{ color:{ui.MUTED}; font-size:.75rem; white-space:nowrap; }}
.kr-step:first-child {{ margin-top:.4rem; }}
.kr-wcard {{ border:1px solid rgba(255,255,255,.08); border-radius:14px; padding:12px 13px 11px; background:rgba(255,255,255,.025); transition:border-color .15s ease; }}
.kr-wcard.sel {{ border-color:rgba(242,245,248,.6); background:rgba(255,255,255,.05); }}
.kr-wcard .n {{ display:flex; justify-content:space-between; color:{ui.MUTED}; font-size:.78rem; font-weight:600; }}
.kr-wcard .w {{ margin:.3rem 0 .15rem; font-size:34px; font-weight:720; letter-spacing:-.02em; line-height:1.05; font-variant-numeric:tabular-nums; color:{ui.TEXT}; }}
.kr-wcard .w small {{ margin-left:5px; font-size:.78rem; font-weight:500; letter-spacing:0; color:rgba(255,255,255,.5); }}
.kr-wcard .g {{ color:rgba(255,255,255,.66); font-size:.78rem; line-height:1.45; font-variant-numeric:tabular-nums; }}
.kr-wcard .g b {{ color:{ui.TEXT}; font-weight:640; }}
div[data-testid="stHorizontalBlock"]:has([class*="st-key-kr_card_"]) {{ flex-wrap:nowrap!important; gap:8px!important; }}
div[data-testid="stHorizontalBlock"]:has([class*="st-key-kr_card_"]) > div[data-testid="stColumn"] {{ width:50%!important; flex:1 1 0!important; min-width:0!important; }}
.kr-risk {{ margin:.55rem 0 0; padding:9px 12px; border-radius:10px; font-size:.82rem; line-height:1.5; color:rgba(255,255,255,.72); background:rgba(255,255,255,.04); }}
.kr-risk.hot {{ color:#F4B3B5; background:rgba(255,90,95,.1); }}
.kr-risk b {{ color:{ui.TEXT}; }}
.kr-tm {{ display:flex; flex-wrap:wrap; gap:3px; }}
.kr-tm > div {{ min-height:62px; min-width:0; border-radius:7px; padding:6px 7px; display:flex; flex-direction:column; justify-content:space-between; overflow:hidden; }}
.kr-tm b {{ font-size:.8rem; font-weight:700; color:#fff; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.kr-tm s {{ text-decoration:none; font-size:.68rem; color:rgba(255,255,255,.78); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.kr-tm em {{ font-style:normal; font-size:.78rem; font-weight:700; color:#fff; font-variant-numeric:tabular-nums; }}
.kr-jump > div {{ display:grid; grid-template-columns:5.2rem minmax(0,1fr) auto; align-items:center; gap:8px; padding:.55rem 0; border-bottom:1px solid {ui.LINE}; font-size:.88rem; }}
.kr-jump .r {{ color:{ui.MUTED}; font-size:.76rem; white-space:nowrap; font-variant-numeric:tabular-nums; }}
.kr-jump .r b {{ color:{ui.TEXT}; font-size:.84rem; }}
.kr-jump .nm {{ min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:{ui.TEXT}; }}
.kr-jump .nm small {{ display:block; color:{ui.MUTED}; font-size:.7rem; overflow:hidden; text-overflow:ellipsis; }}
.kr-jump .p {{ font-weight:650; font-variant-numeric:tabular-nums; text-align:right; }}
.kr-more [data-testid="stExpander"] details {{ border-radius:10px; }}
@media (max-width:640px) {{ .kr-panels {{ grid-template-columns:1fr; }} .kr-panel .weight {{ font-size:40px; }}
    .kr-drow {{ flex-direction:column; gap:3px; }} .kr-drow .v {{ text-align:left; }} }}
</style>
""")

# ── Data (cached) ──────────────────────────────────────────────────────────────
# day_key (the KST date) is part of every cache key so each new day refetches.
# Prices use live_key(): the same date outside market hours, a 10-minute bucket while KRX is open.
LIVE_MINUTES = 10


def live_key(day_key: str) -> str:
    if not engine.krx_open_now():
        return day_key
    now = datetime.now(engine.KST)
    return f"{day_key}T{now.hour:02d}{now.minute // LIVE_MINUTES}"


def live_label() -> str:
    """'10:40 기준 · 장중' while KRX is open (prices refresh every 10 minutes), else ''."""
    if not engine.krx_open_now():
        return ""
    now = datetime.now(engine.KST)
    m = now.minute // LIVE_MINUTES * LIVE_MINUTES
    return f"{now.hour:02d}:{m:02d} 기준 · 장중"
@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS, max_entries=200)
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


@st.cache_data(show_spinner=False, ttl=60 * 60 * 24)
def load_macro(kind: str, day_key: str) -> tuple[pd.Series, bool]:
    """Monthly backdrop series as (series, fetched_today). The live source is
    merged over the copy shipped in the repo; the copy alone is used when the
    source can't be reached."""
    if kind == "pmi":
        bundled = engine.parse_pmi_csv(PMI_PATH.read_text(encoding="utf-8"))
        url, parse = engine.ISM_RELEASES_URL, engine.parse_ism_releases
        headers = {"User-Agent": "Mozilla/5.0 (30s-tech-j)"}
    else:
        bundled = engine.parse_fred_csv(CLI_PATH.read_text(encoding="utf-8"))
        url, parse = engine.FRED_CSV_URL.format(engine.KOREA_CLI_ID), engine.parse_fred_csv
        headers = None          # FRED stalls on custom/browser user agents; the library default works
    try:
        resp = requests.get(url, headers=headers, timeout=12)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        live = parse(resp.text)
        if live.empty:
            return bundled, False
        return engine.merge_pmi(live, bundled), True
    except Exception:
        return bundled, False


kr_list_component = components.declare_component(
    "kr_list", path=str(Path(__file__).resolve().parent / "kr_list_component"))
kr_flow_component = components.declare_component(
    "kr_flow", path=str(Path(__file__).resolve().parent / "kr_flow_component"))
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


@st.cache_data(show_spinner=False, ttl=60 * 60 * 6)
def load_prev_top100(day: str) -> pd.DataFrame:
    """The scan from the trading day before `day` (YYYY-MM-DD), for rank changes.
    Dated files are kept in the kr-scans branch; walk back over weekends/holidays."""
    when = pd.Timestamp(day)
    for back in range(1, 8):
        d = when - pd.Timedelta(days=back)
        if d.weekday() >= 5:
            continue
        try:
            resp = requests.get(f"{SCAN_BASE}kr_top100_{d:%Y%m%d}.csv",
                                headers={"User-Agent": "30s-tech-j-streamlit"}, timeout=12)
            if resp.status_code != 200:
                continue
            resp.encoding = "utf-8"
            return pd.read_csv(StringIO(resp.text), dtype={"code": str})
        except Exception:
            continue
    return pd.DataFrame()


@st.cache_data(show_spinner=False, ttl=60 * LIVE_MINUTES)
def load_live_top(bucket: str) -> pd.DataFrame:
    """Today's top-100 by trading value straight from Naver (market hours only)."""
    try:
        return engine.live_top(100)
    except Exception:
        return pd.DataFrame()


def merge_scan(live: pd.DataFrame, scan: pd.DataFrame) -> pd.DataFrame:
    """Live ranking with the scan's theme and signals for the names the scan has."""
    if scan.empty:
        return live
    keep = [c for c in ("code", "theme", "weight", "next_weight", "status") if c in scan]
    return live.merge(scan[keep].drop_duplicates("code"), on="code", how="left")


@st.cache_data(show_spinner=False, ttl=CACHE_TTL_SECONDS)
def load_risk(key: str, day_key: str) -> dict | None:
    try:
        risk = engine.swing_risk(load_daily(key, day_key))
    except Exception:
        return None
    if risk:
        risk = {k: v for k, v in risk.items() if k != "series"}
    return risk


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


def build_price_chart(monthly: pd.DataFrame, daily: pd.DataFrame, status: engine.IndexStatus,
                      months: int = 6, digits: int = 2) -> go.Figure:
    """Phone chart for short ranges: daily closes, each month's stock weight as
    the background, month-end closes as dots (the only points the rule judges),
    this month's two lines with their prices, and today's close."""
    start = status.last_date - pd.DateOffset(months=months)
    data = daily[daily["Date"] >= start]
    yfmt = f"%{{y:,.{digits}f}}"
    fig = go.Figure()
    cur = status.last_date.to_period("M")
    month_end = (status.last_date + pd.offsets.MonthEnd(0)).normalize()
    for row in monthly.itertuples():
        applies = row.Month + 1                      # decided at this month-end, held next month
        if applies > cur or applies.to_timestamp(how="end") < start:
            continue
        a = max(applies.to_timestamp(how="start"), start)
        b = min(applies.to_timestamp(how="end").normalize(), month_end)
        fig.add_vrect(x0=a, x1=b, fillcolor=SIGNAL_COLOR[row.Signal], opacity=0.16, line_width=0, layer="below")
        if (b - a).days < 14 * months / 6:          # too narrow to label without overlapping its neighbour
            continue
        fig.add_annotation(x=a + (b - a) / 2, y=1, yref="paper", yanchor="top", showarrow=False,
                           text=weight_text(engine.SIGNAL_WEIGHT[row.Signal]),
                           font={"size": 10, "color": "rgba(255,255,255,0.62)"})
    fig.add_trace(go.Scatter(x=data["Date"], y=data["Close"], mode="lines", line={"color": CLOSE_COLOR, "width": 1.6},
                             hovertemplate="%{x|%m/%d} " + yfmt + "<extra></extra>", showlegend=False))
    ends = monthly[pd.to_datetime(monthly["Date"]) >= start]
    fig.add_trace(go.Scatter(x=ends["Date"], y=ends["Close"], mode="markers",
                             marker={"size": 7, "color": CLOSE_COLOR, "line": {"width": 2, "color": ui.PLOT_BG}},
                             hovertemplate="월말 종가 %{x|%m/%d} " + yfmt + "<extra></extra>", showlegend=False))
    seg0 = cur.to_timestamp(how="start")
    for level, color, name in ((status.green_above, LINE_FULL, "100%"), (status.red_below, LINE_NONE, "50%")):
        fig.add_trace(go.Scatter(x=[seg0, month_end], y=[level, level], mode="lines", line={"color": color, "width": 2},
                                 hovertemplate=f"이달 말 {name} 선 {level:,.{digits}f}<extra></extra>", showlegend=False))
        # 100% label above its line, 50% label below its line, so close lines never print on top of each other
        fig.add_annotation(x=month_end, y=level, xanchor="right", yanchor="bottom" if name == "100%" else "top",
                           yshift=1 if name == "100%" else -1, showarrow=False,
                           text=f"{name} 선 {level:,.0f}", font={"size": 10, "color": color},
                           bgcolor="rgba(5,7,11,0.75)", borderpad=1)
    fig.add_trace(go.Scatter(x=[status.last_date], y=[status.last_close], mode="markers",
                             marker={"size": 10, "color": PMI_COLOR, "line": {"width": 2, "color": ui.PLOT_BG}},
                             hovertemplate="오늘 " + yfmt + "<extra></extra>", showlegend=False))
    _style(fig, 290)
    fig.update_layout(margin={"l": 4, "r": 4, "t": 22, "b": 22}, showlegend=False)
    fig.update_xaxes(showgrid=False, tickformat="%-m월", dtick="M1" if months <= 6 else "M2",
                     range=[start, month_end + pd.Timedelta(days=2)])
    lo = min(float(data["Close"].min()), status.red_below, status.green_above)
    hi = max(float(data["Close"].max()), status.red_below, status.green_above)
    fig.update_yaxes(side="right", tickformat=",.0f", nticks=5, range=[lo * 0.97, hi * 1.04])
    return fig


def build_stack_chart(monthly: pd.DataFrame, daily: pd.DataFrame, status: engine.IndexStatus, months: int = 6,
                      digits: int = 2, pmi: pd.Series | None = None) -> go.Figure:
    """Price and the helper readings on one shared date axis, read top to bottom:
    daily close with each month's weight as background (and this month's two
    lines), the swing (x usual), the 60-day disparity, and for indexes the US PMI."""
    start = status.last_date - pd.DateOffset(months=months)
    data = daily[daily["Date"] >= start]
    month_end = (status.last_date + pd.offsets.MonthEnd(0)).normalize()
    show_pmi = pmi is not None and not pmi.empty and months >= 12
    rows = 4 if show_pmi else 3
    heights = [0.5, 0.17, 0.17, 0.16] if show_pmi else [0.56, 0.22, 0.22]
    fig = make_subplots(rows=rows, cols=1, shared_xaxes=True, row_heights=heights, vertical_spacing=0.035)
    yfmt = f"%{{y:,.{digits}f}}"

    # 1) price, weight background, month-end dots, this month's lines, today
    cur = status.last_date.to_period("M")
    held = pd.DataFrame({"Month": monthly["Month"] + 1, "Signal": monthly["Signal"]})   # weight in force that month
    held = held[(held["Month"] <= cur) & (held["Month"].dt.to_timestamp(how="end") >= start)]
    for run in signal_runs(held):            # one band per run of equal months: few shapes even over 10 years
        fig.add_vrect(x0=max(run["start"], start), x1=min(run["end"], month_end), fillcolor=SIGNAL_COLOR[run["sig"]],
                      opacity=0.16, line_width=0, layer="below", row="all", col=1, exclude_empty_subplots=False)
    for row in held.itertuples():
        a = max(row.Month.to_timestamp(how="start"), start)
        b = min(row.Month.to_timestamp(how="end").normalize(), month_end)
        if months <= 6 and (b - a).days >= 14:
            fig.add_annotation(x=a + (b - a) / 2, y=1, xref="x", yref="y domain", yanchor="top", showarrow=False,
                               text=weight_text(engine.SIGNAL_WEIGHT[row.Signal]),
                               font={"size": 10, "color": "rgba(255,255,255,0.62)"})
    fig.add_trace(go.Scatter(x=data["Date"], y=data["Close"], mode="lines", line={"color": CLOSE_COLOR, "width": 1.5},
                             hovertemplate="종가 " + yfmt + "<extra></extra>", showlegend=False), row=1, col=1)
    if months <= 12:
        ends = monthly[pd.to_datetime(monthly["Date"]) >= start]
        fig.add_trace(go.Scatter(x=ends["Date"], y=ends["Close"], mode="markers",
                                 marker={"size": 7, "color": CLOSE_COLOR, "line": {"width": 2, "color": ui.PLOT_BG}},
                                 hoverinfo="skip", showlegend=False), row=1, col=1)
    seg0 = cur.to_timestamp(how="start")
    for level, color, name in ((status.green_above, LINE_FULL, "100%"), (status.red_below, LINE_NONE, "50%")):
        fig.add_trace(go.Scatter(x=[seg0, month_end], y=[level, level], mode="lines", line={"color": color, "width": 2},
                                 hovertemplate=f"이달 말 {name} 선 {level:,.{digits}f}<extra></extra>", showlegend=False),
                      row=1, col=1)
        fig.add_annotation(x=month_end, y=level, xref="x", yref="y", xanchor="right",
                           yanchor="bottom" if name == "100%" else "top", yshift=1 if name == "100%" else -1,
                           showarrow=False, text=f"{name} 선 {level:,.0f}", font={"size": 10, "color": color},
                           bgcolor="rgba(5,7,11,0.75)", borderpad=1)
    fig.add_trace(go.Scatter(x=[status.last_date], y=[status.last_close], mode="markers",
                             marker={"size": 9, "color": PMI_COLOR, "line": {"width": 2, "color": ui.PLOT_BG}},
                             hoverinfo="skip", showlegend=False), row=1, col=1)
    lo = min(float(data["Close"].min()), status.red_below, status.green_above)
    hi = max(float(data["Close"].max()), status.red_below, status.green_above)
    log = months > 24
    fig.update_yaxes(type="log" if log else "linear", tickformat=",.0f", nticks=5, side="right", row=1, col=1,
                     **({} if log else {"range": [lo * 0.97, hi * 1.04]}))

    # 2) swing: last-20-day volatility in multiples of the usual
    ratio = engine.swing_ratio(daily)
    swing = pd.DataFrame({"Date": daily["Date"].reset_index(drop=True), "r": ratio})
    swing = swing[swing["Date"] >= start].dropna()
    fig.add_trace(go.Scatter(x=swing["Date"], y=swing["r"], mode="lines", line={"color": PMI_COLOR, "width": 1.2},
                             hovertemplate="흔들림 %{y:.1f}배<extra></extra>", showlegend=False), row=2, col=1)
    fig.add_trace(go.Scatter(x=swing["Date"], y=swing["r"].where(swing["r"] >= engine.RISK_HIGH), mode="lines",
                             line={"color": RISK_COLOR, "width": 1.6}, hoverinfo="skip", showlegend=False,
                             connectgaps=False), row=2, col=1)
    fig.add_hline(y=1, line={"color": "rgba(255,255,255,0.3)", "width": 1, "dash": "dot"}, row=2, col=1)
    fig.add_hline(y=engine.RISK_HIGH, line={"color": "rgba(224,101,106,0.6)", "width": 1, "dash": "dash"}, row=2, col=1)
    top = max(3.0, float(swing["r"].max()) * 1.08) if not swing.empty else 3.0
    fig.update_yaxes(range=[0, top], tickvals=[1, 2, 4], ticktext=["1배", "2배", "4배"],
                     side="right", row=2, col=1)

    # 3) 60-day disparity, overheated days as dots
    disp = engine.add_disparity(daily)
    disp = disp[disp["Date"] >= start]
    hot = disp[disp["Disparity"] >= engine.DEV_THRESHOLD]
    fig.add_trace(go.Scatter(x=disp["Date"], y=disp["Disparity"], mode="lines",
                             line={"color": "rgba(242,245,248,0.62)", "width": 1.2},
                             hovertemplate="이격도 %{y:.1f}<extra></extra>", showlegend=False), row=3, col=1)
    fig.add_trace(go.Scatter(x=hot["Date"], y=hot["Disparity"], mode="markers", marker={"size": 4, "color": MA5_COLOR},
                             hoverinfo="skip", showlegend=False), row=3, col=1)
    fig.add_hline(y=100, line={"color": "rgba(255,255,255,0.18)", "width": 1}, row=3, col=1)
    fig.add_hline(y=engine.DEV_THRESHOLD, line={"color": "rgba(255,255,255,0.5)", "width": 1, "dash": "dash"}, row=3, col=1)
    fig.update_yaxes(tickvals=[80, 100, engine.DEV_THRESHOLD], side="right", row=3, col=1)

    # 4) US PMI (monthly), indexes only, 1 year and longer
    if show_pmi:
        p = pmi[(pmi.index >= start.to_period("M")) & (pmi.index <= cur)]
        x = p.index.to_timestamp(how="end").normalize()
        fig.add_trace(go.Scatter(x=x, y=p.to_numpy(), mode="lines+markers" if months <= 60 else "lines",
                                 marker={"size": 4}, line={"color": "#8FB8F0", "width": 1.4},
                                 hovertemplate="미국 PMI %{y:.1f}<extra></extra>", showlegend=False), row=4, col=1)
        fig.add_hline(y=50, line={"color": "rgba(143,184,240,0.5)", "width": 1, "dash": "dash"}, row=4, col=1)
        fig.update_yaxes(tickvals=[45, 50, 55, 60], side="right", row=4, col=1)

    panel_label(fig, 2, f"흔들림 <b>{float(ratio.iloc[-1]):.1f}배</b> · 2배↑ 빨강" if pd.notna(ratio.iloc[-1]) else "흔들림")
    disp_now = f"{status.disparity:.0f}" if status.disparity is not None else "—"
    panel_label(fig, 3, f"이격도 <b>{disp_now}</b> · {engine.DEV_THRESHOLD:.0f} 과열")
    if show_pmi:
        panel_label(fig, 4, f"미국 PMI <b>{float(pmi.iloc[-1]):.1f}</b> · 50 기준")
    _style(fig, 470 if show_pmi else 420)
    fig.update_layout(margin={"l": 4, "r": 4, "t": 18, "b": 22}, showlegend=False, hovermode="x")
    short = months <= 12
    fig.update_xaxes(showgrid=False, tickformat="%-m월" if short else "%y.%m", nticks=6,
                     range=[start, month_end + pd.Timedelta(days=2)])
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
        <div class="weight">{weight_text(status.final_weight)}<small>주식 · CD금리 {weight_text(cash)}</small></div>
        <div class="meta">{meta}</div>
      </div>
    """


def step_head(num: int | None, title: str, note: str = "") -> str:
    badge = f"<i>{num}</i>" if num else ""
    return f"<div class='kr-step'><h3>{badge}{escape(title)}</h3><span>{note}</span></div>"


def next_step_text(status: engine.IndexStatus) -> str:
    """How far today's close is from the line that would change the month-end weight."""
    close, red, green = status.last_close, status.red_below, status.green_above
    up = lambda line: fmt_pct((line / close - 1) * 100)
    if close < red:
        return f"50%까지 <b>{up(red)}</b>"
    if close < green:
        return f"100%까지 <b>{up(green)}</b> · 0%까지 {up(red)}"
    return f"50%로 내려가는 선까지 <b>{up(green)}</b>"


def idle_text(weight: float) -> str:
    """Where the money not in stocks goes: a CD/KOFR rate ETF, not idle cash."""
    if weight <= 0:
        return "주식 · 나머지 CD금리"
    if weight < 1:
        return f"주식 · {weight_text(1 - weight)} CD금리"
    return "주식"


def weather_card(status: engine.IndexStatus, selected: bool, tag: str = "", anchor: bool = False) -> str:
    nxt = month_label(status.confirmed_month + 1)
    live = month_label(status.last_date.to_period("M") + 1)
    heat = " · <b>과열</b>" if status.overlay_active else ""
    proj = ""
    if not status.just_confirmed:
        proj = f"{live} 예상 {weight_text(engine.SIGNAL_WEIGHT[status.live_signal])} · "
    cap = ""
    if status.uncapped_weight is not None and status.final_weight < status.uncapped_weight:
        cap = (f"<br>{escape(josa(status.market_label or '지수', '이', '가'))} {weight_text(status.market_weight)}라 이 종목도 "
               f"{weight_text(status.final_weight)} (자체 신호 {weight_text(status.uncapped_weight)})")
    name = escape(status.label) + (f" · {escape(tag)}" if tag else "")
    return (f"<div class='kr-wcard{' sel' if selected else ''}'{' id=\'kr-detail\'' if anchor else ''}>"
            f"<div class='n'><span>{name}</span><span>{nxt} 비중</span></div>"
            f"<div class='w'>{weight_text(status.final_weight)}<small>{idle_text(status.final_weight)}</small></div>"
            f"<div class='g'>{proj}{next_step_text(status)}{heat}{cap}</div></div>")


def risk_line(risks: dict) -> str:
    """One line for both indexes' swing; the evidence number comes from KOSPI's own history."""
    known = {k: r for k, r in risks.items() if r}
    if not known:
        return ""
    one_year = lambda r: f" (최근 1년 대비 {r['ratio_1y']:.1f}배)" if r.get("ratio_1y") else ""
    parts = " · ".join(f"{engine.INDEXES[k]['label']} <b>{r['ratio']:.1f}배</b>{one_year(r)}" for k, r in known.items())
    worst = max(r["ratio"] for r in known.values())
    if worst < 1.3:
        return f"<div class='kr-risk'>흔들림 평소 수준 · {parts}</div>"
    ref = known.get("KOSPI") or next(iter(known.values()))
    fact = ""
    if worst >= engine.RISK_HIGH and ref.get("hot_drop") is not None:
        fact = (f"<br>과거 2배 넘게 흔들릴 때 {ref['hot_drop']:.0f}%가 3개월 안에 10% 넘게 더 빠짐 "
                f"(평소 {ref['base_drop']:.0f}%) · 꼭 떨어진다는 뜻은 아님")
    tone = " hot" if worst >= engine.RISK_HIGH else ""
    calm_year = all((r.get("ratio_1y") or 9) < 1.3 for r in known.values()) and worst >= 1.3
    why = "<br>지난 1년 내내 이만큼 흔들렸다는 뜻 · 갑자기 커진 것은 아님" if calm_year else ""
    return f"<div class='kr-risk{tone}'>⚠ 흔들림 장기 평소 대비 {parts}{fact}{why}</div>"


def stock_risk_line(risk: dict | None) -> str:
    if not risk:
        return ""
    if risk["ratio"] < 1.3:
        return f"<div class='kr-risk'>흔들림 평소 수준 · 평소의 {risk['ratio']:.1f}배</div>"
    fact = ""
    if risk["ratio"] >= engine.RISK_HIGH and risk.get("hot_drop") is not None and risk["hot_days"] >= 20:
        fact = (f" · 과거 이럴 때 {risk['hot_drop']:.0f}%가 3개월 안에 10%↓ (평소 {risk['base_drop']:.0f}%)")
    tone = " hot" if risk["ratio"] >= engine.RISK_HIGH else ""
    year = f" · 최근 1년 대비 {risk['ratio_1y']:.1f}배" if risk.get("ratio_1y") else ""
    return f"<div class='kr-risk{tone}'>⚠ 흔들림 장기 평소의 <b>{risk['ratio']:.1f}배</b>{year}{fact}</div>"


def theme_summary(data: pd.DataFrame, sectors: dict | None = None, top: int = 8) -> pd.DataFrame:
    """Today's top-100 by trading value grouped by theme (KRX sector when the
    scan has none): total value, average change, count, the biggest name."""
    if data.empty:
        return pd.DataFrame(columns=["theme", "value", "chg", "n", "lead"])
    frame = data.copy()
    theme = frame["theme"] if "theme" in frame else pd.Series("", index=frame.index)
    theme = theme.where(theme.astype(str).str.strip().ne("") & theme.notna(), None)
    fallback = frame["code"].astype(str).map(sectors or {})
    frame["_t"] = theme.fillna(fallback).replace("", None)
    frame = frame.dropna(subset=["_t", "value_mil"]).sort_values("value_mil", ascending=False)
    out = (frame.groupby("_t", sort=False)
           .agg(value=("value_mil", "sum"), chg=("change_pct", "mean"), n=("name", "count"), lead=("name", "first"))
           .sort_values("value", ascending=False).head(top).reset_index().rename(columns={"_t": "theme"}))
    return out


def flow_row(r) -> dict:
    """One tappable name for the flow component."""
    ok = getattr(r, "status", "ok") == "ok"
    w = getattr(r, "weight", None)
    n = getattr(r, "next_weight", None)
    theme = getattr(r, "theme", "")
    theme = theme if isinstance(theme, str) and theme.lower() != "nan" else ""
    chg = float(r.change_pct) if pd.notna(r.change_pct) else 0.0
    return {"code": str(r.code), "name": str(r.name), "market": str(getattr(r, "market", "") or ""),
            "chg": round(chg, 2), "rank": int(r.rank), "sub": " · ".join(x for x in (theme, f"거래대금 {fmt_value_mil(r.value_mil)}") if x),
            "w": weight_text(float(w)) if ok and pd.notna(w) else "",
            "theme": theme, "value": fmt_value_mil(r.value_mil),
            "n": weight_text(float(n)) if ok and pd.notna(n) else ""}


def theme_payload(data: pd.DataFrame, sectors: dict | None = None, top: int = 8) -> list[dict]:
    """Theme tiles with the names inside each, biggest trading value first."""
    themes = theme_summary(data, sectors, top)
    if themes.empty:
        return []
    frame = data.copy()
    theme = frame["theme"] if "theme" in frame else pd.Series("", index=frame.index)
    theme = theme.where(theme.astype(str).str.strip().ne("") & theme.notna(), None)
    frame["_t"] = theme.fillna(frame["code"].astype(str).map(sectors or {})).replace("", None)
    out = []
    for t in themes.itertuples():
        members = frame[frame["_t"] == t.theme].sort_values("value_mil", ascending=False)
        out.append({"theme": str(t.theme), "value": float(t.value), "chg": round(float(t.chg), 2), "n": int(t.n),
                    "lead": str(t.lead), "rows": [flow_row(r) for r in members.itertuples()]})
    return out


def theme_map_html(themes: pd.DataFrame) -> str:
    """Tiles sized by trading value, shaded by average change (blue up, red down)."""
    if themes.empty:
        return ""
    total = float(themes["value"].sum()) or 1.0

    def shade(chg: float) -> str:
        a = 0.22 + 0.6 * min(abs(chg) / 12, 1)
        rgb = "110,168,255" if chg >= 0 else "255,90,95"
        return f"rgba({rgb},{a:.2f})"

    tiles = []
    for r in themes.itertuples():
        share = float(r.value) / total * 100
        more = f" 외 {int(r.n) - 1}" if r.n > 1 else ""
        tiles.append(f"<div style='flex:{share:.1f} 1 {max(share * 2.4, 23):.0f}%;background:{shade(r.chg)}'>"
                     f"<b>{escape(str(r.theme))}</b><s>{escape(str(r.lead))}{more}</s><em>{r.chg:+.1f}%</em></div>")
    return f"<div class='kr-tm'>{''.join(tiles)}</div>"


def rank_jumps(today: pd.DataFrame, prev: pd.DataFrame, top: int = 5, min_jump: int = 15) -> pd.DataFrame:
    """Names that climbed the trading-value ranking the most since the previous scan."""
    if today.empty or prev.empty:
        return pd.DataFrame()
    frame = today.copy()
    frame["prev"] = frame["code"].astype(str).map(dict(zip(prev["code"].astype(str), prev["rank"])))
    frame = frame.dropna(subset=["prev"])
    frame["jump"] = frame["prev"] - frame["rank"]
    return frame[frame["jump"] >= min_jump].sort_values(["jump", "rank"], ascending=[False, True]).head(top)


def jumps_html(jumps: pd.DataFrame) -> str:
    rows = []
    for r in jumps.itertuples():
        theme = getattr(r, "theme", "")
        theme = theme if isinstance(theme, str) and theme.lower() != "nan" else ""
        chg = float(r.change_pct) if pd.notna(r.change_pct) else 0.0
        color = UP_COLOR if chg > 0 else (DOWN_COLOR if chg < 0 else ui.TEXT)
        rows.append(f"<div><span class='r'>{int(r.prev)}→<b>{int(r.rank)}위</b></span>"
                    f"<span class='nm'>{escape(str(r.name))}<small>{escape(theme)} · {fmt_value_mil(r.value_mil)}</small></span>"
                    f"<span class='p' style='color:{color}'>{chg:+.1f}%</span></div>")
    return f"<div class='kr-jump'>{''.join(rows)}</div>"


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


def last_months(frame: pd.DataFrame, col: str, months: int | None) -> pd.DataFrame:
    """Rows within the last `months` months of the frame (all rows when None)."""
    if not months or frame.empty:
        return frame
    end = pd.Timestamp(frame[col].iloc[-1])
    return frame[pd.to_datetime(frame[col]) > end - pd.DateOffset(months=months)]


def build_risk_chart(series: pd.DataFrame, months: int | None = None) -> go.Figure:
    """Swing ratio over the chosen period; above 2x is drawn red."""
    data = last_months(series.dropna(), "Date", months)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=data["Date"], y=data["ratio"], mode="lines", line={"color": PMI_COLOR, "width": 1.1},
                             hovertemplate="%{x|%Y.%m.%d} 평소의 %{y:.1f}배<extra></extra>", showlegend=False))
    hot = data["ratio"].where(data["ratio"] >= engine.RISK_HIGH)
    fig.add_trace(go.Scatter(x=data["Date"], y=hot, mode="lines", line={"color": RISK_COLOR, "width": 1.6},
                             hoverinfo="skip", showlegend=False, connectgaps=False))
    fig.add_hline(y=1, line={"color": "rgba(255,255,255,0.3)", "width": 1, "dash": "dot"})
    fig.add_hline(y=engine.RISK_HIGH, line={"color": "rgba(224,101,106,0.65)", "width": 1, "dash": "dash"})
    last = data.iloc[-1]
    fig.add_trace(go.Scatter(x=[last["Date"]], y=[last["ratio"]], mode="markers", marker={"color": RISK_COLOR, "size": 8},
                             hoverinfo="skip", showlegend=False))
    _style(fig, 170)
    fig.update_layout(margin={"l": 6, "r": 6, "t": 8, "b": 22})
    short = months is not None and months <= 12
    fig.update_xaxes(showgrid=False, tickformat="%y.%m" if short else "%Y", nticks=6)
    top = max(4.0, float(data["ratio"].max()) * 1.05)
    fig.update_yaxes(range=[0, top], tickvals=[1, 2, 3, 4], ticktext=["1배", "2배", "3배", "4배"], tickfont={"size": 10})
    return fig


def render_risk(daily: pd.DataFrame, status: engine.IndexStatus, is_stock: bool) -> None:
    """Volatility warning: the only daily reading that told something on KOSPI's own
    history. Reference only; the weight is unchanged."""
    risk = engine.swing_risk(daily)
    if not risk:
        return
    ratio, what = risk["ratio"], ("주가" if is_stock else "지수")
    level = "평소 수준" if ratio < 1.3 else ("평소보다 큼" if ratio < engine.RISK_HIGH else "매우 큼")
    tone = "warn" if ratio >= engine.RISK_HIGH else ""
    year = f" · 최근 1년 대비 {risk['ratio_1y']:.1f}배" if risk.get("ratio_1y") else ""
    head = (f"<b>흔들림 {level}</b> · 장기 평소의 <b>{ratio:.1f}배</b>{year} "
            f"(최근 20일 하루 평균 ±{risk['day_now']:.1f}% · 장기 평소 ±{risk['day_usual']:.1f}%)")
    fact = ""
    if risk["hot_days"] >= 20 and risk["hot_drop"] is not None:
        fact = (f"과거 이 {what}가 평소의 2배 넘게 흔들린 날({risk['hot_days']:,}일) 중 "
                f"<b>{risk['hot_drop']:.0f}%</b>는 3개월 안에 10% 넘게 더 빠졌습니다 "
                f"(아무 날이나 {risk['base_drop']:.0f}%). 3개월 뒤 평균 등락은 {fmt_pct(risk['hot_avg'], 0)}로, "
                f"크게 출렁이는 시기라는 뜻이지 꼭 떨어진다는 뜻은 아닙니다.")
    md(f"""
        <div class="kr-daily">
          <div class="kr-zone-head"><span>위험 경고 · 비중은 바꾸지 않음</span><span>{ui.kdate(daily['Date'].iloc[-1])} 종가</span></div>
          <div class="tj-note {tone}" style="margin:.35rem 0 .45rem">{head}</div>
          <div class="tj-caption">{fact}</div>
        </div>
    """)
    span = st.radio("흔들림 기간", list(RISK_RANGES), index=2, horizontal=True, key=f"kr_rr_{status.key}",
                    label_visibility="collapsed")
    st.plotly_chart(build_risk_chart(risk["series"], RISK_RANGES[span]), use_container_width=True, config=PLOT_CONFIG,
                    key=f"kr_risk_{status.key}")
    md(f"<div class='tj-caption' style='margin:-.3rem 0 1.6rem'>노란선 = 그날의 흔들림 (평소 = 1배) · 빨강 = 2배 이상 · "
       f"{risk['start']:%Y}년부터 이 {what}의 일봉 · 그날까지 데이터로만 계산</div>")


def build_pmi_chart(frame: pd.DataFrame, label: str, kind: str = "pmi", months: int | None = None) -> go.Figure:
    """Index 1-year change (left) and the backdrop series (right), monthly."""
    cfg = MACRO[kind]
    if months:
        frame = frame.iloc[-months:]
    marks = "lines+markers" if months and months <= 60 else "lines"
    x = frame["Month"].dt.to_timestamp(how="end").dt.normalize()
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Scatter(x=x, y=frame["yoy"], name=f"{label} 1년 등락률", mode=marks, marker={"size": 4},
                             line={"color": MA5_COLOR, "width": 1.8},
                             hovertemplate=f"{label} 1년 %{{y:+.0f}}%<extra></extra>"), secondary_y=False)
    fig.add_trace(go.Scatter(x=x, y=frame["pmi"], name=cfg["name"], mode=marks, marker={"size": 4}, connectgaps=False,
                             line={"color": PMI_COLOR, "width": 1.8},
                             hovertemplate=cfg["name"] + " %{y:.1f}<extra></extra>"), secondary_y=True)
    fig.add_hline(y=0, line={"color": "rgba(76,141,240,0.35)", "width": 1}, secondary_y=False)
    fig.add_hline(y=cfg["mid"], line={"color": "rgba(224,164,58,0.55)", "width": 1, "dash": "dash"}, secondary_y=True)
    _style(fig, 300)
    fig.update_layout(margin={"l": 6, "r": 6, "t": 34, "b": 22})
    fig.update_xaxes(showgrid=False, tickformat="%y.%m" if months and months <= 24 else "%Y", nticks=6)
    # Line the two centres up (index 0% = PMI 50) so a turn in one sits next to a turn in the other.
    left = float(frame["yoy"].abs().max()) * 1.08 or 1.0
    mid = cfg["mid"]
    right = float((frame["pmi"] - mid).abs().max()) * 1.08 or 1.0
    step = 100 if left > 150 else (50 if left > 70 else 25)
    ticks = list(range(-int(left // step) * step, int(left) + 1, step))
    fig.update_yaxes(range=[-left, left], tickvals=ticks, ticktext=[f"{v:+d}%" if v else "0%" for v in ticks],
                     secondary_y=False, tickfont={"color": "rgba(76,141,240,0.85)", "size": 10})
    fig.update_yaxes(range=[mid - right, mid + right], tickvals=cfg["ticks"], showgrid=False,
                     secondary_y=True, tickfont={"color": "rgba(224,164,58,0.9)", "size": 10})
    return fig


def josa(word: str, with_final: str, without_final: str) -> str:
    """Korean particle after a word: 코스피가 / 코스닥이, 코스피와 / 코스닥과."""
    last = word[-1] if word else ""
    has_final = "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 != 0
    return word + (with_final if has_final else without_final)


def render_pmi(status: engine.IndexStatus, daily: pd.DataFrame, day_key: str, head: bool = True) -> None:
    """Business-cycle backdrop for an index. Reference only: never changes the weight."""
    if head:
        md("<div class='kr-section'>경기 배경 · 참고용</div>")
    kind = st.radio("경기 지표", list(MACRO), format_func=lambda k: MACRO[k]["name"], horizontal=True,
                    key=f"kr_macro_{status.key}", label_visibility="collapsed")
    cfg = MACRO[kind]
    try:
        series, live = load_macro(kind, day_key)
        frame = engine.index_vs_pmi(daily, series)
    except Exception:
        md("<div class='tj-caption'>경기 지표를 불러오지 못했습니다.</div>")
        return
    if frame["pmi"].notna().sum() < 36:
        return
    label, name = status.label, cfg["name"]
    lag = engine.lead_lag(frame)
    latest = frame.dropna(subset=["pmi"]).iloc[-1]
    lead = ""
    if lag and lag[0] > 0:
        lead = (f"{josa(label, '이', '가')} {name}보다 <b>약 {lag[0]}개월 먼저</b> 움직였습니다 "
                f"(같이 움직이는 정도 {lag[1]:.2f}). 지표가 나빠졌다고 나올 땐 주가가 이미 빠진 뒤인 경우가 많습니다.")
    elif lag and lag[0] < 0:
        lead = (f"{name}가 {label}보다 약 {-lag[0]}개월 먼저 움직였습니다 (같이 움직이는 정도 {lag[1]:.2f}).")
    elif lag:
        lead = (f"{josa(label, '과', '와')} {name}가 <b>거의 같은 시기</b>에 움직였습니다 "
                f"(같이 움직이는 정도 {lag[1]:.2f}). 미리 알려 주는 신호는 아닙니다.")
    md(f"<div class='tj-caption' style='margin:-.1rem 0 .3rem'>{cfg['read']} · "
       f"최근 {latest['Month'].year}년 {latest['Month'].month}월 <b>{latest['pmi']:.1f}</b> · 그달 {label} 1년 등락 {fmt_pct(latest['yoy'], 0)}"
       f"<br>{lead}<br>두 선의 기준(0% · {cfg['mid']:g})을 같은 높이에 맞춰 그렸습니다.</div>")
    span = st.radio("경기 기간", list(MACRO_RANGES), index=3, horizontal=True, key=f"kr_mr_{status.key}",
                    label_visibility="collapsed")
    st.plotly_chart(build_pmi_chart(frame, label, kind, MACRO_RANGES[span]), use_container_width=True, config=PLOT_CONFIG,
                    key=f"kr_pmi_{status.key}_{kind}")
    stale = "오늘 자동 갱신" if live else "원본 연결 실패 · 저장본 표시"
    md("<div class='tj-caption' style='margin-top:-.2rem'>비중 규칙에는 쓰지 않음: 2005~2026 검증에서 PMI를 규칙에 더하면 "
       "(50 미만 회피·역발상·하락 시 감축 모두) 코스피·코스닥 성과가 좋아지지 않았습니다 · "
       f"자료: {cfg['source']} · {stale}</div>")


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
            성과가 부풀려짐 · Zakamulin 2018). 거래비용 지수·ETF 0.1%, 개별 종목 0.3%. 배당 미포함.<br>
            판단하는 날이 하루만 달라도 결과가 크게 바뀝니다. 그래서 '월말' 대신 21거래일 단위로 판단일을 21가지로 바꿔 돌린
            범위를 함께 표시합니다(Hoffstein·Faber·Braun, Rebalance Timing Luck). 대표 수치가 범위 위쪽이면 판단일 운이 섞인 것입니다.
            추세 규칙은 대체로 <b>수익보다 낙폭을 줄이는 도구</b>입니다(Faber 2007 · Zakamulin 2018).<br><br>
            <b>쉬는 돈 · CD금리 ETF</b><br>
            주식 비중이 100%가 아닐 때 나머지는 현금으로 두지 않고 CD금리·KOFR형 ETF에 둡니다
            (예: TIGER CD금리투자KIS 357870, KODEX KOFR금리액티브 423160 · 매일 이자가 쌓이고 가격 변동이 거의 없음).
            코스피 2005~2026, 한국 3개월 금리(FRED)로 검증: 이 규칙 연 8.0% → 8.8%, 최대 손실 -39% → -37%.
            규칙이 주식을 덜 들고 있던 날이 전체의 48%라 그 기간 이자만큼 늘어난 것입니다.<br><br>
            <b>위험 경고 · 흔들림 (비중은 바꾸지 않음)</b><br>
            최근 20일 하루 등락폭 ÷ 평소(그날까지의 1년 단위 흔들림 중간값). 코스피 2004~2026에서 평소의 2배 넘게 흔들린 날은
            45%가 3개월 안에 10% 넘게 더 빠졌습니다(아무 날 20%). 다만 하락장 몇 번(2008·2020·2024·2026)의 기록이라 참고용입니다.<br>
            같은 방식으로 확인한 추세(105·210일선, 24% 대 20%)와 1·3·6·12개월 수익률(22% 대 20%)은 차이가 거의 없어 표시하지 않습니다.
            월말 판정을 매일 판정으로 바꾸는 것도 시험했지만 코스피는 여유폭에 따라 결과가 흔들렸고 코스닥은 나빠져, 월말 판정을 유지합니다.<br><br>
            <b>경기 배경 (참고용)</b><br>
            미국 ISM 제조업 PMI와 한국 OECD 경기선행지수를 지수 1년 등락률과 함께 표시합니다. 코스피는 PMI보다 약 3개월 먼저,
            한국 경기선행지수와는 거의 같은 시기에 움직였습니다. 규칙에 더해도 성과가 좋아지지 않아 비중에는 쓰지 않습니다.<br><br>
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


def etf_kind_label(r) -> str:
    """Own-price ETFs: Korean ones carry the index filter (mkt_label), overseas ones don't."""
    kind = getattr(r, "kind", "")
    if kind == "own":
        mkt = getattr(r, "mkt_label", None)
        return "국내 섹터" if isinstance(mkt, str) and mkt else "섹터·해외"
    return ETF_KIND_LABEL.get(kind, "")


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
        "kind_label": etf_kind_label(r) if isinstance(kind, str) else "",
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
    md(step_head(4, "신호 100% 종목", "다음 달 예상 100%"))
    kind = st.radio("종류", ["stock", "etf"], format_func={"stock": "주식", "etf": "ETF"}.get,
                    horizontal=True, key="kr_top_kind", label_visibility="collapsed")
    data = load_top100(kind)
    if data.empty:
        md("<div class='tj-caption'>목록 준비 중 · 평일 장 마감 후 갱신</div>")
        return
    day = pd.Timestamp(data["date"].iloc[0])
    this_m, next_m = (day.to_period("M")), (day.to_period("M") + 1)
    universe = "거래대금 상위 100 주식" if kind == "stock" else "거래대금 상위 30 ETF"
    md(f"<div class='tj-caption' style='margin:-.1rem 0 .7rem'>{ui.kdate(day)} 종가 · {universe} 중 {next_m.month}월 예상 100% · 누르면 상세</div>")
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
    return (f"<br>{parts} 예상이라 종목도 100%가 될 수 없습니다 (필터를 빼면 {before}개). "
            f"과거 지수가 0%일 때 혼자 100%였던 종목은 다음 달 평균 -0.5%로, 전체 평균 +1.1%보다 나빴습니다 "
            f"(무작위 193종목 2004~2026).")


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
            found = load_stock(pick["code"], pick.get("market") or "", live_key(day_key))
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
    """Card tap: open that index's month-end chart right under the cards (tap the
    open card again to close it) and leave search mode."""
    same = st.session_state.get("kr_index") == key and st.session_state.get("kr_index_open")
    st.session_state["kr_index"] = key
    st.session_state["kr_index_open"] = not same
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
def render_charts(status: engine.IndexStatus, daily: pd.DataFrame, monthly: pd.DataFrame, digits: int, today: date,
                  key: str = "kr_range") -> None:
    """The combined chart with its own range picker (like the US page);
    changing the range reruns only this part."""
    label = st.radio("기간", list(RANGE_YEARS), index=1, horizontal=True, key=key,
                     label_visibility="collapsed")
    years = RANGE_YEARS[label]
    months = int(round(years * 12))
    pmi = None
    if status.key in engine.INDEXES:
        try:
            pmi, _ = load_macro("pmi", today.isoformat())
        except Exception:
            pmi = None
    st.plotly_chart(build_stack_chart(monthly, daily, status, months=months, digits=digits, pmi=pmi),
                    use_container_width=True, config=PLOT_CONFIG, key=f"{key}_chart_{status.key}")
    band = "그달 주식 비중" if status.key in engine.INDEXES else "그달 종목 자체 신호 (지수 필터 전)"
    dots = "점 = 월말 종가(판정하는 날) · " if months <= 12 else ""
    pmi_note = " · 미국 PMI는 1Y 이상에서 표시" if status.key in engine.INDEXES and months < 12 else ""
    md("<div class='tj-caption' style='margin-top:-.2rem'>모든 칸이 같은 날짜 축 · 위: 매일 종가 · "
       f"{dots}배경 = {band} · 오른쪽 두 선 = 이달 말 종가가 넘어야 하는 값 · 노란 점 = 오늘{pmi_note}</div>")
    export = monthly.copy()
    export["Month"] = export["Month"].astype(str)
    export["Date"] = pd.to_datetime(export["Date"]).dt.strftime("%Y-%m-%d")
    st.download_button(
        key=f"{key}_csv_{status.key}",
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
                daily = load_daily(key, live_key(day_key))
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
        (f"{ui.kdate(updated)} {live_label()}" if live_label() else
         f"{ui.kdate(updated)} 종가" + (f" · {closed}" if (closed := closed_weekdays_text(updated, today)) else ""))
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

    # Phone-first, read top to bottom in about a minute:
    # 1 market weather · 2 where the money went · 3 rank climbers · 4 signal-100% names · more.
    # The list (4) runs first: a tap on a name sets the search box in this same run.
    weather, flow, listing, more = st.container(), st.container(), st.container(), st.container()
    with listing:
        render_top100()
    with weather:
        searching = render_upper(statuses, dailies, monthly_by_key, keys, today, day_key)
    if not searching:
        with flow:
            render_flow(day_key, statuses, today)
        with more:
            render_more(statuses, dailies, monthly_by_key, today, day_key)
    else:
        with more:
            render_rule()
    st.markdown(ui.footer_html(), unsafe_allow_html=True)


def render_upper(statuses: dict, dailies: dict, monthly_by_key: dict, keys: list, today: date, day_key: str) -> bool:
    """Step 1 (both indexes, tap to pick) and the search box. Returns True when a
    search is showing, in which case the stock's own detail is drawn here."""
    searching = bool(str(st.session_state.get("kr_query") or "").strip())
    updated = max(s.last_date for s in statuses.values())
    md(step_head(1, "시장 날씨", live_label() or f"{ui.kdate(updated)} 종가"))
    opened = bool(st.session_state.get("kr_index_open")) and not searching
    for col, key in zip(st.columns(len(keys), gap="small"), keys):
        with col:
            md(weather_card(statuses[key], selected=(opened and key == st.session_state["kr_index"])))
            st.button(f"{engine.INDEXES[key]['label']} 보기", key=f"kr_card_{key}", on_click=pick_index, args=(key,))
    md(risk_line({k: load_risk(k, live_key(day_key)) for k in keys}))
    if opened:
        key = st.session_state["kr_index"]
        status = statuses[key]
        md(f"<div class='kr-pick' id='kr-index-pick'><div class='kr-pick-head'>{escape(status.label)} · 월말 종가 전략 "
           f"· 카드를 다시 누르면 닫힘</div></div>")
        render_detail(status, today, "")
        render_charts(status, dailies[key], monthly_by_key[key], price_digits(key), today)
    else:
        md("<div class='tj-caption' style='margin:.45rem 0 0'>카드를 누르면 바로 아래에 월말 종가 전략 차트</div>")

    query = st.text_input(
        "종목 · ETF 검색", key="kr_query", label_visibility="collapsed",
        placeholder="종목 · ETF 검색 · 삼성전자, 005930, KODEX 레버리지",
    )
    sync_query_param(query.strip())
    if not query.strip():
        return False
    target = resolve_search(query, today, day_key)
    if target is None:
        return True
    gate_key = target.market if target.is_stock and target.market in statuses else None
    if gate_key:   # same market filter as the list, so a name looks the same in both places
        target = replace(target, status=engine.cap_to_market(target.status, statuses[gate_key]))
    status, daily, monthly = target.status, target.daily, target.monthly
    md(weather_card(status, selected=True, tag=market_text(target.market), anchor=True))
    try:
        md(stock_risk_line(engine.swing_risk(daily)))
    except Exception:
        pass
    md("<div style='height:.6rem'></div>")
    render_charts(status, daily, monthly, price_digits(status.key), today)
    return True


def stock_target(code: str, name: str, market: str, statuses: dict, today: date, day_key: str) -> Target | None:
    """A name tapped in the flow, as a Target with the same market filter as the list."""
    found = load_stock(code, market, live_key(day_key))
    if found is None:
        return None
    status = engine.current_status(code, found["daily"], today, label=name or found["yahoo_name"])
    if market in statuses:
        status = engine.cap_to_market(status, statuses[market])
    monthly = engine.monthly_signals(found["daily"], today).dropna(subset=["Signal"])
    return Target(status, found["daily"], monthly, found["symbol"], engine.STOCK_START_YEAR, market or None)


def close_flow_pick() -> None:
    st.session_state.pop("kr_flow_pick", None)


def render_flow_pick(source: str, statuses: dict, today: date, day_key: str) -> None:
    """The tapped name's card, swing and month-end chart, right under the list it came from."""
    pick = st.session_state.get("kr_flow_pick")
    if not pick or pick.get("source") != source:
        return
    with st.spinner(f"{pick['name']} 불러오는 중"):
        try:
            target = stock_target(pick["code"], pick["name"], pick.get("market", ""), statuses, today, day_key)
        except engine.HistoryTooShort:
            md(f"<div class='tj-caption'>{escape(pick['name'])} · 데이터 부족 (상장 1년 미만)</div>")
            return
        except Exception:
            target = None
    if target is None:
        md(f"<div class='tj-caption'>{escape(pick['name'])} 시세를 불러오지 못했습니다.</div>")
        return
    status = target.status
    md(f"<div class='kr-pick' id='kr-flow-pick'><div class='kr-pick-head'>선택한 종목 · 월말 종가 전략</div>"
       f"{weather_card(status, selected=True, tag=market_text(target.market))}</div>")
    try:
        md(stock_risk_line(engine.swing_risk(target.daily)))
    except Exception:
        pass
    md("<div style='height:.5rem'></div>")
    render_charts(status, target.daily, target.monthly, price_digits(status.key), today, key=f"kr_flow_range_{source}")
    st.button("닫기", key=f"kr_flow_close_{source}", on_click=close_flow_pick)


def take_flow_pick(picked, source: str) -> None:
    if isinstance(picked, dict) and picked.get("nonce") and picked.get("nonce") != st.session_state.get(f"_kr_flow_nonce_{source}"):
        st.session_state[f"_kr_flow_nonce_{source}"] = picked["nonce"]
        st.session_state["kr_flow_pick"] = {"code": str(picked.get("code")), "name": str(picked.get("name") or ""),
                                            "market": str(picked.get("market") or ""), "source": source}


def render_flow(day_key: str, statuses: dict | None = None, today: date | None = None) -> None:
    """Steps 2-3 from today's top-100 scan: themes the money went to, and climbers.
    Tapping a name shows its month-end chart right below."""
    statuses = statuses or {}
    today = today or engine.kst_today()
    scan = load_top100("stock")
    data, live = scan, live_label()
    scan_day = pd.Timestamp(scan["date"].iloc[0]).date() if not scan.empty else None
    now = datetime.now(engine.KST)
    # After the close the daily scan often arrives hours late: until it does, rank from Naver too.
    if not live and engine.is_krx_trading_day(today) and (now.hour, now.minute) >= engine.KRX_CLOSE \
            and (scan_day is None or scan_day < today):
        live = f"{ui.kdate(today)} 마감"
    if live:
        fresh = load_live_top(live_key(day_key) if engine.krx_open_now() else f"{day_key}-close")
        if not fresh.empty:
            data = merge_scan(fresh, scan)
            data["date"] = today.isoformat()
        else:
            live = ""
    if data.empty:
        return
    day = pd.Timestamp(data["date"].iloc[0])
    when = live if live else f"{ui.kdate(day)} 마감"
    try:
        sectors = sector_map(day_key)
    except Exception:
        sectors = {}
    # Both lists' latest taps are read before anything is drawn, so a tap in the
    # second list never leaves the first list's chart on screen in the same run.
    for source in ("themes", "jumps"):
        take_flow_pick(st.session_state.get(f"kr_flow_{source}"), source)
    selected = (st.session_state.get("kr_flow_pick") or {}).get("code", "")
    themes = theme_payload(data, sectors)
    if themes:
        md(step_head(2, "오늘 돈이 몰린 테마", f"{when} · 거래대금 상위 100"))
        picked = kr_flow_component(mode="themes", themes=themes, selected=selected, key="kr_flow_themes", default=None)
        take_flow_pick(picked, "themes")
        md("<div class='tj-caption' style='margin-top:.2rem'>크기 = 거래대금 · 색 = 평균 등락률 (파랑 상승 · 빨강 하락) · "
           f"{'장중 10분마다 갱신' if engine.krx_open_now() else '장 마감 후 갱신'} · 지금 돈이 몰린 곳이지, 앞으로 오른다는 근거는 아님</div>")
        render_flow_pick("themes", statuses, today, day_key)
    # previous session: the scan itself when it is from an earlier day (intraday), else the scan before it
    if not scan.empty and pd.Timestamp(scan["date"].iloc[0]).date() < day.date():
        prev = scan
    else:
        prev = load_prev_top100(str(day.date()))
    jumps = rank_jumps(data, prev)
    prev_day = ui.kdate(pd.Timestamp(prev["date"].iloc[0])) if not prev.empty else ""
    md(step_head(3, "거래대금 순위 급상승", f"{prev_day} → {live or ui.kdate(day)}" if prev_day else ""))
    if prev.empty:
        md("<div class='tj-caption'>전날 순위 자료 없음</div>")
    elif jumps.empty:
        md("<div class='tj-caption'>15계단 넘게 오른 종목 없음</div>")
    else:
        rows = [{**flow_row(r), "prev": int(r.prev)} for r in jumps.itertuples()]
        picked = kr_flow_component(mode="jumps", rows=rows, selected=selected, key="kr_flow_jumps", default=None)
        take_flow_pick(picked, "jumps")
        render_flow_pick("jumps", statuses, today, day_key)


def render_more(statuses: dict, dailies: dict, monthly_by_key: dict, today: date, day_key: str) -> None:
    """Everything else, folded: the selected index's swing, backdrop, rule."""
    key = st.session_state["kr_index"]
    status, daily = statuses[key], dailies[key]
    risk = load_risk(key, live_key(day_key))
    md(step_head(None, "더 보기", f"{status.label} · 위 카드로 바꾸기"))
    with st.expander(f"흔들림 · {status.label}" + (f" 평소의 {risk['ratio']:.1f}배" if risk else "")):
        try:
            render_risk(daily, status, False)
        except Exception:
            md("<div class='tj-caption'>흔들림을 계산하지 못했습니다.</div>")
    with st.expander("경기 배경 · 미국 PMI / 한국 경기선행지수"):
        render_pmi(status, daily, day_key, head=False)
    render_rule()
