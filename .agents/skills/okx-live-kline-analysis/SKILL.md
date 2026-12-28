---
name: okx-live-kline-analysis
description: >-
  Fetch real-time OKX V5 perpetual swap and spot market data (ticker, swap-spot
  basis, funding rate history, open interest, orderbook depth, and 1W/1D/4H/1H/15m
  K-lines) and compute EMAs, Bollinger Bands, RSI, ATR, 4H swing pivots, and
  40-day Volume Profile (VPVR) for institutional-grade chart analysis and
  entry/stop-loss/rolling-position (滚仓) calibration. Use whenever the user asks
  to analyze a crypto asset's live trend, check real OKX K-line charts, evaluate
  or plan long/short price levels, or design a rolling-position / pyramiding
  execution plan.
---

# OKX Live K-Line & Structure Analysis

Use this skill whenever the user asks for live crypto trend analysis, price-level evaluation, or a contract/rolling-position (`滚仓` / pyramiding) trading plan. **Never estimate support, resistance, stop-loss, or take-profit levels from memory or generic web summaries when live OKX K-lines can be fetched.**

## Core Rules

1. **Public Endpoints Only (Zero Secrets)**: Uses OKX V5 public market endpoints (`/api/v5/market/*` and `/api/v5/public/*`). Never read or print API keys from `.env`.
2. **Strict Sandbox Hygiene**:
   - Step 1 (Network fetch via [fetch_okx_market.ps1](./scripts/fetch_okx_market.ps1)): Try sandboxed first (`BypassSandbox: false`). If outbound HTTPS times out due to sandbox network isolation, re-run the **exact same single command** with `BypassSandbox: true` (keeping `toolSummary` identical).
   - Step 2 (Technical & VPVR analysis via [analyze_okx_market.ps1](./scripts/analyze_okx_market.ps1)): Always run **inside the sandbox** (`BypassSandbox: false`).
3. **Clean Workspace**: Write temporary JSON and text reports into the conversation scratch directory (`<appDataDir>\brain\<conversation-id>\scratch\`) or `$env:TEMP`, never into the git working tree.

## Execution Workflow

### Step 1: Fetch Real-Time OKX Multi-Timeframe Data

Run [fetch_okx_market.ps1](./scripts/fetch_okx_market.ps1) for the target symbol (e.g., `ETH`, `BTC`, `SOL`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "d:\project\agent_trading\.agents\skills\okx-live-kline-analysis\scripts\fetch_okx_market.ps1" -Symbol "ETH" -OutFile "<scratch_dir>\okx_eth_live.json"
```

- Automatically normalizes inputs (`ETH`, `ETH-USDT`, `ETH-USDT-SWAP`) into `<BASE>-USDT-SWAP` and `<BASE>-USDT`.
- Fetches `1W` (100 bars), `1D` (200 bars), `4H` (240 bars / 40 days), `1H` (240 bars), `15m` (192 bars), live ticker, spot basis, benchmark `BTC-USDT-SWAP` ratio, funding rate & 16-period history, OKX Open Interest, and top-50 orderbook depth.
- Automatically fails over between `www.okx.com` and `aws.okx.com`, and checks direct connection before `OKX_PROXY` / local proxy ports (`7890`, `7897`, `10809`, `10808`).

**Validation**: Confirm stdout starts with `OK: instId=<BASE>-USDT-SWAP last=<price>` and the output JSON file exists.

### Step 2: Run Offline Multi-Timeframe & VPVR Analysis (Sandboxed)

Run [analyze_okx_market.ps1](./scripts/analyze_okx_market.ps1) inside the sandbox (`BypassSandbox: false`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "d:\project\agent_trading\.agents\skills\okx-live-kline-analysis\scripts\analyze_okx_market.ps1" -InFile "<scratch_dir>\okx_eth_live.json" -OutReport "<scratch_dir>\okx_eth_report.txt"
```

Then read `<scratch_dir>\okx_eth_report.txt` with `read_file`.

**Validation**: Confirm the report contains:
- Fresh `FetchedAt(UTC)` timestamp, live `last` price, `Swap-Spot Basis`, `Funding`, and `OKX OpenInterest`.
- All 5 timeframe indicator rows (`1W`, `1D`, `4H`, `1H`, `15m`) with `EMA7/20/50/100/200`, `BB20`, `RSI14`, and `ATR14`.
- 4H 3-bar fractal swing pivots and the 40-day VPVR table with `[POC]`, `[HVN]`, and `[LVN]` tags.

### Step 3: Institutional Calibration Checklist (Before Answering)

Evaluate any user-proposed entry zone or trading plan against these 5 chart-grounded checks:

1. **Entry Confluence Audit**: Does the target zone align with actual OKX breakdown/breakout Order Blocks, 4H/1D `EMA50/EMA200`, VPVR `[HVN]` walls, or Fibonacci OTE retracements (`0.618–0.786`)?
2. **Stop-Hunt Immunity (`SL` Check)**: Inspect the nearest real 1D/4H wick extremes (`[4H HIGH]` / `[4H LOW]`) and `4H ATR(14)`. Never place a hard stop just `$5–$10` behind an obvious wick high/low where market makers sweep liquidity; clear the structural wick cleanly and size the initial position to keep first-tranche risk within `10%–15%` of principal.
3. **POC vs. LVN Rolling Calibration (`滚仓` Check)**:
   - **Never** schedule a pyramiding add-on inside a thick VPVR `POC` / `[HVN]` chop zone.
   - Trigger add-ons only when price breaks structure into a VPVR `[LVN]` low-volume vacuum cliff.
   - Enforce **Inverse Pyramid sizing** (e.g., `8 → 7 → 5`), max 3 tranches, and move the combined hard stop past the weighted average entry (**Zero Principal Risk**) immediately upon Roll #1.
4. **Front-Run Take-Profit (`TP` Check)**: Anchor staggered `Reduce-Only` limit exits **ahead of** actual 100-week/200-day swing extremes and `1D`/`1W` Bollinger Bands to get filled before violent V-reversals.
5. **Miss-Entry ("踏空") Contingency**: If live price is `> 1.5x 1D ATR` away from the user's preferred entry with a major intermediate ceiling/floor (e.g., `4H EMA200` or double top/bottom) in between, explicitly flag the miss-entry probability and provide a low-risk scout entry or two-tier ambush plan.

### Step 4: Optional Visual Chart Widget

When presenting a multi-level trading plan, you may also load the `generative_ui` skill and embed a compact (`<= 450px` tall) interactive candlestick + VPVR HTML chart rendered directly from the fetched OKX JSON arrays so the user can hover real OHLCV candles alongside the calibrated entry, stop, roll, and TP lines.
