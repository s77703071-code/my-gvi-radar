"""Read date-specific TWSE announcements to reconcile reference sessions."""

from datetime import date
import re

import requests


HOLIDAY_URL = "https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule"
# The annual TWSE schedule does not reliably include unplanned closures.
# Market-specific, dated exceptions require published evidence; vendor gaps
# alone never qualify. Taiwan public-agency shutdown closes the TWSE market
# under the exchange's natural disaster rule (also reflected in TPEx reports).
VERIFIED_EMERGENCY_CLOSURES = {
    date(2026, 7, 10): (
        "https://eoc.gov.taipei/News/Detail/918?MenuId=51",  # Typhoon Bavi, full Taipei shutdown
        "https://www.twse.com.tw/zh/products/system/trading.html",  # market closure rule
    ),
    date(2026, 10, 23): (
        "https://eoc.gov.taipei/News/Detail/1593",  # Typhoon Champi, Taipei shutdown
        "https://www.twsa.org.tw/F01/F011.html",  # TWSE trading closure and settlement postponement
    ),
}
HOLIDAY_NAMES = {
    "中華民國開國紀念日", "和平紀念日", "兒童節", "民族掃墓節", "兒童節及民族掃墓節",
    "勞動節", "端午節", "中秋節", "國慶日", "農曆除夕", "農曆除夕前一日",
    "農曆春節", "農曆除夕及春節", "孔子誕辰紀念日/ 教師節", "行憲紀念日",
    "臺灣光復暨金門古寧頭大捷紀念日",
}


def parse_twse_calendar(report, year):
    if (not isinstance(report, dict) or report.get("stat") != "ok" or report.get("date") != f"{year}0101"
            or report.get("fields") != ["日期", "名稱", "說明"]
            or not isinstance(report.get("data"), list) or len(report["data"]) != report.get("total")):
        raise ValueError(f"證交所 {year} 年開休市報表無法核對。")
    closures, settlement_only, visited = set(), set(), set()
    for row in report["data"]:
        if not isinstance(row, list) or len(row) != 3 or not all(isinstance(value, str) for value in row):
            raise ValueError("證交所開休市報表欄位改變。")
        trading_date = date.fromisoformat(row[0])
        if trading_date.year != year or trading_date in visited:
            raise ValueError("證交所開休市報表日期歸屬不符。")
        visited.add(trading_date)
        name, notes = row[1:]
        date_prefix = f"{trading_date.month}月{trading_date.day}日"
        ledger_only = name.startswith("市場無交易，僅辦理結算交割") or notes.strip().startswith(
            date_prefix + "市場無交易，僅辦理結算交割"
        )
        if ledger_only:
            settlement_only.add(trading_date)
        if (name.startswith("市場無交易") or notes.strip().startswith(date_prefix + "市場無交易")
                or (name in HOLIDAY_NAMES and re.search("放假|補假|休市", notes))):
            closures.add(trading_date)
    if len(visited) < 10 or date(year, 1, 1) not in closures:
        raise ValueError("證交所開休市報表缺少年度資料。")
    return closures, settlement_only


def parse_twse_closures(report, year):
    return parse_twse_calendar(report, year)[0]


def read_twse_calendar(start, through):
    dates, settlement_only = set(), set()
    urls = []
    for year in range(start.year, through.year + 1):
        try:
            response = requests.get(HOLIDAY_URL, params={"response": "json", "date": str(year)},
                                    timeout=(3, 8), allow_redirects=False)
            if response.status_code != 200:
                raise ValueError("TWSE calendar response was unsuccessful")
            closed, settlement = parse_twse_calendar(response.json(), year)
            dates.update(closed)
            settlement_only.update(settlement)
            urls.append(response.url)
        except (requests.RequestException, ValueError) as error:
            raise ValueError(f"證交所 {year} 年開休市資料暫時無法核對。") from error
    for day, evidence in VERIFIED_EMERGENCY_CLOSURES.items():
        if start <= day <= through:
            dates.add(day)
            settlement_only.discard(day)
            urls.extend(evidence)
    return (sorted(day for day in dates if start <= day <= through),
            sorted(day for day in settlement_only if start <= day <= through), urls)


def read_twse_closures(start, through):
    dates, _, urls = read_twse_calendar(start, through)
    return dates, urls
