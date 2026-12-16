"""Build the minimal stock search snapshot from reviewed official JSON/CSV files.

Never persist corporate contacts, addresses, or payment data. Inputs are
local exports supplied by an operator, not downloaded at query time.
"""
import argparse
import csv
from datetime import date
from pathlib import Path
import re
from io import StringIO
import json


HEADER = "symbol\tshort_name\tfull_name\tlisted_on\tissued_on"
PARTS = (
    ("TW", "上市日期", "twse_company_search.tsv"),
    ("TWO", "上櫃日期", "tpex_company_search.tsv"),
)


def parse_day(text, *, roc=False):
    try:
        digits = str(text).strip()
        if len(digits) != (7 if roc else 8) or not digits.isascii() or not digits.isdecimal():
            raise ValueError()
        return date(int(digits[:-4])+(1911 if roc else 0),int(digits[-4:-2]),int(digits[-2:]))
    except (TypeError, ValueError) as error:
        raise ValueError("無法核對交易所日期") from error


def build(rows, market, listing_key, *, fund=False):
    if not isinstance(rows, list) or not 100 <= len(rows) <= 5000:
        raise ValueError("交易所報表筆數異常")
    output = {}
    for row in rows:
        code = str(row["基金代號" if fund else "公司代號"]).strip()
        rule = r"00[0-9]{2,4}[A-Z]?" if fund else r"[0-9]{4,6}"
        if not re.fullmatch(rule, code) or code in output:
            raise ValueError("交易所代碼無法核對或有重複列")
        names = tuple(row[k].strip() for k in (("基金簡稱", "基金中文名稱") if fund else ("公司簡稱", "公司名稱")))
        if any(not n or len(n) > 100 or any(ord(ch)<32 for ch in n) for n in names):
            raise ValueError("公司名稱欄位無法核對")
        traded, issued = parse_day(row[listing_key], roc=fund), parse_day(row["出表日期"], roc=True)
        if traded <= issued:
            output[code] = (f"{code}.{market}", *names, traded.isoformat(), issued.isoformat())
    if len(output) < 100:
        raise ValueError("上市／上櫃期別不完整")
    return HEADER + "\n" + "".join("\t".join(row) + "\n" for _, row in sorted(output.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--twse-json", type=Path, required=True)
    parser.add_argument("--tpex-csv", type=Path, required=True)
    parser.add_argument("--twse-etf-json", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    rows = (json.loads(args.twse_json.read_text(encoding="utf-8-sig")),
            list(csv.DictReader(StringIO(args.tpex_csv.read_text(encoding="utf-8-sig")))))
    snapshots = [(path, build(table, market, key)) for table,(market,key,path) in zip(rows,PARTS,strict=True)]
    funds = json.loads(args.twse_etf_json.read_text(encoding="utf-8-sig"))
    snapshots.append(("twse_etf_search.tsv", build(funds, "TW", "上市日期", fund=True)))
    for path, text in snapshots:
        (args.out_dir/path).write_text(text,encoding="utf-8")


if __name__ == "__main__":
    main()
