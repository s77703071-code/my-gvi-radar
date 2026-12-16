"""Public price feeds limited to the licensed TWSE daily dataset and its archived copies."""
from datetime import date
from io import StringIO
from pathlib import Path
import re

import pandas as pd
import requests
import streamlit as st

CSV_URL="https://www.twse.com.tw/exchangeReport/STOCK_DAY_ALL?response=open_data"
DATASET="https://data.gov.tw/dataset/11549"
LICENSE="https://data.gov.tw/license"
COLS={"開盤價":"Open","最高價":"High","最低價":"Low","收盤價":"Close","成交股數":"Volume"}
ARCHIVE=Path(__file__).resolve().parents[1]/"assets"/"guest_ohlcv_archive"
LIMIT=500_000


def parse_open_data(content, codes):
    if not isinstance(content,bytes) or not 1 <= len(content) <= LIMIT:
        raise ValueError("Unexpected open data size")
    frame=pd.read_csv(StringIO(content.decode("utf-8-sig")),dtype=str)
    fields={"日期","證券代號",*COLS}
    if not fields.issubset(frame.columns) or len(frame)>3500:
        raise ValueError("Unexpected open data schema")
    days=frame["日期"].str.strip()
    if len(set(days))!=1 or not re.fullmatch(r"[0-9]{7}", str(days.iloc[0])):
        raise ValueError("Unexpected open data day")
    roc=days.iloc[0]
    day=date(int(roc[:3])+1911,int(roc[3:5]),int(roc[5:]))
    subset=frame.loc[frame["證券代號"].str.strip().isin(codes),["證券代號",*COLS]].copy()
    subset["證券代號"]=subset["證券代號"].str.strip()
    if subset["證券代號"].duplicated().any():
        raise ValueError("Duplicate listed code")
    subset=subset.rename(columns=COLS).set_index("證券代號")
    for name in COLS.values():
        subset[name]=pd.to_numeric(subset[name].str.replace(",","",regex=False),errors="coerce")
    return day,subset


@st.cache_data(ttl=900,max_entries=2,show_spinner=False)
def read_twse_public(codes, not_after):
    """No user-specified URLs, keys or files. A dated local archive is optional."""
    day_limit=date.fromisoformat(not_after)
    observations={}
    if ARCHIVE.is_dir():
        for path in sorted(ARCHIVE.iterdir(),reverse=True)[:270]:
            if (not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.csv",path.name) or path.is_symlink()
                    or not path.is_file() or path.stat().st_size > LIMIT):
                continue
            try:
                day,rows=parse_open_data(path.read_bytes(),codes)
                if day.isoformat()!=path.stem or day>day_limit:
                    continue
            except (ValueError,OSError,UnicodeError):
                continue
            observations[day]=rows
    try:
        with requests.get(CSV_URL,timeout=(3,6),allow_redirects=False,stream=True) as reply:
            if reply.status_code != 200:
                raise ValueError("Open data unavailable")
            content=bytearray()
            for chunk in reply.iter_content(chunk_size=16_384):
                content.extend(chunk)
                if len(content)>LIMIT:
                    raise ValueError("Open data size exceeded")
        day,rows=parse_open_data(bytes(content),codes)
        if day<=day_limit:
            observations[day]=rows
    except (ValueError,OSError,requests.RequestException):
        pass
    columns=list(COLS.values())
    result={}
    for code in codes:
        days,rows=[],[]
        for day,table in sorted(observations.items()):
            if code in table.index:
                days.append(day)
                rows.append(table.loc[code].tolist())
        result[code+".TW"]=pd.DataFrame(rows,index=pd.DatetimeIndex(days),columns=columns)
    return result
