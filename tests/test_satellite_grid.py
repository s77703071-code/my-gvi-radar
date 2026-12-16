from dataclasses import replace

import pytest

from zhengxu.satellite_grid import Assessment, Candidate, Portfolio, Position, assess_satellite


BASE = Portfolio(100_000, 20)
FIXTURE = Candidate("1815.TWO", 98.5, 67.90, 126.10, 20, 1, 0)


def test_reference_fixtures_amount_and_portfolio_stress():
    result = assess_satellite(BASE, FIXTURE)
    assert isinstance(result, Assessment)
    assert result.status == "eligible" and not result.reasons
    assert result.max_shares == 50
    assert result.notional == 4_925 and result.expense == 49.25
    assert result.max_investment == 4_974.25
    assert result.band_loss_pct == pytest.approx(1.57925)
    assert result.zero_loss_pct == result.worst_case_pct == pytest.approx(4.97425)
    assert result.all_zero_pct == result.zero_loss_pct
    assert result.projected_cash == 95_025.75
    assert result.shock_20_pct == pytest.approx(1.03425)
    assert result.shock_30_pct == pytest.approx(1.52675)


@pytest.mark.parametrize("field", ["roe", "fcf", "institutions"])
def test_any_missing_or_nonfinite_evidence_yields_watch_without_allocation(field):
    for invalid in (None, False, float("nan"), float("inf")):
        result = assess_satellite(BASE, replace(FIXTURE, **{field: invalid}))
        assert result.status == "watch"
        assert result.max_shares == result.max_investment == 0
        assert "資料不足，僅觀察" in result.reasons[0]


def test_second_satellite_cannot_exceed_remaining_total_cap():
    portfolio = replace(BASE, single_satellite_pct=10, total_satellite_pct=10,
                        positions=(Position("2330.TW", "satellite", 9_950.0),))
    a = assess_satellite(portfolio, FIXTURE)
    assert a.max_shares == 0 and a.status == "blocked"
    assert any("不足以容納一股" in reason for reason in a.reasons)
    over = replace(portfolio, positions=(
        Position("2330.TW", "satellite", 9_950.0),
        Position("2603.TW", "satellite", 75.0),
    ))
    a = assess_satellite(over, FIXTURE)
    assert a.max_shares == 0 and "既有衛星總額已超限" in a.reasons


def test_already_excessive_shock_or_candidate_cohort_denies_addition():
    a = assess_satellite(replace(BASE, positions=(Position("2330.TW", "core", 75_000),)), FIXTURE)
    assert a.status == "blocked" and a.max_shares == 0
    assert a.worst_case_pct == 22.5 and a.shock_20_pct == 15
    portfolio = replace(BASE, positions=(Position("1815.TWO", "satellite", 4_950.0),))
    a = assess_satellite(portfolio, FIXTURE)
    assert a.max_shares == 0 and a.worst_case_pct == 4.95
    assert assess_satellite(BASE, replace(FIXTURE, price=67.9)).status == "blocked"


def test_conservative_cost_rounding_never_exceeds_budget():
    portfolio = Portfolio(total_capital=10, max_drawdown_pct=100, single_satellite_pct=100,
                          total_satellite_pct=100)
    candidate = Candidate("1815.TWO", .333, .1, 1, 0, 1, 0, .17)
    result = assess_satellite(portfolio, candidate)
    assert result.max_shares == 29
    assert result.max_investment <= 10 and result.projected_cash >= 0


def test_bad_inputs_fail_closed():
    for positions in (
        (Position("2330.TW", "watch", 100),),
        (Position("2330.TW", "core", 99_999), Position("2330.tw", "satellite", 0)),
        (Position("2330.TW", "core", 100_001),),
    ):
        with pytest.raises(ValueError):
            assess_satellite(replace(BASE, positions=positions), FIXTURE)
    for candidate in (replace(FIXTURE, lower=130), replace(FIXTURE, price=float("nan")),
                      replace(FIXTURE, expense_pct=-1), replace(FIXTURE, symbol="abc/xyz")):
        with pytest.raises(ValueError):
            assess_satellite(BASE, candidate)

def test_verified_nonpositive_cashflow_blocks_and_volatility_can_only_reduce_exposure():
    for fcf in (-100, 0):
        a = assess_satellite(BASE, replace(FIXTURE, fcf=fcf))
        assert a.status == "blocked" and a.max_shares == a.max_investment == 0
        assert "零或負值" in a.reasons[0]

    low = assess_satellite(BASE, replace(FIXTURE, volatility_pct=2))
    high = assess_satellite(BASE, replace(FIXTURE, volatility_pct=10))
    assert low.volatility_size_multiplier == 1 and low.max_shares == 50
    assert high.volatility_size_multiplier == .2 and high.max_shares == 10
    assert high.worst_case_pct < low.worst_case_pct

def test_all_satellites_can_fail_together_while_core_draws_down():
    portfolio = Portfolio(100_000, 20, 15, 20, (
        Position("2330.TW", "core", 40_000),
        Position("2603.TW", "satellite", 7_500),
    ))
    a = assess_satellite(portfolio, FIXTURE)
    assert a.status == "eligible" and a.max_shares == 5
    assert a.max_investment == 497.43
    assert a.worst_case_pct == pytest.approx(19.99743)
    assert a.shock_30_pct < a.worst_case_pct
