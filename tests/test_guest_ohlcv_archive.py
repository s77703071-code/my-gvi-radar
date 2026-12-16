from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import patch

import pytest

from ops.collect_guest_ohlcv import archive_bytes
from zhengxu import guest_prices

NOW=datetime(2026,12,16,15,30,tzinfo=ZoneInfo("Asia/Taipei"))
CODES=("2330","2603","2207","2395")


def export(day="1151216",price="100",codes=CODES):
    header="日期,證券代號,開盤價,最高價,最低價,收盤價,成交股數\n"
    return (header+"".join(f"{day},{code},100,101,99,{price},1000\n" for code in codes)).encode()


def test_archive_is_idempotent_and_usable_during_an_outage(tmp_path,monkeypatch):
    monkeypatch.setenv("GVI_GUEST_OHLCV_ARCHIVE_DIR",str(tmp_path))
    first=archive_bytes(tmp_path,export(),now=NOW)
    second=archive_bytes(tmp_path,export(),now=NOW)
    assert first.outcome=="archived" and second.outcome=="already-current"
    assert first.day==second.day=="2026-12-16" and first.digest==second.digest
    assert sorted(x.name for x in tmp_path.iterdir())==["2026-12-16.csv"]
    with patch.object(guest_prices,"fetch_open_data",side_effect=ValueError("feed offline")):
        snapshots=guest_prices.read_twse_public.__wrapped__(CODES,"2026-12-16")
    assert snapshots["2330.TW"].iloc[-1]["Close"]==100


def test_future_incomplete_and_intraday_rows_do_not_get_archived(tmp_path):
    for payload,now in [(export("1151217"),NOW),(export(codes=CODES[:2]),NOW),
                        (export(),NOW.replace(hour=13,minute=15)),(export(price="999"),NOW)]:
        with pytest.raises(ValueError):
            archive_bytes(tmp_path,payload,now=now)
    assert list(tmp_path.iterdir())==[]


def test_changed_release_does_not_overwrite_or_follow_symbolic_links(tmp_path):
    first=archive_bytes(tmp_path,export(),now=NOW)
    target=tmp_path/(first.day+".csv")
    with pytest.raises(ValueError,match="保留舊檔"):
        archive_bytes(tmp_path,export(price="101"),now=NOW)
    assert target.read_bytes()==export()
    target.unlink()
    other=tmp_path/"keep"
    other.write_bytes(b"protected")
    target.symlink_to(other)
    with pytest.raises(ValueError,match="不是可核對"):
        archive_bytes(tmp_path,export(),now=NOW)
    assert other.read_bytes()==b"protected"
