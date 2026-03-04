"""
주식 가격 + 신주인수권 증서 가격 크롤링 & 플롯
=============================================
실행 전 설치:
    pip install FinanceDataReader requests beautifulsoup4 pandas matplotlib lxml

사용법:
    1. STOCK_CODE와 WARRANT_CODE를 본인 종목에 맞게 수정
    2. python crawl_and_plot.py

신주인수권 증서 코드 찾는 법:
    - 네이버 금융 → 해당 회사 검색 → '관련 종목'에 신주인수권증서 표시됨
    - 보통 6자리 숫자 코드 (예: 삼성전자우 005935)
    - 코드가 알파벳 포함인 경우 (예: 00593K) 네이버 URL에서 확인
"""

import time
import sys
import requests
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from bs4 import BeautifulSoup

try:
    import FinanceDataReader as fdr
    FDR_AVAILABLE = True
except ImportError:
    FDR_AVAILABLE = False
    print("[경고] FinanceDataReader 없음. Naver 직접 크롤링으로 대체합니다.")
    print("       pip install FinanceDataReader  으로 설치 권장\n")


# ──────────────────────────────────────────────
# 설정: 여기만 바꾸면 됨
# ──────────────────────────────────────────────
STOCK_CODE   = "005930"   # 예: 삼성전자
WARRANT_CODE = "00593K"   # 예: 해당 회사의 신주인수권 증서 코드 (네이버 금융에서 확인)
START_DATE   = "2024-01-01"
END_DATE     = None        # None이면 오늘까지


# ──────────────────────────────────────────────
# 방법 1: FinanceDataReader (권장, 가장 간단)
# ──────────────────────────────────────────────
def fetch_fdr(code: str, start: str, end=None) -> pd.DataFrame:
    """FinanceDataReader로 가격 데이터 수집"""
    df = fdr.DataReader(code, start, end)
    df = df[["Close"]].copy()
    df.index = pd.to_datetime(df.index)
    df = df.dropna()
    return df


# ──────────────────────────────────────────────
# 방법 2: 네이버 금융 직접 크롤링 (FDR 없거나 실패 시 대체)
# ──────────────────────────────────────────────
NAVER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com",
}


def fetch_naver_json(code: str, start: str, end=None) -> pd.DataFrame:
    """
    네이버 금융 숨겨진 JSON API 활용 (일봉 데이터).
    timeframe: day / week / month
    """
    url = (
        f"https://fchart.stock.naver.com/sise.nhn"
        f"?symbol={code}&timeframe=day&count=500&requestType=0"
    )
    resp = requests.get(url, headers=NAVER_HEADERS, timeout=10)
    resp.raise_for_status()

    # XML/JSON 혼합 응답 파싱
    soup = BeautifulSoup(resp.text, "lxml-xml")
    items = soup.find_all("item")
    if not items:
        raise ValueError(f"[{code}] 네이버 JSON 응답에 데이터 없음. 코드 확인 필요.")

    records = []
    for item in items:
        raw = item.get("data", "")
        parts = raw.split("|")
        if len(parts) >= 5:
            date_str, _open, _high, _low, close_str, *_ = parts
            try:
                records.append({
                    "date": pd.to_datetime(date_str, format="%Y%m%d"),
                    "Close": int(close_str),
                })
            except (ValueError, TypeError):
                continue

    df = pd.DataFrame(records).set_index("date").sort_index()

    start_dt = pd.to_datetime(start)
    df = df[df.index >= start_dt]
    if end:
        df = df[df.index <= pd.to_datetime(end)]

    return df


def fetch_naver_table(code: str, start: str, pages: int = 10) -> pd.DataFrame:
    """
    네이버 금융 일별 시세 HTML 테이블 크롤링.
    신주인수권 증서처럼 JSON API가 없는 종목에 사용.
    """
    start_dt = pd.to_datetime(start)
    records = []

    for page in range(1, pages + 1):
        url = f"https://finance.naver.com/item/sise_day.naver?code={code}&page={page}"
        resp = requests.get(url, headers=NAVER_HEADERS, timeout=10)
        resp.encoding = "euc-kr"
        soup = BeautifulSoup(resp.text, "html.parser")

        table = soup.find("table", {"class": "type2"})
        if table is None:
            break

        rows = table.find_all("tr")
        page_oldest = None

        for row in rows:
            cols = row.find_all("td")
            if len(cols) < 2:
                continue
            date_text  = cols[0].text.strip()
            close_text = cols[1].text.strip().replace(",", "")
            if not date_text or not close_text:
                continue
            try:
                date  = pd.to_datetime(date_text)
                close = int(close_text)
                records.append({"date": date, "Close": close})
                page_oldest = date
            except (ValueError, TypeError):
                continue

        # 요청 기간보다 오래된 페이지면 중단
        if page_oldest and page_oldest < start_dt:
            break

        time.sleep(0.3)   # 서버 부하 방지

    if not records:
        raise ValueError(f"[{code}] 네이버 테이블에서 데이터를 가져오지 못했습니다.")

    df = (
        pd.DataFrame(records)
        .set_index("date")
        .sort_index()
    )
    df = df[df.index >= start_dt]
    return df


# ──────────────────────────────────────────────
# 통합 수집 함수
# ──────────────────────────────────────────────
def fetch(code: str, label: str, start: str, end=None) -> pd.DataFrame:
    """FDR → 네이버 JSON → 네이버 HTML 순서로 시도"""
    print(f"[{label}] 데이터 수집 중... (코드: {code})")

    if FDR_AVAILABLE:
        try:
            df = fetch_fdr(code, start, end)
            print(f"  ✓ FinanceDataReader 성공 ({len(df)}일)")
            return df
        except Exception as e:
            print(f"  ✗ FDR 실패: {e}")

    try:
        df = fetch_naver_json(code, start, end)
        print(f"  ✓ 네이버 JSON API 성공 ({len(df)}일)")
        return df
    except Exception as e:
        print(f"  ✗ 네이버 JSON 실패: {e}")

    try:
        df = fetch_naver_table(code, start, pages=20)
        print(f"  ✓ 네이버 HTML 크롤링 성공 ({len(df)}일)")
        return df
    except Exception as e:
        print(f"  ✗ 네이버 HTML 실패: {e}")
        raise RuntimeError(f"[{label}] 모든 수집 방법 실패. 코드({code}) 확인 필요.")


# ──────────────────────────────────────────────
# 플롯
# ──────────────────────────────────────────────
def plot(stock_df: pd.DataFrame, warrant_df: pd.DataFrame,
         stock_code: str, warrant_code: str):
    """주식 & 신주인수권 증서 가격을 듀얼 Y축으로 플롯"""

    fig, ax1 = plt.subplots(figsize=(14, 6))

    # 주식 (왼쪽 Y축)
    color_stock = "#1f77b4"
    ax1.set_xlabel("날짜", fontsize=12)
    ax1.set_ylabel(f"주가 [{stock_code}] (원)", color=color_stock, fontsize=12)
    ax1.plot(stock_df.index, stock_df["Close"],
             color=color_stock, linewidth=1.8, label=f"주식 {stock_code}")
    ax1.tick_params(axis="y", labelcolor=color_stock)
    ax1.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{int(x):,}"))

    # 신주인수권 (오른쪽 Y축)
    ax2 = ax1.twinx()
    color_warrant = "#d62728"
    ax2.set_ylabel(f"신주인수권 [{warrant_code}] (원)", color=color_warrant, fontsize=12)
    ax2.plot(warrant_df.index, warrant_df["Close"],
             color=color_warrant, linewidth=1.8, linestyle="--",
             label=f"신주인수권 {warrant_code}")
    ax2.tick_params(axis="y", labelcolor=color_warrant)
    ax2.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{int(x):,}"))

    # 날짜 포맷
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    ax1.xaxis.set_major_locator(mdates.MonthLocator())
    fig.autofmt_xdate(rotation=30)

    # 범례 합치기
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="upper left", fontsize=10)

    plt.title(f"주식 vs 신주인수권 증서 가격 비교\n({START_DATE} ~ {'오늘' if END_DATE is None else END_DATE})",
              fontsize=14, pad=15)
    plt.tight_layout()
    plt.savefig("stock_warrant_plot.png", dpi=150)
    print("\n그래프 저장 완료: stock_warrant_plot.png")
    plt.show()


# ──────────────────────────────────────────────
# 메인
# ──────────────────────────────────────────────
def main():
    stock_df   = fetch(STOCK_CODE,   "주식",         START_DATE, END_DATE)
    warrant_df = fetch(WARRANT_CODE, "신주인수권증서", START_DATE, END_DATE)

    if stock_df.empty:
        sys.exit(f"[오류] 주식({STOCK_CODE}) 데이터가 비어 있습니다.")
    if warrant_df.empty:
        sys.exit(f"[오류] 신주인수권({WARRANT_CODE}) 데이터가 비어 있습니다.")

    print(f"\n주식 데이터: {stock_df.index[0].date()} ~ {stock_df.index[-1].date()}, {len(stock_df)}일")
    print(f"신주인수권 데이터: {warrant_df.index[0].date()} ~ {warrant_df.index[-1].date()}, {len(warrant_df)}일")

    plot(stock_df, warrant_df, STOCK_CODE, WARRANT_CODE)


if __name__ == "__main__":
    # matplotlib 한글 폰트 (선택사항, Linux 환경)
    try:
        plt.rcParams["font.family"] = "NanumGothic"
    except Exception:
        plt.rcParams["font.family"] = "DejaVu Sans"

    main()
