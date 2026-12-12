"""Collect dated TWSE distribution evidence for virtual competition holdings."""

import argparse
from base64 import b64encode
from datetime import date
from decimal import Decimal
from hashlib import sha256
import os
import re
import subprocess
from uuid import UUID

import requests

from .backtest_execution import NUMBER
from .competition_short_closeout_worker import _psql
from .research_strategy_evidence import json_bytes
from .taiwan_cash_distributions import FIELDS, SOURCE, _roc


SYMBOL = re.compile(r"[1-9][0-9]{3}\.TW")
ISSUER = re.compile(r"[0-9]{4,6}[A-Z]?")
NO_REPORT_ROWS = "很抱歉，沒有符合條件的資料!"
PENDING = "select gvi_competition_private.pending_short_distributions(:'limit'::integer);"
SUBMIT = """
select gvi_competition_private.submit_short_distributions(
    :'day'::date,:'evidence',convert_from(decode(:'items','base64'),'UTF8')::jsonb
);
"""
COMPENSATION = """
select gvi_competition_private.post_live_short_compensation(:'limit'::integer,nullif(:'cursor','')::uuid);
"""


def twse_short_distribution_rows(report, day, symbols):
    if (not isinstance(report,dict) or not symbols or len(symbols)>50 or len(set(symbols)) != len(symbols)
            or any(not isinstance(symbol,str) or not SYMBOL.fullmatch(symbol) for symbol in symbols)):
        raise ValueError("除權息日期與標的資料無法核對。")
    company_events = {}
    if report == {"stat":NO_REPORT_ROWS}:
        rows = ()
    else:
        fields, rows = report.get("fields"), report.get("data")
        expected_title = f"{_roc(day)} 至 {_roc(day)} 除權除息計算結果表"
        if (report.get("stat") != "OK" or report.get("title") != expected_title
                or not isinstance(fields,list) or tuple(fields[:len(FIELDS)]) != FIELDS
                or not isinstance(rows,list) or not 1 <= len(rows) <= 10000):
            raise ValueError("除權息報表未能核對當日日期或欄位。")
        targets = {symbol[:-3] for symbol in symbols}
        seen = set()
        for row in rows:
            if (not isinstance(row,list) or len(row) != len(fields)
                    or any(not isinstance(row[index],str) for index in (0,1,5,6))
                    or row[0].strip() != _roc(day) or not ISSUER.fullmatch(row[1].strip())
                    or row[1].strip() in seen):
                raise ValueError("除權息報表日期、上市代碼或筆數無法核對。")
            code, kind = row[1].strip(),row[6].strip()
            seen.add(code)
            if code not in targets:
                continue
            amount = row[5].strip()
            if kind == "息" and NUMBER.fullmatch(amount):
                amount_per_share = Decimal(amount.replace(",",""))
                if 0 < amount_per_share < 1_000_000_000 and amount_per_share.as_tuple().exponent >= -8:
                    company_events[code] = ("cash", format(amount_per_share,"f"))
                    continue
            if kind in ("權","權息"):
                company_events[code] = ("other",None)
            else:
                raise ValueError("上市標的的除權息類型或現金金額無法核對。")
    items = []
    for symbol in symbols:
        kind,per_share = company_events.get(symbol[:-3],("none","0"))
        items.append({"symbol":symbol,"kind":kind,"per_share":per_share})
    return sha256(json_bytes(report)).hexdigest(),items


def read_short_distributions(day):
    value = day.strftime("%Y%m%d")
    try:
        response = requests.get(SOURCE,params={"response":"json","startDate":value,"endDate":value},
                                timeout=(3,8),allow_redirects=False)
        if response.status_code != 200:
            raise ValueError("TWSE report unavailable")
        return response.json()
    except (requests.RequestException,ValueError) as error:
        raise ValueError("目前無法取得證交所當日除權息報表。") from error


def collect_short_distributions(limit, *, execute=_psql, read=read_short_distributions):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid distribution batch size")
    pending = execute(PENDING,{"limit":limit})
    if (not isinstance(pending,dict) or not isinstance(pending.get("symbols"),list)
            or len(pending["symbols"])>limit):
        raise ValueError("Invalid distribution task")
    day = date.fromisoformat(pending["day"])
    symbols = pending["symbols"]
    if not symbols:
        return 0
    evidence,items = twse_short_distribution_rows(read(day),day,symbols)
    payload = b64encode(json_bytes(items)).decode()
    inserted = execute(SUBMIT,{"day":day.isoformat(),"evidence":evidence,"items":payload})
    if type(inserted) is not int or not 0 <= inserted <= len(symbols):
        raise ValueError("Invalid distribution acknowledgement")
    return inserted


def post_intraday_compensation(limit, *, execute=_psql):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Invalid compensation batch size")
    cursor = ""
    posted = awaiting = 0
    for _ in range(4):
        page = execute(COMPENSATION,{"limit":limit,"cursor":cursor})
        if not isinstance(page,dict):
            raise ValueError("Invalid live compensation acknowledgement")
        examined,completed,needed = (page.get(field) for field in (
            "accounts_examined","accounts_posted","accounts_awaiting_evidence",
        ))
        if (any(type(value) is not int or value<0 for value in (examined,completed,needed))
                or examined>limit or completed+needed!=examined):
            raise ValueError("Invalid live compensation counts")
        posted += completed
        awaiting += needed
        continuation = page.get("next_after_account")
        if continuation is None:
            return posted,awaiting,False
        next_cursor = str(UUID(continuation))
        if examined != limit or (cursor and next_cursor<=cursor):
            raise ValueError("Live compensation cursor did not advance")
        cursor = next_cursor
    return posted,awaiting,True


def main():
    parser = argparse.ArgumentParser(description="核對模擬競賽需要的臺灣公開除權息證據。")
    parser.add_argument("--limit",type=int,default=25)
    parser.add_argument("--compensation",action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 50:
        parser.error("批次上限須為 1 至 50 檔。")
    if not os.environ.get("PGHOST") or os.environ.get("PGSSLMODE") != "verify-full":
        parser.error("請使用已核對憑證與專用角色的連線。")
    try:
        if args.compensation:
            posted,awaiting,deferred = post_intraday_compensation(args.limit)
            print(f"完成 {posted} 個帳本的當日補償，待證據 {awaiting} 個帳本，續掃 {int(deferred)}。")
        else:
            count = collect_short_distributions(args.limit)
            print(f"本批封存 {count} 筆模擬競賽除權息證據。")
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        print("當日除權息資料查核未能完成。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
