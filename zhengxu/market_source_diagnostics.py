"""Fixed labels for market source exceptions. Never expose provider exception text."""
from curl_cffi.requests.exceptions import Timeout as CurlTimeout
from requests.exceptions import Timeout as RequestsTimeout
from yfinance.exceptions import YFRateLimitError

KNOWN_SOURCE_FAILURES = frozenset({"逾時", "來源限制", "讀取失敗", "回應格式不符"})


def source_failure_kind(error):
    if isinstance(error, (RequestsTimeout, CurlTimeout, TimeoutError)):
        return "逾時"
    if isinstance(error, YFRateLimitError):
        return "來源限制"
    return "讀取失敗"


def read_with_source_status(read, source, report=None):
    try:
        return read(), None
    except Exception as error:
        kind = source_failure_kind(error)
        if report is not None:
            report(source, kind)
        return None, kind
