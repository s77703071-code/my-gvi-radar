"""Collect filing-time financial inputs from the SEC EDGAR XBRL public feeds."""

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
import json
import re
from time import monotonic
from zoneinfo import ZoneInfo

import requests


EDGAR_DATA = "https://data.sec.gov"
EDGAR_ARCHIVE = "https://www.sec.gov/Archives/edgar/data"
EDGAR_TIME = ZoneInfo("America/New_York")
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
DOCUMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,149}\.(?:htm|html)")
CONTACT = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FORMS = frozenset(("10-K","10-Q","10-K/A","10-Q/A"))
SUBMISSION_FIELDS = ("accessionNumber","filingDate","reportDate","acceptanceDateTime","form","primaryDocument")
MAX_HISTORICAL_FILES = 8
CONCEPTS = {
    "StockholdersEquity":("equity","USD",False),
    "CommonStockSharesOutstanding":("shares_outstanding","shares",False),
    "NetIncomeLoss":("net_income","USD",True),
    "NetCashProvidedByUsedInOperatingActivities":("operating_cash_flow","USD",True),
    "PaymentsToAcquirePropertyPlantAndEquipment":("capital_expenditures","USD",True),
    "EntityCommonStockSharesOutstanding":("cover_shares_outstanding","shares",False),
}


@dataclass(frozen=True)
class EdgarReport:
    accession: str
    form: str
    filing_date: date
    report_date: date
    accepted_at: datetime
    source: str

    @property
    def available_at(self):
        filing_day = datetime.combine(self.filing_date,time.min,EDGAR_TIME).astimezone(timezone.utc)
        return max(self.accepted_at,filing_day)


@dataclass(frozen=True)
class EdgarFact:
    report: EdgarReport
    field: str
    concept: str
    unit: str
    start: date | None
    end: date
    value: Decimal


def normalize_cik(value):
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,10}",text) or int(text)==0:
        raise ValueError("無法辨識 SEC 申報公司的 CIK。")
    return text.zfill(10)


def read_reports(cik, submissions):
    cik = normalize_cik(cik)
    if normalize_cik(submissions.get("cik"))!=cik:
        raise ValueError("SEC 申報清單的公司識別與指定 CIK 不一致。")
    return _reports_from_columns(cik,submissions["filings"]["recent"])


def _reports_from_columns(cik, columns):
    if not isinstance(columns,dict) or not all(name in columns for name in SUBMISSION_FIELDS):
        raise ValueError("SEC 申報清單欄位不齊。")
    entries = [columns[name] for name in SUBMISSION_FIELDS]
    if any(not isinstance(item,list) for item in entries) or len({len(item) for item in entries})!=1:
        raise ValueError("SEC 申報清單欄位不齊。")
    reports = {}
    for accession,filed,period,stamp,form,document in zip(*entries,strict=True):
        if not all(isinstance(item,str) for item in (accession,filed,period,stamp,form,document)) or form not in FORMS:
            continue
        if not ACCESSION.fullmatch(accession) or not DOCUMENT.fullmatch(document):
            continue
        try:
            accepted = datetime.fromisoformat(stamp)
            filing_day,report_day = date.fromisoformat(filed),date.fromisoformat(period)
        except ValueError:
            continue
        if accepted.tzinfo is None or accepted.utcoffset() is None or report_day>filing_day:
            continue
        if accepted.astimezone(EDGAR_TIME).date()<report_day:
            continue
        url = f"{EDGAR_ARCHIVE}/{int(cik)}/{accession.replace('-','')}/{document}"
        report = EdgarReport(accession,form,filing_day,report_day,accepted.astimezone(timezone.utc),url)
        if accession in reports and reports[accession]!=report:
            raise ValueError("SEC 申報識別有重複且相互衝突的公開時間。")
        reports[accession] = report
    return reports


def _fact_rows(company_facts):
    facts = company_facts.get("facts",{})
    for concept,(field,unit,duration) in CONCEPTS.items():
        namespace = facts.get("dei" if field=="cover_shares_outstanding" else "us-gaap",{})
        entries = namespace.get(concept,{}).get("units",{}).get(unit,[])
        if not isinstance(entries,list):
            raise ValueError("SEC XBRL 科目格式無法核對。")
        for row in entries:
            if isinstance(row,dict):
                yield concept,field,unit,duration,row


def read_facts(cik, company_facts, reports, *, observed_at):
    cik = normalize_cik(cik)
    if normalize_cik(company_facts.get("cik"))!=cik:
        raise ValueError("SEC XBRL 的公司識別與指定 CIK 不一致。")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("財報觀察時間須含時區。")
    observed = {}
    conflicts = set()
    for concept,field,unit,duration,row in _fact_rows(company_facts):
        report = reports.get(row.get("accn"))
        if (report is None or report.available_at>observed_at or row.get("form")!=report.form
                or row.get("filed")!=report.filing_date.isoformat()):
            continue
        try:
            end = date.fromisoformat(row["end"])
            start = date.fromisoformat(row["start"]) if duration else None
            value = Decimal(str(row["val"]))
        except (KeyError,TypeError,ValueError,InvalidOperation):
            continue
        if field == "cover_shares_outstanding":
            valid_day = report.report_date <= end <= min(
                report.filing_date, report.accepted_at.astimezone(EDGAR_TIME).date(),
            )
        else:
            valid_day = end<=report.report_date
        if (not value.is_finite() or not valid_day
                or (duration and start>=end)
                or (not duration and "start" in row)
                or (unit=="shares" and (value<=0 or value!=value.to_integral_value()))):
            continue
        fact = EdgarFact(report,field,concept,unit,start,end,value)
        key = (report.accession,field,start,end)
        if key in observed and observed[key].value!=value:
            conflicts.add(key)
        observed[key] = fact
    return tuple(sorted((fact for key,fact in observed.items() if key not in conflicts),
                        key=lambda fact:(fact.report.available_at,fact.report.accession,
                                         fact.field,fact.end,fact.start or date.min)))


def _read_feed(path, contact, fetch):
    with fetch(EDGAR_DATA+path,headers={"User-Agent":f"ZhengXu market data {contact}","Accept":"application/json"},
               timeout=(5,20),allow_redirects=False,stream=True) as response:
        if response.status_code!=200 or "application/json" not in response.headers.get("Content-Type","").lower():
            raise ValueError("SEC 公開資料目前無法驗證。")
        payload = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            payload.extend(chunk)
            if len(payload)>24_000_000:
                raise ValueError("SEC 公開資料超過這次可處理的大小。")
    result = json.loads(payload,parse_float=Decimal)
    if not isinstance(result,dict):
        raise ValueError("SEC 公開資料格式無法辨識。")
    return result


def _verify_issuer(cik, symbol, submissions):
    tickers = submissions.get("tickers")
    if (normalize_cik(submissions.get("cik"))!=cik or not isinstance(tickers,list)
            or not any(isinstance(value,str) and value.upper().replace(".","-")==symbol for value in tickers)):
        raise ValueError("SEC 申報公司未能和本次核准的股票代碼核對。")


def _archived_reports(cik, manifest, facts, recent, *, observed_at, load):
    uncovered = {}
    for _,_,_,_,row in _fact_rows(facts):
        accession, filed = row.get("accn"), row.get("filed")
        if (not isinstance(accession,str) or not ACCESSION.fullmatch(accession)
                or accession in recent or row.get("form") not in FORMS or not isinstance(filed,str)):
            continue
        try:
            day = date.fromisoformat(filed)
        except ValueError:
            continue
        if day <= observed_at.astimezone(EDGAR_TIME).date():
            uncovered.setdefault(day,set()).add(accession)
    if not uncovered:
        return {}
    if not isinstance(manifest,list):
        raise ValueError("SEC 歷史申報索引清單無法核對。")

    files = {}
    for item in manifest:
        if not isinstance(item,dict):
            raise ValueError("SEC 歷史申報索引項目格式不符。")
        name = item.get("name")
        if not isinstance(name,str) or not re.fullmatch(rf"CIK{cik}-submissions-[0-9]{{3,6}}\.json",name):
            raise ValueError("SEC 歷史申報索引檔名與指定公司不一致。")
        try:
            start,end = date.fromisoformat(item["filingFrom"]),date.fromisoformat(item["filingTo"])
        except (KeyError,TypeError,ValueError) as error:
            raise ValueError("SEC 歷史申報索引缺少可核對的日期範圍。") from error
        if end < start or (name in files and files[name] != (start,end)):
            raise ValueError("SEC 歷史申報索引日期順序不一致。")
        files[name] = start,end
    required = [(name,start,end) for name,(start,end) in files.items()
                if any(start<=day<=end for day in uncovered)]
    if len(required)>MAX_HISTORICAL_FILES:
        raise ValueError("本次財報所需的歷史索引超出工作容量。")
    reports = {}
    deadline = monotonic()+120
    for name,start,end in sorted(required):
        if monotonic()>=deadline:
            raise ValueError("SEC 歷史申報索引核對逾時。")
        page = _reports_from_columns(cik,load(f"/submissions/{name}"))
        for identifier,report in page.items():
            if not start<=report.filing_date<=end:
                raise ValueError("歷史申報文件日期與 SEC 索引範圍不一致。")
            existing = recent.get(identifier) or reports.get(identifier)
            if existing is not None and existing!=report:
                raise ValueError("同一 SEC 申報文件的索引版本不一致。")
            if identifier in uncovered.get(report.filing_date,()):
                reports[identifier]=report
    return reports


def read_company_financials(cik, contact, *, observed_at, fetch=requests.get, expected_symbol=None):
    """Read current and relevant older EDGAR filings with the operator's declared public contact."""
    cik = normalize_cik(cik)
    if not isinstance(contact,str) or len(contact)>180 or not CONTACT.fullmatch(contact):
        raise ValueError("請設定本服務用於 SEC 公開查詢的聯絡信箱。")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("財報觀察時間須含時區。")
    submissions = _read_feed(f"/submissions/CIK{cik}.json",contact,fetch)
    if expected_symbol is not None:
        _verify_issuer(cik,expected_symbol,submissions)
    facts = _read_feed(f"/api/xbrl/companyfacts/CIK{cik}.json",contact,fetch)
    if normalize_cik(facts.get("cik"))!=cik:
        raise ValueError("SEC XBRL 的公司識別與指定 CIK 不一致。")
    recent = read_reports(cik,submissions)
    archived = _archived_reports(cik,submissions["filings"].get("files",[]),facts,recent,
                                observed_at=observed_at,load=lambda path:_read_feed(path,contact,fetch))
    return read_facts(cik,facts,recent|archived,observed_at=observed_at)
