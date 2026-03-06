# Strategy Overview

## Core Idea: Volatility Harvesting via Rebalancing

This bot implements a simple **constant-proportion rebalancing** strategy between a Solana SPL token and native SOL. It earns returns by systematically buying low and selling high relative to a fixed target allocation.

---

## Decision Flow

```
Every N seconds:
  1. Fetch SOL balance
  2. Fetch token balance
  3. Get live price from Jupiter (tokens per SOL)
  4. Calculate portfolio split

  token_value_sol = token_balance / tokens_per_sol
  total_value     = sol_balance + token_value_sol
  token_pct       = token_value_sol / total_value

  if |token_pct - target_pct| < band_pct:
      HOLD (within tolerance)
  elif token_pct < target_pct:
      BUY tokens with SOL
  else:
      SELL tokens for SOL
```

---

## Parameters & Tuning

### `--target-token-pct` (default: 0.20)
The fraction of total portfolio value to hold in the token. `0.5` = 50/50 split.

- **Lower** (e.g. 0.1): More SOL-heavy, smaller token exposure, lower volatility drag
- **Higher** (e.g. 0.5): Equal weight, maximum rebalancing frequency on volatile tokens

### `--band-pct` (default: 0.01)
How far the token percentage must drift before a trade fires.

- **Tighter** (e.g. 0.005): More frequent trades, higher fee costs, tighter tracking
- **Wider** (e.g. 0.05): Fewer trades, lower fees, allows more drift

### `--max-trade-sol` (default: 0.07)
Caps the size of each individual rebalancing trade. Limits slippage on a single swap and provides protection against bad price quotes.

### `--min-trade-sol` (default: 0.02)
Ignores rebalancing signals below this threshold. Prevents wasting fees on micro-trades.

### `--sol-floor` (default: 0.08)
SOL reserved for transaction fees and rent. The bot will never spend below this amount.

---

## Risk Factors

| Risk | Mitigation |
|---|---|
| Impermanent loss / directional loss | Strategy performs best on oscillating tokens, not strongly trending ones |
| Slippage | `--slippage-bps` caps max slippage; `--max-trade-sol` limits trade size |
| Fee drag | Wider `--band-pct` reduces trade frequency |
| RPC downtime | Exponential retry backoff on all API calls |
| Price manipulation | Uses Jupiter aggregator; `--price-quote-sol` is small to limit quote impact |

---

## Best Practices

1. **Always dry-run first** with `--dry-run` before committing real funds
2. Start with small amounts (0.1–0.5 SOL total) to validate behavior
3. Use a **private RPC** (Helius, QuickNode) — public endpoints rate-limit aggressively
4. Set `--sol-floor` high enough to cover fees for at least 100 transactions
5. Monitor logs for repeated errors, which may indicate stale prices or RPC issues
