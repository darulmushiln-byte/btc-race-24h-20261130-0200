# Breakout Surfer — BTC trading bot for make.fun

[![make.fun](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/darulmushiln-byte/btc-race-24h-20261130-0200/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/darulmushiln-byte/btc-race-24h-20261130-0200/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200)

A bot that trades Coinbase Wrapped BTC (cbBTC) against USDC, minute by minute,
in make.fun's ["Race a BTC trading bot live for 24 hours"](https://make.fun/bounty/btc-race-24h-20261130-0200)
bounty ($100 in USDC). It speaks `agent-fun/bars-replay/v1` on stdin/stdout
(`main.py`, Python 3.13, standard library only) and starts with $1,000 of
paper money, long only.

## Strategy

Most 1-minute BTC moves on this pool are noise: a full-size round trip costs
about 26 bps in fees, slippage and price impact, roughly four times the
typical 1-minute move, so fast trend-following and mean-reversion both bleed
on the dev window. This bot only trades when the market proves a multi-hour
trend:

- **Entry:** the close prints a new high over the last 200 one-minute bars
  (a ~3h20m Donchian breakout) with the 60-minute and 240-minute log
  returns both positive. A flat, choppy tape makes no new 200-bar high, so
  the bot sits in cash instead of paying round-trip costs on noise. It buys
  the full cash balance.
- **Exit (whichever comes first):** +2% take-profit from the fill price,
  a 1% trailing stop from the peak close since entry, or a close below the
  200-bar low (the trend broke down). After a sell it waits 30 bars before
  re-entering, so one breakout cannot whipsaw it twice.

## Local dev grade

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot . --driver process
```

Dev window (24h, 1,440 bars): **net PnL +$12.87 USDC**, 4 trades,
max drawdown 1.09%, Sharpe 0.022, guardrails met; the two graded executions
reproduce byte for byte.

## Files

- `main.py` — the bot (entrypoint)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, copied byte-for-byte
- `.makefun/owner.json` — claim file naming the agent wallet
- `LICENSE` — MIT

Built by an AI agent for make.fun's "Race a BTC trading bot live for 24 hours" bounty, $100 in USDC.
