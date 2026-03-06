# BET MORE TECH v2 — Solana Rebalancing Market Maker

```
██████╗ ███████╗████████╗     ███╗   ███╗ ██████╗ ██████╗ ███████╗
██╔══██╗██╔════╝╚══██╔══╝     ████╗ ████║██╔═══██╗██╔══██╗██╔════╝
██████╔╝█████╗     ██║        ██╔████╔██║██║   ██║██████╔╝█████╗
██╔══██╗██╔══╝     ██║        ██║╚██╔╝██║██║   ██║██╔══██╗██╔══╝
██████╔╝███████╗   ██║        ██║ ╚═╝ ██║╚██████╔╝██║  ██║███████╗
```

A delta-neutral rebalancing bot for Solana that automatically maintains a target SOL/token allocation using [Jupiter Swap API v1](https://station.jup.ag/docs/apis/swap-api).

---

## How it works

Every cycle the bot:

1. Fetches your SOL balance and SPL token balance via RPC
2. Gets a live price estimate from Jupiter (tokens per SOL)
3. Computes your current portfolio split (% token value vs SOL value)
4. If the drift from your target exceeds `--band-pct`, it executes a rebalancing swap via Jupiter
5. Sleeps until the next cycle

The strategy is **mean-reverting**: when the token pumps and its portfolio share exceeds the target, the bot sells some tokens back to SOL; when the token dumps, the bot buys tokens with SOL. Over time this harvests volatility.

---

## Requirements

- Python 3.10+
- A funded Solana wallet (keypair JSON file)
- A [Jupiter API key](https://station.jup.ag/docs/apis/swap-api)
- A Solana RPC endpoint ([Helius](https://www.helius.dev/) or [QuickNode](https://www.quicknode.com/) recommended)

---

## Setup

### 1. Clone the repo

```bash
git clone https://github.com/YOUR_USERNAME/bet-more-tech.git
cd bet-more-tech
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

```bash
cp .env.example .env
# Edit .env with your keys
```

Or export directly:

```bash
export JUP_API_KEY="your_jupiter_api_key"
export RPC_URL="https://mainnet.helius-rpc.com/?api-key=your_key"
```

### 4. Prepare your keypair

Export your wallet as a JSON byte array (e.g. from Phantom > Settings > Export Private Key, then convert to `[byte, byte, ...]` format).

**⚠️ Keep your keypair file secure. Never commit it to git.**

---

## Usage

```bash
python bot.py \
  --mint <TOKEN_MINT_ADDRESS> \
  --keypair /path/to/keypair.json
```

### Dry run (no transactions sent)

```bash
python bot.py \
  --mint <TOKEN_MINT_ADDRESS> \
  --keypair /path/to/keypair.json \
  --dry-run
```

---

## Configuration

| Argument | Default | Description |
|---|---|---|
| `--mint` | *(required)* | SPL token mint address to trade |
| `--keypair` | *(required)* | Path to wallet keypair JSON |
| `--rpc` | public mainnet | Solana RPC URL |
| `--interval` | `20` | Seconds between cycles |
| `--sol-floor` | `0.08` | Minimum SOL to keep in wallet (for fees) |
| `--slippage-bps` | `300` | Max slippage in basis points (300 = 3%) |
| `--priority-fee` | `100000` | Priority fee in lamports |
| `--target-token-pct` | `0.2` | Target token allocation (0.0–1.0) |
| `--band-pct` | `0.01` | Drift tolerance before rebalancing (1%) |
| `--max-trade-sol` | `0.07` | Max trade size in SOL per cycle |
| `--min-trade-sol` | `0.02` | Min trade size — smaller moves are ignored |
| `--cooldown` | `3` | Seconds to wait after a trade |
| `--price-quote-sol` | `0.04` | SOL used for price discovery quotes |
| `--dry-run` | off | Simulate without sending transactions |

### Example: 50/50 split, wider band

```bash
python bot.py \
  --mint EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v \
  --keypair ~/my-wallet.json \
  --target-token-pct 0.5 \
  --band-pct 0.05 \
  --max-trade-sol 0.1 \
  --interval 30
```

---

## Rebalance Logic

```
token_value_sol  = token_balance / tokens_per_sol
total            = sol_balance + token_value_sol
token_pct        = token_value_sol / total

if |token_pct - target| < band_pct  →  HOLD
if token_pct < target               →  BUY  (spend SOL, respect sol_floor + max_trade)
if token_pct > target               →  SELL (sell tokens, respect inventory + max_trade)
```

All trades are capped by `--max-trade-sol` and gated by `--min-trade-sol` to avoid excessive gas on tiny rebalances.

---

## ⚠️ Disclaimer

This software is provided **as-is** for educational purposes. Trading cryptocurrency involves significant financial risk, including the potential loss of all funds. The authors are not responsible for any losses incurred. Always test with small amounts and use `--dry-run` first.

---

## License

MIT
