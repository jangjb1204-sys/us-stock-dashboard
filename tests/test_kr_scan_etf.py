"""ETF market filter scope in the daily scan. Run: python -m pytest tests/test_kr_scan_etf.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.argv = sys.argv[:1]          # the scan reads its output folder from argv
import kr_top100_scan as scan  # noqa: E402


def test_korean_sector_and_single_stock_etfs_use_the_index_filter():
    for name in ("TIGER 코리아휴머노이드로봇산업", "KODEX 반도체", "KODEX 은행", "TIGER 200 금융",
                 "KODEX 미디어&엔터", "KODEX SK하이닉스단일종목레버리지", "SOL AI반도체소부장"):
        assert scan.domestic_market(name) == "KOSPI", name
    assert scan.domestic_market("KODEX 코스닥150 IT") == "KOSDAQ"


def test_overseas_etfs_are_not_filtered_by_korean_indexes():
    for name in ("TIGER 미국S&P500", "KODEX 미국나스닥100", "TIGER 미국필라델피아반도체나스닥",
                 "KODEX 골드선물(H)", "TIGER 차이나전기차SOLACTIVE", "KODEX 일본TOPIX100", "ACE 글로벌반도체TOP4"):
        assert scan.domestic_market(name) is None, name
