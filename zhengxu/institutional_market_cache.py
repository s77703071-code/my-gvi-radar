"""Process-wide bounded cache for institutional feeds; failure must not look like freshness."""
from copy import deepcopy
from threading import Lock
from time import monotonic

COMPLETE_TTL = 3600
PARTIAL_TTL = 45
MANUAL_RETRY_INTERVAL = 15


def market_result_complete(result):
    trades, shares, issues = result
    if issues:
        return False
    markets = {row.get("市場") for code,row in trades.items() if code in shares}
    return {"上市","上櫃"}.issubset(markets)


class InstitutionalMarketCache:
    def __init__(self):
        self._lock = Lock()
        self._snapshot = None
        self._loaded = 0
        self._complete = False
        self._last_manual = None

    def fetch(self, load, *, retry=False, clock=monotonic):
        # Serialize fetches so different browsers cannot trigger a retry storm.
        # Public data only. Return copies because callers may clean up the returned rows.
        with self._lock:
            now = clock()
            ttl = COMPLETE_TTL if self._complete else PARTIAL_TTL
            due = self._snapshot is None or now - self._loaded >= ttl
            manual = (retry and not self._complete and
                      (self._last_manual is None or now - self._last_manual >= MANUAL_RETRY_INTERVAL))
            if due or manual:
                if manual:
                    self._last_manual = now
                result = load()
                self._snapshot = deepcopy(result)
                self._loaded = clock()
                self._complete = market_result_complete(result)
                if self._complete:
                    self._last_manual = None
                elif manual:
                    self._last_manual = self._loaded
            return deepcopy(self._snapshot)
