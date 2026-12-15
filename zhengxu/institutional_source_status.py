"""Closed vocabulary for public warnings about institutional market feeds."""

from dataclasses import dataclass
from enum import Enum

from requests.exceptions import Timeout


class InstitutionalSource(Enum):
    TWSE_TRADES = "證交所（TWSE）法人資料"
    TPEX_TRADES = "櫃買中心（TPEx）法人資料"
    TWSE_SHARES = "證交所（TWSE）股本資料"
    TPEX_SHARES = "櫃買中心（TPEx）股本資料"


class InstitutionalFailure(Enum):
    TIMEOUT = "回應逾時"
    UNAVAILABLE = "暫時無法讀取"
    MISSING = "最近 8 日無可用報表"


@dataclass(frozen=True)
class InstitutionalIssue:
    source: InstitutionalSource
    failure: InstitutionalFailure


def source_read_issue(source, error):
    kind = (InstitutionalFailure.TIMEOUT if isinstance(error, (Timeout, TimeoutError))
            else InstitutionalFailure.UNAVAILABLE)
    return InstitutionalIssue(source, kind)


def institutional_source_notice(issues):
    """Format only known source and failure labels, never an exception or URL."""
    labels = []
    for issue in issues:
        if (type(issue) is InstitutionalIssue
                and isinstance(issue.source, InstitutionalSource)
                and isinstance(issue.failure, InstitutionalFailure)):
            label = f"{issue.source.value}：{issue.failure.value}"
        else:
            # Protect a rerun if older session state still contains raw strings.
            label = "官方來源有未能確認的讀取問題"
        if label not in labels:
            labels.append(label)
    if not labels:
        return None
    return "官方資料可能不完整：" + "；".join(labels) + "。"
