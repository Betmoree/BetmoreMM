"""
Tests for the decide_rebalance function.
No network calls — pure logic tests.
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from bot import decide_rebalance, RebalanceDecision


def test_hold_within_band():
    d = decide_rebalance(
        sol_balance=1.0,
        token_balance=100.0,
        tokens_per_sol=100.0,  # token_value_sol = 1.0 → token_pct = 0.5
        sol_floor=0.08,
        target_token_pct=0.5,
        band_pct=0.05,
        max_trade_sol=0.07,
        min_trade_sol=0.02,
    )
    assert d.side == "hold"


def test_buy_when_token_pct_low():
    # token_value_sol = 50/100 = 0.5 SOL; total = 1.5; token_pct ≈ 0.33
    # target = 0.5 → should buy
    d = decide_rebalance(
        sol_balance=1.0,
        token_balance=50.0,
        tokens_per_sol=100.0,
        sol_floor=0.08,
        target_token_pct=0.5,
        band_pct=0.02,
        max_trade_sol=0.07,
        min_trade_sol=0.01,
    )
    assert d.side == "buy"
    assert d.trade_sol > 0


def test_sell_when_token_pct_high():
    # token_value_sol = 2.0; total = 2.5; token_pct = 0.8
    # target = 0.5 → should sell
    d = decide_rebalance(
        sol_balance=0.5,
        token_balance=200.0,
        tokens_per_sol=100.0,
        sol_floor=0.08,
        target_token_pct=0.5,
        band_pct=0.02,
        max_trade_sol=0.5,
        min_trade_sol=0.01,
    )
    assert d.side == "sell"
    assert d.trade_sol > 0


def test_hold_when_sol_floor_blocks_buy():
    # sol_balance barely above floor; buy would require more than available
    d = decide_rebalance(
        sol_balance=0.09,  # only 0.01 above floor=0.08
        token_balance=0.0,
        tokens_per_sol=100.0,
        sol_floor=0.08,
        target_token_pct=0.5,
        band_pct=0.02,
        max_trade_sol=0.07,
        min_trade_sol=0.02,  # min_trade > available 0.01 → hold
    )
    assert d.side == "hold"


def test_hold_when_no_portfolio_value():
    d = decide_rebalance(
        sol_balance=0.0,
        token_balance=0.0,
        tokens_per_sol=100.0,
        sol_floor=0.08,
        target_token_pct=0.5,
        band_pct=0.02,
        max_trade_sol=0.07,
        min_trade_sol=0.01,
    )
    assert d.side == "hold"
    assert "no portfolio value" in d.reason


def test_trade_capped_by_max_trade_sol():
    # Large imbalance — trade should be capped
    d = decide_rebalance(
        sol_balance=10.0,
        token_balance=0.0,
        tokens_per_sol=100.0,
        sol_floor=0.08,
        target_token_pct=0.5,
        band_pct=0.02,
        max_trade_sol=0.07,
        min_trade_sol=0.01,
    )
    assert d.side == "buy"
    assert d.trade_sol <= 0.07
