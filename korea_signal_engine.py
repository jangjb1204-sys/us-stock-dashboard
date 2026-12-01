"""KOSPI / KOSDAQ allocation signal: 5-month line + 60-day disparity overlay.

Pure data logic (no Streamlit) so it can be tested on its own.

Rule
----
1. Base weight from month-end closes (the last trading day's close of each
   month), compared with two simple averages of month-end closes that include
   the month itself:

       close >= 5-month avg and >= 10-month avg  -> green  -> 100% stocks
       close >= only one of them                 -> yellow ->  50% stocks
       close <  both                             -> red    ->   0% stocks

   A month's signal is fixed by its month-end close and holds for the whole
   next month.

2. Overlay: 60-day disparity = close / 60-day average close * 100.
   While it is >= DEV_THRESHOLD (120), cut the base weight one step
   (100% -> 50%, 50% -> 0%). It releases as soon as disparity drops back.

Backtests trade at the next day's close (EXEC_LAG_DAYS): a month-end close is
only known after the close. decision_day_range() shows how much the result
depends on the decision day. daily_view() gives readings that move every day
(daily 105/210-day trend, 1-3-6-12 month momentum, volatility vs usual); they
are shown beside the rule and never change the weight.

Data comes from Yahoo Finance's daily chart API. Long ranges are requested in
CHUNK_YEARS-year slices because Yahoo silently switches very long daily
requests to a coarser interval.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from html import unescape
from urllib.parse import quote
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

KST = ZoneInfo("Asia/Seoul")

INDEXES = {
    "KOSPI": {"symbol": "^KS11", "label": "코스피", "start_year": 2004},
    "KOSDAQ": {"symbol": "^KQ11", "label": "코스닥", "start_year": 2001},
}

DEV_WINDOW = 60
DEV_THRESHOLD = 120.0
MA_SHORT_MONTHS = 5
MA_LONG_MONTHS = 10
CHUNK_YEARS = 4
TRADE_COST = 0.001  # 0.1% of the traded weight each time the weight changes
# A month-end close is only known after the close, so trades happen at the next
# day's close. Trading on the deciding close itself is look-ahead (Zakamulin 2018).
EXEC_LAG_DAYS = 1
# Decision-day range: the same rule with 21-trading-day "months" ending on each
# of the 21 possible days (Hoffstein, Faber & Braun, "Rebalance Timing Luck").
LUCK_BLOCK_DAYS = 21

# Daily helper readings (do not change the weight; shown beside the monthly rule).
# 105 / 210 trading days ~ 5 / 10 months, the daily form of the monthly averages.
DAILY_MA_SHORT = 105
DAILY_MA_LONG = 210
MOMENTUM_DAYS = (21, 63, 126, 252)   # 1, 3, 6, 12 months (Levine & Pedersen 2016)
VOL_DAYS = 20
VOL_NORMAL_DAYS = 252                # "usual" swing = median of past 1-year volatility

SIGNAL_WEIGHT = {"green": 1.0, "yellow": 0.5, "red": 0.0}
# Named by the stock weight they set (no traffic-light names or emoji in the UI).
SIGNAL_LABEL = {"green": "주식 100%", "yellow": "주식 50%", "red": "주식 0%"}
SIGNAL_EMOJI = {"green": "", "yellow": "", "red": ""}


# ── Data ───────────────────────────────────────────────────────────────────────
class SymbolNotFound(LookupError):
    """Yahoo has no chart for this symbol."""


def kst_today() -> date:
    return datetime.now(KST).date()


# ── KRX trading calendar (month-end banner) ─────────────────────────────────────
# Weekends plus the fixed-date closures. Lunar holidays (설날, 부처님오신날, 추석) and
# substitute holidays move every year and are NOT modelled; none of them has fallen
# on a month-end trading day in recent years, but one that does would still read as
# a trading day. The one that matters every year is 12/31: KRX is closed, so the
# last close of the year is 12/30 (or earlier).
KRX_FIXED_CLOSURES = {
    (1, 1), (3, 1), (5, 1), (5, 5), (6, 6), (8, 15), (10, 3), (10, 9), (12, 25), (12, 31),
}


def is_krx_trading_day(day: date) -> bool:
    return day.weekday() < 5 and (day.month, day.day) not in KRX_FIXED_CLOSURES


def is_last_trading_day_of_month(day: date) -> bool:
    """True when `day` trades and no later day in the same month does."""
    if not is_krx_trading_day(day):
        return False
    cur = day + timedelta(days=1)
    while cur.month == day.month:
        if is_krx_trading_day(cur):
            return False
        cur += timedelta(days=1)
    return True


def trading_days_left_in_month(day: date) -> int:
    """Trading days from `day` (inclusive) to the end of its month."""
    count, cur = 0, day
    while cur.month == day.month:
        if is_krx_trading_day(cur):
            count += 1
        cur += timedelta(days=1)
    return count


def _fetch_chunk(symbol: str, start: datetime, end: datetime, session: requests.Session | None = None) -> tuple[pd.DataFrame, dict]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol, safe='')}"
    params = {
        "period1": int(start.timestamp()),
        "period2": int(end.timestamp()),
        "interval": "1d",
        "events": "history",
    }
    getter = session.get if session is not None else requests.get
    response = getter(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    if response.status_code == 404:
        raise SymbolNotFound(symbol)
    response.raise_for_status()
    result = (response.json().get("chart", {}).get("result") or [None])[0]
    empty = pd.DataFrame(columns=["Date", "Close"])
    if not result:
        return empty, {}
    meta = result.get("meta", {}) or {}
    if not result.get("timestamp"):
        return empty, meta

    granularity = meta.get("dataGranularity")
    if granularity and granularity != "1d":
        raise ValueError(f"Yahoo returned {granularity} data for {symbol}; expected daily")

    offset = int(meta.get("gmtoffset") or 32400)
    timestamps = np.asarray(result["timestamp"], dtype="int64") + offset
    closes = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    closes = list(closes) + [None] * max(0, len(timestamps) - len(closes))
    frame = pd.DataFrame({
        "Date": pd.to_datetime(timestamps, unit="s").normalize(),
        "Close": pd.to_numeric(pd.Series(closes[: len(timestamps)]), errors="coerce"),
    })
    return frame.dropna(subset=["Close"]), meta


def fetch_history(symbol: str, start_year: int, now: datetime | None = None) -> tuple[pd.DataFrame, dict]:
    """Daily closes (Korean trading dates, oldest first) plus Yahoo's meta.

    Fetches the most recent CHUNK_YEARS first, then walks back only as far as
    the symbol's first trade date, so a stock listed last year costs one
    request. Raises SymbolNotFound when Yahoo doesn't know the symbol.
    """
    now = now or datetime.now(timezone.utc)
    end = now + timedelta(days=3)
    floor = datetime(start_year, 1, 1, tzinfo=timezone.utc)
    frames, meta = [], {}
    with requests.Session() as session:
        first = True
        while end > floor:
            start = max(floor, datetime(end.year - CHUNK_YEARS, 1, 1, tzinfo=timezone.utc))
            try:
                frame, chunk_meta = _fetch_chunk(symbol, start, end, session)
            except SymbolNotFound:
                if first:
                    raise
                break  # nothing older
            except Exception:
                if first:
                    raise
                break  # keep what we have rather than fail on old history
            if first:
                meta = chunk_meta
                first = False
            frames.append(frame)
            first_trade = meta.get("firstTradeDate")
            if first_trade is not None and start.timestamp() <= first_trade:
                break
            end = start
    if not frames:
        return pd.DataFrame(columns=["Date", "Close"]), meta
    daily = clean_daily(pd.concat(frames, ignore_index=True))
    # Yahoo's daily bars for KRX sometimes lag the quote by a session or more;
    # the quote (meta) is fresher, so carry it in as the latest bar.
    price, stamp = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if price and stamp:
        offset = int(meta.get("gmtoffset") or 32400)
        day = pd.to_datetime(int(stamp) + offset, unit="s").normalize()
        daily = with_latest_close(daily, day, float(price), replace=False)
    return daily, meta


def with_latest_close(daily: pd.DataFrame, day, close: float, replace: bool = True) -> pd.DataFrame:
    """Daily closes with `close` as the bar for `day`: appended when `day` is
    newer than the last bar; when it is the last bar's day, the close is
    overwritten only if `replace`. Older days are left alone."""
    if daily.empty or close is None or not np.isfinite(close) or close <= 0:
        return daily
    day = pd.Timestamp(day).normalize()
    last = daily["Date"].iloc[-1]
    if day > last:
        return pd.concat([daily, pd.DataFrame({"Date": [day], "Close": [close]})], ignore_index=True)
    if day == last and replace:
        daily = daily.copy()
        daily.loc[daily.index[-1], "Close"] = close
    return daily


def fetch_daily_closes(symbol: str, start_year: int, now: datetime | None = None) -> pd.DataFrame:
    return fetch_history(symbol, start_year, now)[0]


def clean_daily(data: pd.DataFrame) -> pd.DataFrame:
    data = data.copy()
    data["Date"] = pd.to_datetime(data["Date"]).dt.normalize()
    data["Close"] = pd.to_numeric(data["Close"], errors="coerce")
    data = data.dropna(subset=["Close"])
    data = data.drop_duplicates("Date", keep="last").sort_values("Date").reset_index(drop=True)
    return data


# ── KRX listing & search ───────────────────────────────────────────────────────
KIND_LIST_URL = "https://kind.krx.co.kr/corpgeneral/corpList.do"
KIND_MARKETS = {"stockMkt": "KOSPI", "kosdaqMkt": "KOSDAQ"}
MARKET_SUFFIX = {"KOSPI": ".KS", "KOSDAQ": ".KQ"}
MARKET_LABEL = {"KOSPI": "코스피", "KOSDAQ": "코스닥", "ETF": "ETF"}
LISTING_COLUMNS = ["code", "name", "market", "industry", "listed"]
STOCK_START_YEAR = 2001

_TR = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
CODE_PATTERN = re.compile(r"^[0-9][0-9A-Z]{5}$")


def parse_kind_html(html: str, market: str) -> pd.DataFrame:
    """Rows of KIND's 상장법인목록 download: 회사명, 시장구분, 종목코드, 업종, 주요제품, 상장일, ..."""
    rows = []
    for tr in _TR.findall(html):
        cells = [unescape(_TAG.sub("", c)).strip() for c in _TD.findall(tr)]
        cells = [" ".join(c.split()) for c in cells]
        if len(cells) < 6 or not CODE_PATTERN.match(cells[2].upper()):
            continue
        rows.append({"code": cells[2].upper(), "name": cells[0], "market": market,
                     "industry": cells[3], "listed": cells[5]})
    # KIND repeats some companies verbatim; one row per code.
    return pd.DataFrame(rows, columns=LISTING_COLUMNS).drop_duplicates("code").reset_index(drop=True)


def fetch_krx_listing() -> pd.DataFrame:
    frames = []
    with requests.Session() as session:
        for market_type, market in KIND_MARKETS.items():
            response = session.get(
                KIND_LIST_URL,
                params={"method": "download", "searchType": "13", "marketType": market_type},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=20,
            )
            response.raise_for_status()
            frame = parse_kind_html(response.content.decode("euc-kr", errors="replace"), market)
            if frame.empty:
                raise ValueError(f"KIND returned no rows for {market}")
            frames.append(frame)
    return pd.concat(frames, ignore_index=True).drop_duplicates("code").reset_index(drop=True)


def load_listing_csv(path) -> pd.DataFrame:
    frame = pd.read_csv(path, dtype=str).fillna("")
    return frame[LISTING_COLUMNS].drop_duplicates("code").reset_index(drop=True)


NAVER_ETF_URL = "https://finance.naver.com/api/sise/etfItemList.nhn"


def parse_naver_etf_list(payload: dict) -> pd.DataFrame:
    """Naver's ETF list: {"result": {"etfItemList": [{"itemcode", "itemname", ...}]}}."""
    items = ((payload or {}).get("result") or {}).get("etfItemList") or []
    rows = []
    for item in items:
        code = str(item.get("itemcode") or "").strip().upper()
        name = " ".join(str(item.get("itemname") or "").split())
        if CODE_PATTERN.match(code) and name:
            rows.append({"code": code, "name": name, "market": "ETF", "industry": "ETF", "listed": ""})
    return pd.DataFrame(rows, columns=LISTING_COLUMNS).drop_duplicates("code").reset_index(drop=True)


def fetch_etf_listing() -> pd.DataFrame:
    """Every Korean-listed ETF with its Korean name, from Naver Finance."""
    response = requests.get(NAVER_ETF_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    response.raise_for_status()
    frame = parse_naver_etf_list(response.json())
    if len(frame) < 100:
        raise ValueError(f"Naver returned only {len(frame)} ETFs")
    return frame


def normalize_text(text: str) -> str:
    return "".join(str(text).split()).lower()


# Hangul spellings of ETF brands -> the Latin brand used in listed names.
BRAND_ALIASES = {
    "코덱스": "kodex", "타이거": "tiger", "에이스": "ace", "라이즈": "rise", "하나로": "hanaro",
    "키움": "kiwoom", "플러스": "plus", "아리랑": "arirang", "케이비스타": "kbstar", "솔": "sol", "쏠": "sol",
}


def query_tokens(query: str) -> list[str]:
    tokens = []
    for raw in str(query).split():
        tok = raw.lower()
        tok = BRAND_ALIASES.get(tok, tok)
        tokens.append(tok)
    return tokens


def search_listing(listing: pd.DataFrame, query: str, limit: int = 30) -> pd.DataFrame:
    """Code match first, then names: exact, starts-with, contains, then every
    word contained ("KODEX 나스닥" finds "KODEX 미국나스닥100"). Shorter names
    first within a rank; companies before ETFs on ties."""
    tokens = query_tokens(query)
    q = "".join(tokens)
    if not q or listing.empty:
        return listing.iloc[0:0]
    codes = listing["code"].str.lower()
    names = listing["name"].map(normalize_text)
    rank = pd.Series(99, index=listing.index)
    if len(tokens) > 1:
        all_words = pd.Series(True, index=listing.index)
        for tok in tokens:
            all_words &= names.str.contains(tok, regex=False)
        rank[all_words] = 4
    rank[names.str.contains(q, regex=False)] = 3
    rank[names.str.startswith(q)] = 2
    rank[names == q] = 1
    rank[codes.str.startswith(q)] = rank[codes.str.startswith(q)].clip(upper=2)
    rank[codes == q] = 0
    is_etf = (listing["market"] == "ETF").astype(int)
    hits = listing.assign(_rank=rank, _len=names.str.len(), _etf=is_etf)
    hits = hits[hits["_rank"] < 99].sort_values(["_rank", "_len", "_etf", "name"])
    return hits.drop(columns=["_rank", "_len", "_etf"]).head(limit).reset_index(drop=True)


# ── ETF search (Yahoo) ─────────────────────────────────────────────────────────
# KRX's company list has no ETFs, so ETF names are looked up on Yahoo's symbol
# search. Yahoo lists Korean ETFs under English names ("KODEX LEVERAGE") and
# rejects Hangul, so common Korean ETF words are translated and any other
# Hangul is dropped before searching.
YAHOO_SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search"
ETF_TERMS = {
    "레버리지": "Leverage", "인버스": "Inverse", "곱버스": "Inverse 2X", "선물": "Futures",
    "미국": "US", "나스닥": "NASDAQ", "코스닥": "KOSDAQ", "코스피": "KOSPI", "다우": "Dow",
    "반도체": "Semiconductor", "배당": "Dividend", "커버드콜": "Covered Call", "국채": "Treasury",
    "채권": "Bond", "달러": "USD", "중국": "China", "일본": "Japan", "인도": "India", "베트남": "Vietnam",
    "원유": "Oil", "골드": "Gold", "금현물": "Gold", "2차전지": "Battery", "바이오": "Bio",
    "빅테크": "Big Tech", "테크": "Tech", "고배당": "High Dividend", "머니마켓": "Money Market",
    # brands written in Hangul
    "코덱스": "KODEX", "타이거": "TIGER", "에이스": "ACE", "라이즈": "RISE", "하나로": "HANARO",
    "키움": "KIWOOM", "플러스": "PLUS", "아리랑": "ARIRANG", "쏠": "SOL",
}
ETF_BRAND_PATTERN = re.compile(r"[A-Za-z]")
_HANGUL = re.compile(r"[\uac00-\ud7a3\u3131-\u318e]+")


def etf_search_query(query: str) -> str:
    q = query
    for ko, en in sorted(ETF_TERMS.items(), key=lambda kv: -len(kv[0])):
        q = q.replace(ko, f" {en} ")
    q = _HANGUL.sub(" ", q)
    return " ".join(q.split())


def should_search_etfs(query: str, hits: pd.DataFrame) -> bool:
    """Only when the full list (companies + ETFs) found nothing — e.g. an ETF
    listed after the list was last refreshed."""
    return hits.empty and bool(etf_search_query(query))


def parse_yahoo_etf_quotes(payload: dict) -> pd.DataFrame:
    rows = []
    for quote_ in payload.get("quotes") or []:
        symbol = str(quote_.get("symbol") or "")
        if quote_.get("quoteType") != "ETF" or not symbol.endswith((".KS", ".KQ")):
            continue
        code = symbol.rsplit(".", 1)[0].upper()
        if not CODE_PATTERN.match(code):
            continue
        name = " ".join(str(quote_.get("shortname") or quote_.get("longname") or code).split())
        rows.append({"code": code, "name": name, "market": "ETF", "industry": "ETF", "listed": ""})
    return pd.DataFrame(rows, columns=LISTING_COLUMNS).drop_duplicates("code").reset_index(drop=True)


def search_yahoo_etfs(query: str, limit: int = 20) -> pd.DataFrame:
    q = etf_search_query(query)
    if not q:
        return pd.DataFrame(columns=LISTING_COLUMNS)
    response = requests.get(
        YAHOO_SEARCH_URL,
        params={"q": q, "quotesCount": limit, "newsCount": 0},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    response.raise_for_status()
    return parse_yahoo_etf_quotes(response.json())


def combine_hits(krx_hits: pd.DataFrame, etf_hits: pd.DataFrame, limit: int = 30) -> pd.DataFrame:
    """Companies first, then ETFs not already listed; fresh 0..n index."""
    if etf_hits is None or etf_hits.empty:
        return krx_hits.head(limit).reset_index(drop=True)
    extra = etf_hits[~etf_hits["code"].isin(krx_hits["code"])]
    return pd.concat([krx_hits, extra], ignore_index=True).head(limit)


def yahoo_candidates(code: str, market: str | None) -> list[str]:
    """Yahoo symbols to try for a KRX code. Yahoo also answers the wrong suffix,
    so a known market's suffix goes first and the other is only a fallback."""
    code = code.upper()
    if market in MARKET_SUFFIX:
        first = MARKET_SUFFIX[market]
        return [code + first] + [code + s for s in MARKET_SUFFIX.values() if s != first]
    return [code + ".KS", code + ".KQ"]


# ── Indicators ─────────────────────────────────────────────────────────────────
def add_disparity(daily: pd.DataFrame, window: int = DEV_WINDOW) -> pd.DataFrame:
    data = daily.copy()
    data["MA60"] = data["Close"].rolling(window, min_periods=window).mean()
    data["Disparity"] = data["Close"] / data["MA60"] * 100
    return data


def _classify(close: float, ma5: float, ma10: float) -> str | None:
    if pd.isna(ma5) or pd.isna(ma10):
        return None
    above5, above10 = close >= ma5, close >= ma10
    if above5 and above10:
        return "green"
    if above5 or above10:
        return "yellow"
    return "red"


def monthly_signals(daily: pd.DataFrame, today: date | None = None, min_periods: int | None = None) -> pd.DataFrame:
    """One row per confirmed month: month-end close, 5/10-month averages, signal.

    A month counts as confirmed once a later month has started in the data, or
    when today (KST) is already past it — so a morning run on the 1st still
    confirms the previous month even before the new month's first trade.

    min_periods=None requires full 5/10-month windows. min_periods=1 lets the
    first months use shorter windows (used only to reproduce earlier numbers).
    """
    today = today or kst_today()
    if daily.empty:
        return pd.DataFrame(columns=["Month", "Date", "Close", "MA5", "MA10", "Signal", "Weight"])

    data = daily[["Date", "Close"]].copy()
    data["Month"] = data["Date"].dt.to_period("M")
    month_ends = data.groupby("Month", sort=True).tail(1).reset_index(drop=True)

    current_month = pd.Period(today, freq="M")
    month_ends = month_ends[month_ends["Month"] < current_month].reset_index(drop=True)

    ma5_min = MA_SHORT_MONTHS if min_periods is None else min_periods
    ma10_min = MA_LONG_MONTHS if min_periods is None else min_periods
    month_ends["MA5"] = month_ends["Close"].rolling(MA_SHORT_MONTHS, min_periods=ma5_min).mean()
    month_ends["MA10"] = month_ends["Close"].rolling(MA_LONG_MONTHS, min_periods=ma10_min).mean()
    month_ends["Signal"] = [
        _classify(c, a, b) for c, a, b in zip(month_ends["Close"], month_ends["MA5"], month_ends["MA10"])
    ]
    month_ends["Weight"] = month_ends["Signal"].map(SIGNAL_WEIGHT)
    return month_ends[["Month", "Date", "Close", "MA5", "MA10", "Signal", "Weight"]]


def overlay_weight(base_weight: float, disparity: float | None, threshold: float | None = DEV_THRESHOLD) -> float:
    if threshold is None or disparity is None or pd.isna(disparity) or disparity < threshold:
        return base_weight
    return max(base_weight - 0.5, 0.0)


def disparity_trigger_price(daily: pd.DataFrame, threshold: float = DEV_THRESHOLD, window: int = DEV_WINDOW) -> float | None:
    """Close at which today's 60-day disparity would equal the threshold.

    With S = sum of the previous (window-1) closes and P today's close,
    P / ((S + P) / window) * 100 = threshold  ->  P = k*S / (window - k), k = threshold/100.
    """
    if len(daily) < window:
        return None
    prior_sum = float(daily["Close"].iloc[-(window - 1):].sum())
    k = threshold / 100.0
    return k * prior_sum / (window - k)


# ── Current status ─────────────────────────────────────────────────────────────
@dataclass
class IndexStatus:
    key: str
    label: str
    last_date: pd.Timestamp
    last_close: float
    confirmed_month: pd.Period
    confirmed_close: float
    ma5: float
    ma10: float
    signal: str
    base_weight: float
    disparity: float | None
    overlay_active: bool
    final_weight: float
    disparity_trigger: float | None
    green_above: float
    red_below: float
    live_signal: str
    just_confirmed: bool
    # Market filter (stocks only; see cap_to_market). None = not applied.
    market_label: str | None = None
    market_weight: float | None = None       # the index's weight this month
    uncapped_weight: float | None = None     # the stock's own weight before the cap

    @property
    def nearest_boundary(self) -> tuple[str, float, float]:
        """(which, price, % move from last close) for the closest line to cross."""
        if self.live_signal == "red":
            return "주식 50%", self.red_below, (self.red_below / self.last_close - 1) * 100
        if self.live_signal == "green":
            return "주식 50%", self.green_above, (self.green_above / self.last_close - 1) * 100
        up = (self.green_above / self.last_close - 1) * 100
        down = (self.red_below / self.last_close - 1) * 100
        if abs(up) <= abs(down):
            return "주식 100%", self.green_above, up
        return "주식 0%", self.red_below, down


class HistoryTooShort(ValueError):
    """Fewer than 10 confirmed months or 60 trading days."""


def current_status(key: str, daily: pd.DataFrame, today: date | None = None, label: str | None = None) -> IndexStatus:
    today = today or kst_today()
    if label is None:
        label = INDEXES[key]["label"] if key in INDEXES else key
    daily = add_disparity(daily)
    monthly = monthly_signals(daily, today).dropna(subset=["Signal"])
    if monthly.empty or len(daily) < DEV_WINDOW:
        raise HistoryTooShort(f"not enough history for {key}")

    confirmed = monthly.iloc[-1]
    last = daily.iloc[-1]
    disparity = None if pd.isna(last["Disparity"]) else float(last["Disparity"])
    overlay_active = disparity is not None and disparity >= DEV_THRESHOLD
    base_weight = float(confirmed["Weight"])

    # Lines this month's close has to clear. With X = this month's close:
    #   X >= 5-month avg (incl. X)  <=>  X >= mean(previous 4 month-end closes)
    #   X >= 10-month avg (incl. X) <=>  X >= mean(previous 9 month-end closes)
    prev_closes = monthly["Close"]
    t5 = float(prev_closes.iloc[-(MA_SHORT_MONTHS - 1):].mean())
    t10 = float(prev_closes.iloc[-(MA_LONG_MONTHS - 1):].mean())
    green_above, red_below = max(t5, t10), min(t5, t10)
    last_close = float(last["Close"])
    if last_close >= green_above:
        live = "green"
    elif last_close >= red_below:
        live = "yellow"
    else:
        live = "red"

    last_period = last["Date"].to_period("M")
    just_confirmed = last_period < pd.Period(today, freq="M") and last_period == confirmed["Month"]

    return IndexStatus(
        key=key,
        label=label,
        last_date=last["Date"],
        last_close=last_close,
        confirmed_month=confirmed["Month"],
        confirmed_close=float(confirmed["Close"]),
        ma5=float(confirmed["MA5"]),
        ma10=float(confirmed["MA10"]),
        signal=confirmed["Signal"],
        base_weight=base_weight,
        disparity=disparity,
        overlay_active=overlay_active,
        final_weight=overlay_weight(base_weight, disparity),
        disparity_trigger=disparity_trigger_price(daily),
        green_above=green_above,
        red_below=red_below,
        live_signal=live,
        just_confirmed=bool(just_confirmed),
    )


# ── Market filter ──────────────────────────────────────────────────────────────
# A stock never holds more than its market's (KOSPI / KOSDAQ) base weight. Measured on two
# independent samples of ~100 current listings (2008~, cost 0.3%): names losing money under
# the rule fell from ~49% to ~38%, median max drawdown from -70/-73% to -59/-61%, median
# return rose 0.2-0.4 -> 1.2-1.8 %/yr (still below buy-and-hold). It is a drawdown tool.
def index_gate_series(index_daily: pd.DataFrame, today: date | None = None) -> pd.Series:
    """The index's base weight in force on each day (month signal at the latest
    confirmed month-end, no overheat cut), indexed by Date."""
    data = add_disparity(index_daily).reset_index(drop=True)
    horizon = (data["Date"].iloc[-1] + pd.offsets.MonthBegin(1)).date()
    monthly = monthly_signals(data, today or horizon).dropna(subset=["Signal"])
    base = daily_base_signal(data, monthly).map(SIGNAL_WEIGHT)
    return pd.Series(base.to_numpy(dtype="float64"), index=data["Date"])


def cap_to_market(status: IndexStatus, market: IndexStatus) -> IndexStatus:
    """Copy of a stock's status with its weight limited to the market's base weight."""
    capped = min(status.final_weight, market.base_weight)
    return replace(status, final_weight=capped, market_label=market.label,
                   market_weight=market.base_weight, uncapped_weight=status.final_weight)


def capped_next_weight(status: IndexStatus, market: IndexStatus) -> float:
    """Next month's projected weight (if the month ended today) under the same cap."""
    return min(SIGNAL_WEIGHT[status.live_signal], SIGNAL_WEIGHT[market.live_signal])


# ── Backtest ───────────────────────────────────────────────────────────────────
def daily_base_signal(daily: pd.DataFrame, monthly: pd.DataFrame) -> pd.Series:
    """Signal in force on each day: the latest month-end at or before that day."""
    sig = pd.Series(index=daily["Date"], dtype="object")
    sig.loc[monthly["Date"].values] = monthly["Signal"].values
    return sig.ffill().reset_index(drop=True)


def _decided_weights(base_w: np.ndarray, disp: np.ndarray, gate: np.ndarray | None,
                      dev_threshold: float | None) -> np.ndarray:
    """Weight decided at each day's close: month signal in force, overheat cut, market cap."""
    w = base_w.copy()
    if dev_threshold is not None:
        hot = ~np.isnan(disp) & (disp >= dev_threshold)
        w[hot] = np.maximum(w[hot] - 0.5, 0.0)
    if gate is not None:
        has_gate = ~np.isnan(gate)
        w[has_gate] = np.minimum(w[has_gate], gate[has_gate])
    return w


def _simulate(closes: np.ndarray, decided: np.ndarray, start: int, trade_cost: float,
              exec_lag: int) -> tuple[np.ndarray, np.ndarray]:
    """Close-to-close NAVs from `start`. The weight decided at close d is traded at
    close d+exec_lag, so day t's return is earned by the weight decided at close
    t-1-exec_lag. exec_lag=0 trades on the very close that made the decision
    (only possible in hindsight); 1 = the next day's close. Cash earns nothing."""
    n = len(closes)
    nav_sys = np.full(n, np.nan)
    nav_hold = np.full(n, np.nan)
    nav_sys[start] = nav_hold[start] = 1.0
    # Same-close runs start invested at the first decision (as before); with a lag
    # the strategy starts in cash and buys when its first decision is executed.
    prev_w = decided[start] if exec_lag == 0 else 0.0
    for t in range(start + 1, n):
        ret = closes[t] / closes[t - 1] - 1
        d = t - 1 - exec_lag
        w = decided[d] if d >= start else 0.0
        cost = abs(w - prev_w) * trade_cost
        nav_sys[t] = nav_sys[t - 1] * (1 + w * ret - cost)
        nav_hold[t] = nav_hold[t - 1] * (1 + ret)
        prev_w = w
    return nav_sys, nav_hold


def run_backtest(
    daily: pd.DataFrame,
    dev_threshold: float | None = DEV_THRESHOLD,
    today: date | None = None,
    min_periods: int | None = None,
    trade_cost: float = TRADE_COST,
    market_gate: pd.Series | None = None,
    exec_lag: int = EXEC_LAG_DAYS,
) -> dict:
    """Close-to-close simulation. The weight decided at a day's close (month
    signal in force + that day's disparity) is traded `exec_lag` days later
    (default: next day's close — a month-end close is only known after the
    market closes). Cash earns nothing. Price index only (no dividends)."""
    data = add_disparity(daily).reset_index(drop=True)
    # Treat every completed month in the data as confirmed for history.
    last_date = data["Date"].iloc[-1]
    horizon = (last_date + pd.offsets.MonthBegin(1)).date()
    monthly = monthly_signals(data, today or horizon, min_periods=min_periods).dropna(subset=["Signal"])
    base_sig = daily_base_signal(data, monthly)

    valid = data["Disparity"].notna() & base_sig.notna()
    if not valid.any():
        raise ValueError("not enough history to backtest")
    start = int(np.argmax(valid.values))

    closes = data["Close"].to_numpy(dtype="float64")
    disp = data["Disparity"].to_numpy(dtype="float64")
    base_w = base_sig.map(SIGNAL_WEIGHT).to_numpy(dtype="float64")

    gate = None
    if market_gate is not None:   # the index's weight on each of this name's days (carried over gaps)
        dates = data["Date"]
        gate = market_gate.reindex(market_gate.index.union(dates)).ffill().reindex(dates).to_numpy(dtype="float64")

    weights = _decided_weights(base_w, disp, gate, dev_threshold)
    weights[:start] = np.nan
    nav_sys, nav_hold = _simulate(closes, weights, start, trade_cost, exec_lag)

    curve = pd.DataFrame({
        "Date": data["Date"],
        "Close": data["Close"],
        "Weight": weights,
        "System": nav_sys,
        "Hold": nav_hold,
    }).iloc[start:].reset_index(drop=True)

    years = (curve["Date"].iloc[-1] - curve["Date"].iloc[0]).days / 365.25
    return {
        "curve": curve,
        "start": curve["Date"].iloc[0],
        "end": curve["Date"].iloc[-1],
        "years": years,
        "system": _stats(curve["System"], years),
        "hold": _stats(curve["Hold"], years),
        "trades": int((curve["Weight"].diff().abs() > 1e-9).sum()),
    }


def _stats(nav: pd.Series, years: float) -> dict:
    final = float(nav.iloc[-1])
    mdd = float((nav / nav.cummax() - 1).min())
    cagr = final ** (1 / years) - 1 if years > 0 and final > 0 else float("nan")
    return {"total": final - 1, "cagr": cagr, "mdd": mdd}


# ── Decision-day range ─────────────────────────────────────────────────────────
def decision_day_range(
    daily: pd.DataFrame,
    dev_threshold: float | None = DEV_THRESHOLD,
    trade_cost: float = TRADE_COST,
    exec_lag: int = EXEC_LAG_DAYS,
    block: int = LUCK_BLOCK_DAYS,
) -> dict:
    """How much the result depends on *which day* the monthly decision is made.

    Re-runs the same rule with calendar months replaced by `block`-trading-day
    periods ending on each of the `block` possible offsets, over the same window
    as run_backtest. A headline that sits at the top of this range owes part of
    its result to the choice of decision day (Hoffstein, Faber & Braun)."""
    data = add_disparity(daily).reset_index(drop=True)
    ref = run_backtest(daily, dev_threshold, trade_cost=trade_cost, exec_lag=exec_lag)
    common_start = int(data.index[data["Date"] == ref["start"]][0])
    closes = data["Close"].to_numpy(dtype="float64")
    disp = data["Disparity"].to_numpy(dtype="float64")
    dates = data["Date"]
    n = len(data)

    cagrs, mdds = [], []
    for offset in range(block):
        ends = np.arange(offset, n, block)
        end_closes = pd.Series(closes[ends])
        ma5 = end_closes.rolling(MA_SHORT_MONTHS, min_periods=MA_SHORT_MONTHS).mean().to_numpy()
        ma10 = end_closes.rolling(MA_LONG_MONTHS, min_periods=MA_LONG_MONTHS).mean().to_numpy()
        ec = end_closes.to_numpy()
        sig = np.where(np.isnan(ma10), np.nan,
                       np.where((ec >= ma5) & (ec >= ma10), 1.0,
                                np.where((ec >= ma5) | (ec >= ma10), 0.5, 0.0)))
        base_w = np.full(n, np.nan)
        base_w[ends] = sig
        base_w = pd.Series(base_w).ffill().to_numpy()
        valid = ~np.isnan(base_w) & ~np.isnan(disp)
        if not valid.any():
            continue
        start = max(common_start, int(np.argmax(valid)))
        decided = _decided_weights(base_w, disp, None, dev_threshold)
        nav, _ = _simulate(closes, decided, start, trade_cost, exec_lag)
        curve = pd.Series(nav[start:])
        years = (dates.iloc[-1] - dates.iloc[start]).days / 365.25
        stats = _stats(curve, years)
        cagrs.append(stats["cagr"])
        mdds.append(stats["mdd"])
    if not cagrs:
        raise ValueError("not enough history for the decision-day range")
    return {
        "runs": len(cagrs),
        "cagr_min": float(np.min(cagrs)), "cagr_median": float(np.median(cagrs)), "cagr_max": float(np.max(cagrs)),
        "mdd_worst": float(np.min(mdds)), "mdd_best": float(np.max(mdds)),
        "start": ref["start"],
    }


# ── Daily helper readings ──────────────────────────────────────────────────────
@dataclass
class DailyView:
    """Readings that move every day, shown beside the monthly rule. They do not
    change the weight; they show between month-ends what the month-end close
    will later confirm (or not)."""
    last_date: pd.Timestamp
    last_close: float
    ma_short: float | None          # 105-day average (~5 months)
    ma_long: float | None           # 210-day average (~10 months)
    trend: str | None               # same classes as the monthly rule, on daily averages
    momentum: list[tuple[int, float | None]]   # (trading days, % change)
    mom_up: int                     # how many of the horizons are up
    mom_total: int                  # how many horizons have data
    vol: float | None               # last 20 days, annualised %
    vol_normal: float | None        # median 1-year volatility over the history, %

    @property
    def dist_short(self) -> float | None:
        return None if not self.ma_short else (self.last_close / self.ma_short - 1) * 100

    @property
    def dist_long(self) -> float | None:
        return None if not self.ma_long else (self.last_close / self.ma_long - 1) * 100

    @property
    def vol_ratio(self) -> float | None:
        return None if not self.vol or not self.vol_normal else self.vol / self.vol_normal


def daily_view(daily: pd.DataFrame) -> DailyView:
    close = daily["Close"].astype("float64").reset_index(drop=True)
    last = float(close.iloc[-1])
    ma = lambda window: float(close.iloc[-window:].mean()) if len(close) >= window else None
    ma_short, ma_long = ma(DAILY_MA_SHORT), ma(DAILY_MA_LONG)
    trend = _classify(last, ma_short, ma_long) if ma_short and ma_long else None

    momentum = [(days, (last / float(close.iloc[-1 - days]) - 1) * 100 if len(close) > days else None)
                for days in MOMENTUM_DAYS]
    known = [pct for _, pct in momentum if pct is not None]

    rets = close.pct_change()
    vol = float(rets.iloc[-VOL_DAYS:].std() * np.sqrt(252) * 100) if len(rets) > VOL_DAYS else None
    yearly = rets.rolling(VOL_NORMAL_DAYS, min_periods=VOL_NORMAL_DAYS).std().dropna()
    vol_normal = float(yearly.median() * np.sqrt(252) * 100) if not yearly.empty else None

    return DailyView(
        last_date=pd.Timestamp(daily["Date"].iloc[-1]), last_close=last,
        ma_short=ma_short, ma_long=ma_long, trend=trend,
        momentum=momentum, mom_up=sum(1 for pct in known if pct > 0), mom_total=len(known),
        vol=vol, vol_normal=vol_normal,
    )


# ── Business-cycle backdrop: US ISM PMI / Korea leading indicator (reference) ──
# Not part of the rule. Checked 2005~2026 (next-day trades, costs): adding PMI to
# the month-end rule (avoid when < 50, contrarian when < 50, cut when falling) did
# not improve KOSPI or KOSDAQ, because KOSPI tends to move 1-3 months before PMI.
# Updates: ISM publishes the PMI on the first business day of each month; its press
# release titles ("Manufacturing PMI® at 55.5%; October 2026 ...") are listed on
# PR Newswire. Those titles are read daily and merged over the copy in the repo.
ISM_RELEASES_URL = "https://www.prnewswire.com/news/institute-for-supply-management/"
# OECD composite leading indicator for Korea (amplitude adjusted, 100 = long-run trend), FRED.
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}"
KOREA_CLI_ID = "KORLOLITOAASTSAM"
PMI_MAX_LAG = 6
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")


def parse_ism_releases(html: str) -> pd.Series:
    """Month -> manufacturing PMI from ISM press-release links/titles."""
    found = {}
    for whole, frac, month, year in re.findall(
            r"manufacturing-pmi-at-(\d{2})-(\d)-(" + "|".join(_MONTHS) + r")-(\d{4})", html.lower()):
        found[pd.Period(f"{year}-{_MONTHS.index(month) + 1:02d}", "M")] = float(f"{whole}.{frac}")
    return pd.Series(found, dtype="float64").sort_index()


def parse_fred_csv(text: str) -> pd.Series:
    """Month -> value from a FRED graph CSV (observation_date,<id>) or the bundled copy (month,value)."""
    frame = pd.read_csv(pd.io.common.StringIO(text))
    values = pd.to_numeric(frame.iloc[:, 1], errors="coerce").to_numpy()
    months = pd.PeriodIndex(frame.iloc[:, 0].astype(str).str[:7], freq="M")
    series = pd.Series(values, index=months).dropna()
    return series[~series.index.duplicated(keep="last")].sort_index()


def parse_pmi_csv(text: str) -> pd.Series:
    """Month -> PMI from either the bundled file (month,pmi) or the source (Date,PMI,...)."""
    frame = pd.read_csv(pd.io.common.StringIO(text))
    month_col = "month" if "month" in frame.columns else "Date"
    value_col = "pmi" if "pmi" in frame.columns else "PMI"
    frame = frame[[month_col, value_col]].dropna()
    months = pd.PeriodIndex(frame[month_col].astype(str).str[:7], freq="M")
    series = pd.Series(pd.to_numeric(frame[value_col], errors="coerce").to_numpy(), index=months).dropna()
    return series[~series.index.duplicated(keep="last")].sort_index()


def merge_pmi(primary: pd.Series | None, fallback: pd.Series) -> pd.Series:
    """Source values win; months only in the bundled copy are kept."""
    if primary is None or primary.empty:
        return fallback.sort_index()
    return primary.combine_first(fallback).sort_index()


def index_vs_pmi(daily: pd.DataFrame, pmi: pd.Series, start: str = "2005-01") -> pd.DataFrame:
    """Month, index 1-year change (%) at month-end, PMI of that month (NaN until released)."""
    data = daily[["Date", "Close"]].copy()
    data["Month"] = data["Date"].dt.to_period("M")
    month_end = data.groupby("Month")["Close"].last()
    yoy = (month_end / month_end.shift(12) - 1) * 100
    frame = pd.DataFrame({"yoy": yoy, "pmi": pmi.reindex(yoy.index)})
    frame = frame[frame.index >= pd.Period(start, "M")].dropna(subset=["yoy"])
    return frame.rename_axis("Month").reset_index()


def lead_lag(frame: pd.DataFrame, max_lag: int = PMI_MAX_LAG) -> tuple[int, float] | None:
    """(lag, correlation) where the index's 1-year change lines up best with PMI
    `lag` months later. lag > 0 means the index moved first."""
    both = frame.dropna(subset=["yoy", "pmi"]).set_index("Month")
    if len(both) < 36:
        return None
    best = None
    for lag in range(-max_lag, max_lag + 1):
        later = both["pmi"].reindex(both.index + lag).to_numpy()
        corr = pd.Series(both["yoy"].to_numpy()).corr(pd.Series(later))
        if pd.notna(corr) and (best is None or corr > best[1]):
            best = (lag, float(corr))
    return best



# ── Volatility warning (the one daily reading with evidence on KOSPI) ──────────
# Checked on KOSPI 2004~2026: days when the last 20 days swung 2x+ the usual were
# followed by a 10%+ further fall within 3 months 45% of the time (any day: 20%).
# Trend (105/210-day lines) and multi-horizon returns showed little difference
# (24% / 22%), so they are not shown. Reference only; the weight is unchanged.
RISK_DAYS = 63              # ~3 months
RISK_DROP = -0.10           # "fell 10%+ further" = lowest close in the window <= -10%
RISK_HIGH = 2.0             # "very large" = 2x the usual swing


def swing_ratio(daily: pd.DataFrame) -> pd.Series:
    """Last-20-day volatility / usual (median 1-year volatility up to that day; no look-ahead)."""
    rets = daily["Close"].astype("float64").reset_index(drop=True).pct_change()
    yearly = rets.rolling(VOL_NORMAL_DAYS, min_periods=VOL_NORMAL_DAYS).std()
    usual = yearly.expanding(min_periods=1).median().where(yearly.notna())
    return rets.rolling(VOL_DAYS, min_periods=VOL_DAYS).std() / usual


def swing_risk(daily: pd.DataFrame) -> dict | None:
    """Today's swing ratio and what followed past 2x+ days in this same series."""
    close = daily["Close"].astype("float64").reset_index(drop=True)
    ratio = swing_ratio(daily)
    if ratio.notna().sum() < 500 or pd.isna(ratio.iloc[-1]):
        return None
    n = RISK_DAYS
    fwd = close.shift(-n) / close - 1
    worst = close[::-1].rolling(n, min_periods=n).min()[::-1].shift(-1) / close - 1
    done = pd.DataFrame({"r": ratio, "fwd": fwd, "worst": worst}).dropna()
    hot = done[done["r"] >= RISK_HIGH]
    rets = close.pct_change()
    day_now = float(rets.iloc[-VOL_DAYS:].abs().mean() * 100)
    last_year = rets.iloc[-VOL_NORMAL_DAYS:].std()
    return {
        "ratio": float(ratio.iloc[-1]),
        # the same 20 days against the last year only: low when the whole year has been this wild
        "ratio_1y": float(rets.iloc[-VOL_DAYS:].std() / last_year) if last_year else None,
        "day_now": day_now,                                    # average daily move, last 20 days (%)
        "day_usual": day_now / float(ratio.iloc[-1]),          # the same scaled to the usual swing
        "hot_days": int(len(hot)),
        "hot_drop": float((hot["worst"] <= RISK_DROP).mean() * 100) if len(hot) else None,
        "hot_avg": float(hot["fwd"].mean() * 100) if len(hot) else None,
        "base_drop": float((done["worst"] <= RISK_DROP).mean() * 100),
        "start": pd.Timestamp(daily["Date"].iloc[0]),
        "series": pd.DataFrame({"Date": daily["Date"].reset_index(drop=True), "ratio": ratio}),
    }


# ── Live trading-value ranking (Naver, during market hours) ───────────────────
# The daily scan (GitHub Actions) runs once after the close and often starts
# hours late, so the page ranks today's trading value itself while the market is
# open. Signals for these names still come from the scan (or are computed on tap).
NAVER_RANK_URL = "https://m.stock.naver.com/api/stocks/marketValue/{market}"
NAVER_HEADERS = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
                 "Referer": "https://m.stock.naver.com/"}
FUND_NAME = r"ETN|ETF|KODEX|TIGER|KBSTAR|RISE |ACE |SOL |HANARO|PLUS |KOSEF|ARIRANG"
KRX_OPEN, KRX_CLOSE = (9, 0), (15, 40)      # a little past 15:30 so the closing auction is caught


def krx_open_now(now: datetime | None = None) -> bool:
    now = (now or datetime.now(KST)).astimezone(KST)
    if not is_krx_trading_day(now.date()):
        return False
    return KRX_OPEN <= (now.hour, now.minute) < KRX_CLOSE


def _naver_page(market: str, page: int, size: int = 100) -> dict:
    resp = requests.get(NAVER_RANK_URL.format(market=market), params={"page": page, "pageSize": size},
                        headers=NAVER_HEADERS, timeout=12)
    resp.raise_for_status()
    return resp.json()


def parse_naver_stocks(items: list[dict], market: str) -> list[dict]:
    num = lambda v: pd.to_numeric(str(v).replace(",", ""), errors="coerce") if v is not None else np.nan
    return [{"code": str(it.get("itemCode") or "").zfill(6), "name": it.get("stockName") or "", "market": market,
             "end_type": str(it.get("stockEndType") or ""), "close": num(it.get("closePrice")),
             "change_pct": num(it.get("fluctuationsRatio")), "value_mil": num(it.get("accumulatedTradingValue")),
             "trade_time": str(it.get("localTradedAt") or "")} for it in items]


def live_top(n: int = 100, workers: int = 8) -> pd.DataFrame:
    """Today's stocks (no ETF/ETN) ranked by accumulated trading value, both markets."""
    from concurrent.futures import ThreadPoolExecutor
    rows = []
    for market in ("KOSPI", "KOSDAQ"):
        first = _naver_page(market, 1)
        rows += parse_naver_stocks(first.get("stocks") or [], market)
        pages = range(2, min(int(np.ceil((first.get("totalCount") or 0) / 100)), 40) + 1)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for payload in pool.map(lambda p: _naver_page(market, p), pages):
                rows += parse_naver_stocks(payload.get("stocks") or [], market)
    return rank_live(pd.DataFrame(rows), n)


def rank_live(frame: pd.DataFrame, n: int = 100) -> pd.DataFrame:
    if frame.empty:
        return frame
    fund = frame["end_type"].str.lower().isin({"etf", "etn"}) | frame["name"].str.contains(FUND_NAME, regex=True)
    frame = frame[~fund & (frame["code"].str.len() == 6)].dropna(subset=["value_mil"])
    frame = frame.sort_values("value_mil", ascending=False).drop_duplicates("code").head(n).reset_index(drop=True)
    frame.insert(0, "rank", range(1, len(frame) + 1))
    return frame
