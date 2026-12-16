"""Read-only portfolio commitment decisions for a long-only research scenario.

Each bucket reports already-marked stock and only the unfilled remainder of
its buys. Count order commitments at their full reserved notional, even if
the smaller actual order is rounded down to whole shares elsewhere.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import json
import re


CENT = Decimal("0.01")
ZERO = Decimal(0)
HUNDRED = Decimal(100)
SHOCK_20 = Decimal("0.20")
SHOCK_30 = Decimal("0.30")
SYMBOL = re.compile(r"[A-Z0-9^][A-Z0-9.=^\-]{0,23}")
Money = Decimal | str | float | int


@dataclass(frozen=True)
class CommitmentPolicy:
    total_capital: Money
    exposure_cap: Money
    loss_cap_pct: Money = 20
    satellite_single_pct: Money = 5
    satellite_total_pct: Money = 20


@dataclass(frozen=True)
class CommitmentBucket:
    name: str
    symbol: str
    tier: str
    current_stock: Money = 0
    pending_buy: Money = 0


@dataclass(frozen=True)
class NewCommitment:
    symbol: str
    amount: Money
    tier: str = "satellite"


@dataclass(frozen=True)
class PendingReduction:
    bucket: str
    amount: Money


@dataclass(frozen=True)
class CommitmentConsent:
    reductions: tuple[PendingReduction, ...] = ()
    new_exposure_cap: Money | None = None
    new_loss_cap_pct: Money | None = None
    acknowledged_projected_loss: Money | None = None
    confirmed: bool = False
    acknowledged_scenario: str | None = None


@dataclass(frozen=True)
class Exposure:
    existing_stock: Decimal
    pending_buys: Decimal
    core: Decimal
    satellite: Decimal
    total: Decimal
    loss_20: Decimal
    loss_30: Decimal
    loss_20_pct: Decimal
    loss_30_pct: Decimal


@dataclass(frozen=True)
class CommitmentAssessment:
    baseline: Exposure
    projected: Exposure
    status: str  # no_action | blocked | within_policy | confirmed
    executable: bool  # only a scenario decision; never submits orders
    reasons: tuple[str, ...]
    effective_exposure_cap: Decimal
    effective_loss_cap_pct: Decimal
    requested_amount: Decimal
    scenario_id: str


def _number(raw, label, *, limit=Decimal("1e15"), money=False):
    if type(raw) not in (Decimal, str, float, int):
        raise ValueError(f"{label}必須為非負有限數值")
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        raise ValueError(f"{label}必須為非負有限數值") from None
    if not value.is_finite() or not ZERO <= value <= limit:
        raise ValueError(f"{label}必須為非負有限數值且不得超過 {limit}")
    if money and value != value.quantize(CENT):
        raise ValueError(f"{label}最多只可到小數二位")
    return value


def _symbol(value):
    if not isinstance(value, str) or not SYMBOL.fullmatch(value.strip().upper()):
        raise ValueError("標的代碼無效")
    return value.strip().upper()


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 96 or not value.isprintable():
        raise ValueError("計畫桶名稱無效")
    return value.strip()


def _report(rows, capital, *, reductions=None, addition=ZERO):
    reductions = reductions or {}
    core, satellite = ZERO, addition
    settled, pending = ZERO, addition
    single = {}
    for name, (symbol, tier, value, remaining) in rows.items():
        remaining -= reductions.get(name, ZERO)
        settled += value
        pending += remaining
        if tier == "core":
            core += value + remaining
        elif tier == "satellite":
            satellite += value + remaining
            single[symbol] = single.get(symbol, ZERO) + value + remaining
    total = settled + pending
    loss_20, loss_30 = total * SHOCK_20, total * SHOCK_30
    return Exposure(settled, pending, core, satellite, total, loss_20, loss_30,
                    loss_20 / capital * HUNDRED, loss_30 / capital * HUNDRED), single


def _scenario_id(payload):
    def encode(value):
        if isinstance(value, Decimal):
            return str(value.normalize())
        raise TypeError("unexpected scenario input")
    serial = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=encode)
    return sha256(serial.encode("utf-8")).hexdigest()


def assess_commitment(
    policy: CommitmentPolicy,
    buckets: tuple[CommitmentBucket, ...],
    request: NewCommitment,
    *,
    consent: CommitmentConsent | None = None,
) -> CommitmentAssessment:
    """Compare filled + reserved exposure against immutable policy inputs.

    An unconfirmed alternative shows hypothetical exposure but remains blocked.
    Any reduction names an existing bucket and cannot cancel already-filled
    stock. A higher exposure cap never silently raises the loss cap. A higher
    loss cap is separate, may not bypass cash or satellite concentration, and
    is accepted only with a matching scenario fingerprint and loss amount.
    """
    with localcontext() as ctx:
        ctx.prec = 48
        return _check(policy, buckets, request, consent)


def _check(policy, buckets, request, consent):
    if not isinstance(policy, CommitmentPolicy) or not isinstance(request, NewCommitment):
        raise ValueError("缺組合政策或新增投入條件")
    if not isinstance(buckets, tuple) or not all(isinstance(item, CommitmentBucket) for item in buckets):
        raise ValueError("計畫桶必須是已列明的部位與未成交清單")
    if consent is not None and not isinstance(consent, CommitmentConsent):
        raise ValueError("確認資料格式錯誤")
    capital = _number(policy.total_capital, "總資金", money=True)
    if capital <= 0:
        raise ValueError("總資金必須大於零")
    old_cap = _number(policy.exposure_cap, "曝險上限", money=True, limit=capital)
    old_loss = _number(policy.loss_cap_pct, "壓力損失預算（%）", limit=HUNDRED)
    single_pct = _number(policy.satellite_single_pct, "單檔衛星上限（%）", limit=HUNDRED)
    total_pct = _number(policy.satellite_total_pct, "衛星總上限（%）", limit=HUNDRED)
    if single_pct > total_pct:
        raise ValueError("衛星總上限不得小於單檔上限")
    amount = _number(request.amount, "擬新增承諾額", money=True)
    symbol = _symbol(request.symbol)
    if request.tier != "satellite":
        raise ValueError("本入口只處理新增衛星承諾")

    rows = {}
    for item in buckets:
        name = _name(item.name)
        code = _symbol(item.symbol)
        stock = _number(item.current_stock, "目前持股市值", money=True)
        reserved = _number(item.pending_buy, "未成交買單承諾額", money=True)
        if name in rows:
            raise ValueError("計畫桶名稱重複；請勿將相同承諾重複入帳")
        if item.tier not in ("core", "satellite", "watch") or (item.tier == "watch" and (stock or reserved)):
            raise ValueError("已有持股或買入承諾者必須明確列為核心或衛星")
        rows[name] = (code, item.tier, stock, reserved)

    baseline, _ = _report(rows, capital)
    if not amount:
        return CommitmentAssessment(baseline, baseline, "no_action", False, ("維持原組合，不新增承諾。",),
                                    old_cap, old_loss, amount, "")

    effective_cap, effective_loss = old_cap, old_loss
    reductions = {}
    blockers = []
    if consent is not None:
        if not isinstance(consent.reductions, tuple) or not all(
                isinstance(r, PendingReduction) for r in consent.reductions):
            raise ValueError("撤回承諾必須列出計畫桶與明確金額")
        for request_release in consent.reductions:
            name = _name(request_release.bucket)
            release = _number(request_release.amount, "撤回承諾額", money=True)
            if name in reductions or name not in rows or not ZERO < release <= rows[name][3]:
                blockers.append("撤回必須指定唯一且尚未成交的計畫桶，且不得超過剩餘買入承諾。")
                reductions.clear()
                break
            reductions[name] = release
        if consent.new_exposure_cap is not None:
            effective_cap = _number(consent.new_exposure_cap, "新曝險上限", money=True, limit=capital)
            if effective_cap <= old_cap:
                blockers.append("新曝險上限必須明確高於原上限。")
        if consent.new_loss_cap_pct is not None:
            effective_loss = _number(consent.new_loss_cap_pct, "新壓力損失預算（%）", limit=HUNDRED)
            if effective_loss <= old_loss:
                blockers.append("重設損失預算必須明確高於原預算。")
    projected, per_symbol = _report(rows, capital, reductions=reductions, addition=amount)
    per_symbol[symbol] = per_symbol.get(symbol, ZERO) + amount
    id_ = _scenario_id(
        [capital, old_cap, old_loss, single_pct, total_pct, sorted(rows.items()),
         symbol, amount, sorted(reductions.items()), effective_cap, effective_loss],
    )
    has_choice = consent is not None and (
        bool(consent.reductions) or consent.new_exposure_cap is not None or consent.new_loss_cap_pct is not None
    )
    if has_choice:
        acknowledged = (
            None if consent.acknowledged_projected_loss is None else
            _number(consent.acknowledged_projected_loss, "已確認的壓力損失")
        )
        if consent.confirmed is not True or consent.acknowledged_scenario != id_ or acknowledged != projected.loss_30:
            blockers.append("尚未確認目前草稿、明列的調整與下跌 30% 時的組合損失。")

    if projected.total > capital:
        blockers.append("承諾總額超過總資金；不支援借款或槓桿。")
    if projected.total > effective_cap:
        blockers.append("已有持股與未成交買單合計後超過曝險上限。")
    # Compare cash amounts without rounding a percentage or computed exposure limit.
    if projected.loss_30 > capital * effective_loss / HUNDRED:
        blockers.append("30% 壓力情境下的組合損失超過損失預算。")
    if projected.satellite > capital * total_pct / HUNDRED:
        blockers.append("衛星承諾合計超過總上限。")
    if any(value > capital * single_pct / HUNDRED for value in per_symbol.values()):
        blockers.append("至少一檔衛星承諾超過單檔上限。")

    status = "blocked" if blockers else "confirmed" if has_choice else "within_policy"
    return CommitmentAssessment(baseline, projected, status, not blockers, tuple(dict.fromkeys(blockers)),
                                effective_cap, effective_loss, amount, id_)
