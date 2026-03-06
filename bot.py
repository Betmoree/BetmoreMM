import argparse
import base64
import json
import os
import time
import traceback
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict

import requests
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction
from solana.rpc.api import Client
from solana.rpc.types import TxOpts

# ─────────────────────────────────────────────
# CONFIG
# Put secrets in env vars (recommended):
#   export JUP_API_KEY="..."
#   export RPC_URL="https://mainnet.helius-rpc.com/?api-key=..."
DEFAULT_RPC_URL = os.getenv("RPC_URL", "https://api.mainnet-beta.solana.com")

LAMPORTS_PER_SOL = 1_000_000_000
SOL_MINT = "So11111111111111111111111111111111111111112"

JUPITER_QUOTE_URL = "https://api.jup.ag/swap/v1/quote"
JUPITER_SWAP_URL = "https://api.jup.ag/swap/v1/swap"

DEFAULT_INTERVAL_SEC = 20
DEFAULT_SOL_FLOOR = 0.08
DEFAULT_SLIPPAGE_BPS = 300
DEFAULT_PRIORITY_FEE = 100_000

# Rebalancing defaults
DEFAULT_TARGET_TOKEN_PCT = 0.2       # 20% token value, 80% SOL value
DEFAULT_BAND_PCT = 0.01              # act if drift > 1%
DEFAULT_MAX_TRADE_SOL = 0.07         # cap trade size (SOL value)
DEFAULT_MIN_TRADE_SOL = 0.02         # ignore tiny trades
DEFAULT_COOLDOWN_SEC = 3             # pause after each trade
DEFAULT_PRICE_QUOTE_SOL = 0.04       # SOL size used for price discovery

# ─────────────────────────────────────────────


def ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str):
    print(f"[{ts()}] {msg}")


def print_banner():
    print()
    print("██████╗ ███████╗████████╗     ███╗   ███╗ ██████╗ ██████╗ ███████╗")
    print("██╔══██╗██╔════╝╚══██╔══╝     ████╗ ████║██╔═══██╗██╔══██╗██╔════╝")
    print("██████╔╝█████╗     ██║        ██╔████╔██║██║   ██║██████╔╝█████╗  ")
    print("██╔══██╗██╔══╝     ██║        ██║╚██╔╝██║██║   ██║██╔══██╗██╔══╝  ")
    print("██████╔╝███████╗   ██║        ██║ ╚═╝ ██║╚██████╔╝██║  ██║███████╗")
    print()
    print("                BET MORE TECH v2 (Rebalance MM)")
    print("=" * 60)
    print()


def load_keypair(path: str) -> Keypair:
    with open(path, "r") as f:
        data = json.load(f)
    return Keypair.from_bytes(bytes(data))


def headers() -> Dict[str, str]:
    key = os.getenv("JUP_API_KEY")
    if not key:
        raise RuntimeError("JUP_API_KEY not set in environment")
    return {"x-api-key": key}


def http_get_json(url: str, params: Dict[str, Any], tries: int = 4, backoff: float = 0.8) -> Dict[str, Any]:
    last_err = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=headers(), timeout=20)
            if r.status_code == 200:
                return r.json()
            last_err = RuntimeError(f"HTTP {r.status_code}: {r.text}")
        except Exception as e:
            last_err = e
        time.sleep(backoff * (2 ** i))
    raise last_err  # type: ignore


def http_post_json(url: str, payload: Dict[str, Any], tries: int = 4, backoff: float = 0.8) -> Dict[str, Any]:
    last_err = None
    for i in range(tries):
        try:
            r = requests.post(
                url,
                json=payload,
                headers={"Content-Type": "application/json", **headers()},
                timeout=25,
            )
            if r.status_code == 200:
                return r.json()
            last_err = RuntimeError(f"HTTP {r.status_code}: {r.text}")
        except Exception as e:
            last_err = e
        time.sleep(backoff * (2 ** i))
    raise last_err  # type: ignore


def get_sol_balance(client: Client, pubkey: Pubkey) -> float:
    resp = client.get_balance(pubkey)
    return resp.value / LAMPORTS_PER_SOL


# ─────────────────────────────────────────────
# RAW JSON-RPC HELPERS (avoid solders/serde parsing issues)

def rpc_post(rpc_url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    r = requests.post(rpc_url, json=payload, timeout=25)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(f"RPC error: {data['error']}")
    return data


def get_spl_token_balance_raw(rpc_url: str, owner: str, mint: str) -> float:
    """
    Total uiAmount across all token accounts for owner+mint.
    """
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getTokenAccountsByOwner",
        "params": [
            owner,
            {"mint": mint},
            {"encoding": "jsonParsed"},
        ],
    }
    data = rpc_post(rpc_url, payload)
    value = data.get("result", {}).get("value", [])
    total = 0.0
    for acc in value:
        try:
            info = acc["account"]["data"]["parsed"]["info"]
            ui_amt = info["tokenAmount"]["uiAmount"]
            total += float(ui_amt or 0.0)
        except Exception:
            continue
    return total


def get_mint_decimals(rpc_url: str, mint: str) -> int:
    """
    Read SPL mint decimals via getAccountInfo(jsonParsed).
    """
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getAccountInfo",
        "params": [
            mint,
            {"encoding": "jsonParsed"},
        ],
    }
    data = rpc_post(rpc_url, payload)
    value = data.get("result", {}).get("value")
    if not value:
        raise RuntimeError("Mint account not found / returned null")

    parsed = value.get("data", {}).get("parsed", {})
    info = parsed.get("info", {})
    dec = info.get("decimals")
    if dec is None:
        raise RuntimeError("Could not read decimals from mint account")
    return int(dec)


# ─────────────────────────────────────────────
# JUPITER

def get_jupiter_quote(input_mint: str, output_mint: str, amount: int, slippage_bps: int) -> Dict[str, Any]:
    params = {
        "inputMint": input_mint,
        "outputMint": output_mint,
        "amount": str(amount),
        "slippageBps": str(slippage_bps),
        "swapMode": "ExactIn",
        "restrictIntermediateTokens": "true",
    }
    return http_get_json(JUPITER_QUOTE_URL, params=params)


def get_jupiter_swap_tx(quote: Dict[str, Any], payer: str, priority_fee_lamports: int) -> str:
    payload = {
        "quoteResponse": quote,
        "userPublicKey": payer,
        "wrapAndUnwrapSol": True,
        "prioritizationFeeLamports": priority_fee_lamports,
        "dynamicComputeUnitLimit": True,
    }
    data = http_post_json(JUPITER_SWAP_URL, payload=payload)
    tx = data.get("swapTransaction")
    if not tx:
        raise RuntimeError(f"No swapTransaction in response: {data}")
    return tx


def send_swap(client: Client, payer: Keypair, swap_tx_b64: str) -> str:
    raw = base64.b64decode(swap_tx_b64)
    tx = VersionedTransaction.from_bytes(raw)
    signed = VersionedTransaction(tx.message, [payer])

    opts = TxOpts(skip_preflight=False, preflight_commitment="confirmed")
    sig = client.send_raw_transaction(bytes(signed), opts=opts).value
    log(f"TX sent: https://solscan.io/tx/{sig}")
    client.confirm_transaction(sig)
    log("TX confirmed")
    return sig


def price_tokens_per_sol(rpc_url: str, mint: str, slippage_bps: int, quote_sol: float) -> float:
    """
    Estimate tokens per 1 SOL using Jupiter outAmount + mint decimals from RPC.
    """
    decimals = get_mint_decimals(rpc_url, mint)

    lamports = int(quote_sol * LAMPORTS_PER_SOL)
    q = get_jupiter_quote(SOL_MINT, mint, lamports, slippage_bps)

    out_amt_raw = q.get("outAmount")
    if not out_amt_raw:
        raise RuntimeError(f"No outAmount in quote: {q}")

    tokens_out = int(out_amt_raw) / (10 ** decimals)
    if quote_sol <= 0:
        raise RuntimeError("quote_sol must be > 0")

    return tokens_out / quote_sol


# ─────────────────────────────────────────────
# REBALANCE LOGIC

def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


@dataclass
class RebalanceDecision:
    side: str  # "buy" | "sell" | "hold"
    trade_sol: float
    reason: str


def decide_rebalance(
    sol_balance: float,
    token_balance: float,
    tokens_per_sol: float,
    sol_floor: float,
    target_token_pct: float,
    band_pct: float,
    max_trade_sol: float,
    min_trade_sol: float,
) -> RebalanceDecision:
    """
    Compute values in SOL terms.
    token_value_in_sol = token_balance / tokens_per_sol
    """
    token_value_sol = 0.0 if tokens_per_sol <= 0 else (token_balance / tokens_per_sol)
    total_sol_value = sol_balance + token_value_sol

    if total_sol_value <= 0:
        return RebalanceDecision("hold", 0.0, "no portfolio value")

    token_pct = token_value_sol / total_sol_value
    desired_token_value_sol = total_sol_value * target_token_pct
    delta_token_value_sol = desired_token_value_sol - token_value_sol  # + buy, - sell
    drift = token_pct - target_token_pct

    if abs(drift) < band_pct:
        return RebalanceDecision("hold", 0.0, f"within band (token_pct={token_pct:.3f}, target={target_token_pct:.3f})")

    if delta_token_value_sol > 0:
        # BUY using SOL
        available = max(0.0, sol_balance - sol_floor)
        trade_sol = clamp(delta_token_value_sol, 0.0, available)
        trade_sol = min(trade_sol, max_trade_sol)
        if trade_sol < min_trade_sol:
            return RebalanceDecision("hold", 0.0, f"buy too small after clamps ({trade_sol:.4f} SOL)")
        return RebalanceDecision("buy", trade_sol, f"token_pct low ({token_pct:.3f}); buy to rebalance")

    # SELL token for SOL
    trade_sol = clamp(abs(delta_token_value_sol), 0.0, max_trade_sol)
    if trade_sol < min_trade_sol:
        return RebalanceDecision("hold", 0.0, f"sell too small after clamps ({trade_sol:.4f} SOL)")

    if tokens_per_sol <= 0:
        return RebalanceDecision("hold", 0.0, "bad price estimate")

    needed_tokens = trade_sol * tokens_per_sol
    if token_balance * 0.98 < needed_tokens:
        max_sell_sol = (token_balance / tokens_per_sol) * 0.98
        max_sell_sol = min(max_sell_sol, max_trade_sol)
        if max_sell_sol < min_trade_sol:
            return RebalanceDecision("hold", 0.0, "not enough token to sell meaningfully")
        return RebalanceDecision("sell", max_sell_sol, "token_pct high; sell limited by inventory")

    return RebalanceDecision("sell", trade_sol, f"token_pct high ({token_pct:.3f}); sell to rebalance")


def do_buy(client: Client, payer: Keypair, mint: str, sol_amount: float, slippage_bps: int, priority_fee: int, dry_run: bool):
    lamports = int(sol_amount * LAMPORTS_PER_SOL)
    log(f"BUY: quoting {sol_amount:.6f} SOL -> {mint[:8]}...")
    quote = get_jupiter_quote(SOL_MINT, mint, lamports, slippage_bps)
    log(f"BUY: expected outAmount={quote.get('outAmount')}")
    if dry_run:
        log("DRY RUN: not sending tx")
        return
    swap_tx = get_jupiter_swap_tx(quote, str(payer.pubkey()), priority_fee)
    send_swap(client, payer, swap_tx)


def do_sell(
    rpc_url: str,
    client: Client,
    payer: Keypair,
    mint: str,
    sell_sol_value: float,
    tokens_per_sol: float,
    slippage_bps: int,
    priority_fee: int,
    dry_run: bool,
):
    """
    Sell approximately 'sell_sol_value' worth of token back to SOL using Jupiter ExactIn.
    """
    if sell_sol_value <= 0 or tokens_per_sol <= 0:
        return

    decimals = get_mint_decimals(rpc_url, mint)

    tokens_to_sell = sell_sol_value * tokens_per_sol
    if tokens_to_sell <= 0:
        return

    amount_in_base_units = int(tokens_to_sell * (10 ** decimals))
    if amount_in_base_units <= 0:
        log("SELL: computed 0 base units; skipping")
        return

    log(f"SELL: quoting ~{tokens_to_sell:.6f} tokens (~{sell_sol_value:.4f} SOL value) -> SOL...")
    quote = get_jupiter_quote(mint, SOL_MINT, amount_in_base_units, slippage_bps)
    log(f"SELL: expected outAmount={quote.get('outAmount')} (lamports)")
    if dry_run:
        log("DRY RUN: not sending tx")
        return
    swap_tx = get_jupiter_swap_tx(quote, str(payer.pubkey()), priority_fee)
    send_swap(client, payer, swap_tx)


# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="BET MORE TECH v2 — Solana Rebalancing Market Maker")

    parser.add_argument("--rpc", default=DEFAULT_RPC_URL, help="Solana RPC endpoint URL")
    parser.add_argument("--mint", required=True, help="SPL token mint address to trade")
    parser.add_argument("--keypair", required=True, help="Path to keypair JSON file")

    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SEC, help="Seconds between cycles")
    parser.add_argument("--sol-floor", type=float, default=DEFAULT_SOL_FLOOR, help="Minimum SOL to keep in wallet")
    parser.add_argument("--slippage-bps", type=int, default=DEFAULT_SLIPPAGE_BPS, help="Max slippage in basis points")
    parser.add_argument("--priority-fee", type=int, default=DEFAULT_PRIORITY_FEE, help="Priority fee in lamports")

    # Rebalance controls
    parser.add_argument("--target-token-pct", type=float, default=DEFAULT_TARGET_TOKEN_PCT, help="Target token allocation (0.0–1.0)")
    parser.add_argument("--band-pct", type=float, default=DEFAULT_BAND_PCT, help="Drift tolerance before rebalancing")
    parser.add_argument("--max-trade-sol", type=float, default=DEFAULT_MAX_TRADE_SOL, help="Max trade size in SOL per cycle")
    parser.add_argument("--min-trade-sol", type=float, default=DEFAULT_MIN_TRADE_SOL, help="Min trade size in SOL (below = hold)")
    parser.add_argument("--cooldown", type=int, default=DEFAULT_COOLDOWN_SEC, help="Seconds to sleep after a trade")
    parser.add_argument("--price-quote-sol", type=float, default=DEFAULT_PRICE_QUOTE_SOL, help="SOL amount used for price discovery quotes")

    parser.add_argument("--dry-run", action="store_true", help="Simulate trades without sending transactions")

    args = parser.parse_args()

    print_banner()

    payer = load_keypair(args.keypair)
    Pubkey.from_string(args.mint)  # validate format early
    client = Client(args.rpc)

    log(f"Wallet : {payer.pubkey()}")
    log(f"Token  : {args.mint}")
    log(f"Target : {args.target_token_pct:.2f} token value | Band: ±{args.band_pct:.2f}")
    log(f"Limits : max_trade={args.max_trade_sol} SOL | min_trade={args.min_trade_sol} SOL | floor={args.sol_floor} SOL")
    log("Route  : Jupiter Swap API v1")
    if args.dry_run:
        log("⚠️  DRY RUN MODE — no transactions will be sent")
    log("-" * 55)

    cycle = 0
    while True:
        cycle += 1
        log(f"\n-- Cycle {cycle} --")

        try:
            sol_bal = get_sol_balance(client, payer.pubkey())
            tok_bal = get_spl_token_balance_raw(args.rpc, str(payer.pubkey()), args.mint)

            tps = price_tokens_per_sol(args.rpc, args.mint, args.slippage_bps, args.price_quote_sol)

            token_value_sol = (tok_bal / tps) if tps > 0 else 0.0
            total = sol_bal + token_value_sol
            token_pct = (token_value_sol / total) if total > 0 else 0.0

            log(f"SOL balance   : {sol_bal:.6f}")
            log(f"Token balance : {tok_bal:.6f}")
            log(f"Price est     : {tps:.4f} tokens / 1 SOL")
            log(f"Portfolio     : total={total:.6f} SOL | token_value={token_value_sol:.6f} SOL | token_pct={token_pct:.3f}")

            decision = decide_rebalance(
                sol_balance=sol_bal,
                token_balance=tok_bal,
                tokens_per_sol=tps,
                sol_floor=args.sol_floor,
                target_token_pct=args.target_token_pct,
                band_pct=args.band_pct,
                max_trade_sol=args.max_trade_sol,
                min_trade_sol=args.min_trade_sol,
            )

            log(f"Decision      : {decision.side.upper()} {decision.trade_sol:.6f} SOL-equivalent | {decision.reason}")

            if decision.side == "buy":
                do_buy(client, payer, args.mint, decision.trade_sol, args.slippage_bps, args.priority_fee, args.dry_run)
                log(f"Cooldown {args.cooldown}s")
                time.sleep(args.cooldown)

            elif decision.side == "sell":
                do_sell(
                    args.rpc,
                    client,
                    payer,
                    args.mint,
                    decision.trade_sol,
                    tps,
                    args.slippage_bps,
                    args.priority_fee,
                    args.dry_run,
                )
                log(f"Cooldown {args.cooldown}s")
                time.sleep(args.cooldown)

        except KeyboardInterrupt:
            log("Interrupted — shutting down.")
            break
        except Exception as err:
            log(f"ERROR ({type(err).__name__}): {err!r}")
            traceback.print_exc()

        log(f"Sleeping {args.interval}s")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
