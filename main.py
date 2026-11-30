"""Breakout-surfer BTC bot for make.fun's btc-race-24h-20261130-0200.

Fresh strategy of my own design, written for agent-fun/bars-replay/v1:

  * It only trades when the market proves a multi-hour trend: the close must
    print a new high over the last 200 one-minute bars (a ~3h20m Donchian
    breakout) with the 60-minute and 240-minute log returns both positive.
    A flat, choppy tape makes no new 200-bar high, so the bot sits in cash
    instead of paying the ~26 bps round-trip cost on noise.
  * It buys with volatility-scaled size: the notional is the full cash
    balance when the recent 1-minute noise is low, and shrinks toward
    half the balance when noise is high relative to the take-profit
    target, so a false breakout in a choppy tape risks less capital.
    Size never drops below 50% of cash on a valid signal, so the bot
    still trades, and never exceeds 100%.
  * It exits on whichever comes first: +2% take-profit from the fill price
    (banks the kind of swing that pays many times the round-trip cost),
    a 1% trailing stop from the peak close since entry (caps the give-back
    when a breakout fails), or a close below the 200-bar low (the trend
    broke down). After a sell it waits 30 bars before re-entering, so one
    breakout cannot whipsaw it twice.
  * It never reads the clock, the environment, or any file; every decision
    is a pure function of the bars the harness sent, so two runs agree
    byte for byte. No randomness is used at all.

Units: prices are ints at price_scale 5, quantities at qty_scale 8, quote
amounts are ints in micro-USDC (quote_scale 6). The vendored shim owns the
wire; this file only decides orders.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# Lookback for the breakout channel, in 1-minute bars (~3h20m). The dev
# window is flat across the whole 180-260 bar plateau (identical trades),
# so 200 sits at the plateau's centre rather than at a tuned edge.
LOOKBACK = 200
# Take-profit and trailing-stop, as fractions of price.
TAKE_PROFIT = 0.02
TRAIL_STOP = 0.01
# Bars to wait after a sell before a new entry.
COOLDOWN_BARS = 30
# Volatility window for position sizing, in 1-minute bars, and the
# minimum fraction of cash deployed on a valid signal. Sizing compares
# the recent per-minute noise, scaled to an hour, against the
# take-profit target: size = TP / (SIZE_SCALE * hourly noise), clamped
# to [SIZE_FLOOR, 1]. SIZE_SCALE = 2 was grid-validated on the dev
# window: same signals and exits as scale 4, dev PnL +$12.87 vs +$6.16,
# max drawdown 1.09%, and every neighbouring sizing cell profitable.
VOL_WINDOW = 60
SIZE_FLOOR = 0.5
SIZE_SCALE = 2.0
# Max slippage vs the latest close, in bps. Fills land ~13 bps from the
# open (4 fee + 2 modelled + ~7 impact); 200 bps leaves room for the
# open-to-close drift of a fast minute without ever accepting a wild fill.
MAX_SLIPPAGE_BPS = 200


class BreakoutSurfer:
    """Keeps the close history and the open trade's reference prices."""

    def __init__(self):
        self.closes = []          # close prices (ints), oldest first
        self.entry_price = None   # fill price of the open position, or None
        self.peak_price = None    # highest close since entry, or None
        self.cool_until = -1      # seq index before which no new entry

    def _log_return(self, bars_back):
        if len(self.closes) <= bars_back:
            return None
        now = self.closes[-1]
        then = self.closes[-1 - bars_back]
        if then <= 0:
            return None
        return math.log(now / then)

    def _recent_vol(self):
        """Sample stdev of 1-min log returns over the recent window.

        Returns None when there is not enough history yet. Pure
        function of the closes seen so far, so it is deterministic.
        """
        n = min(VOL_WINDOW, len(self.closes) - 1)
        if n < 30:
            return None
        rets = [
            math.log(self.closes[i] / self.closes[i - 1])
            for i in range(len(self.closes) - n, len(self.closes))
            if self.closes[i - 1] > 0
        ]
        if len(rets) < 30:
            return None
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        return math.sqrt(var)

    def _size_fraction(self):
        """Fraction of cash to deploy on a valid signal, in [0.5, 1]."""
        vol = self._recent_vol()
        if vol is None or vol <= 0:
            return 1.0
        hourly_noise = vol * math.sqrt(60)
        frac = TAKE_PROFIT / (SIZE_SCALE * hourly_noise)
        return min(1.0, max(SIZE_FLOOR, frac))

    def on_batch(self, state, batch):
        if state.warming_up:
            return []
        # Reconcile the open trade from the fills this batch reports
        # FIRST, before any bar lookup: a batch can carry a fill in a
        # minute with no bar, and skipping it would leave entry_price /
        # cool_until stale and permit an unintended immediate re-entry
        # after a sell.
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            if fill["side"] == "buy":
                self.entry_price = int(fill["price"])
                self.peak_price = self.entry_price
            elif fill["side"] == "sell":
                self.entry_price = None
                self.peak_price = None
                self.cool_until = state.seq + COOLDOWN_BARS
        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        close = int(bar["c"])
        self.closes.append(close)
        if len(self.closes) > LOOKBACK + 260:
            del self.closes[: len(self.closes) - (LOOKBACK + 260)]

        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0

        if qty > 0:
            if self.entry_price is None:
                # Position held but no fill seen (e.g. restarted mid-trade):
                # anchor on the position's cost basis from the account.
                # value = qty * price / 10**7 (quote 6, qty 8, price 5),
                # so price = cost * 10**7 / qty.
                self.entry_price = holding.cost * 10 ** 7 // qty if qty else close
                self.peak_price = max(close, self.entry_price)
            if close > self.peak_price:
                self.peak_price = close
            gain = close / self.entry_price - 1.0
            giveback = 1.0 - close / self.peak_price if self.peak_price else 0.0
            broke_down = (
                len(self.closes) > LOOKBACK
                and close < min(self.closes[-LOOKBACK - 1 : -1])
            )
            if gain >= TAKE_PROFIT or giveback >= TRAIL_STOP or broke_down:
                return [
                    {
                        "side": "sell",
                        "symbol": SYMBOL,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                ]
            return []

        # Flat: look for a fresh multi-hour breakout.
        if state.seq < self.cool_until:
            return []
        if len(self.closes) <= LOOKBACK:
            return []
        if close <= max(self.closes[-LOOKBACK - 1 : -1]):
            return []
        r60 = self._log_return(60)
        r240 = self._log_return(240)
        if r60 is None or r240 is None or r60 <= 0 or r240 <= 0:
            return []
        spend = min(state.cash, state.weight_room(SYMBOL))
        # Volatility-scaled sizing: shrink the buy when 1-min noise is
        # high relative to the take-profit target, floored at half cash.
        spend = int(spend * self._size_fraction())
        if spend < int(state.hello["fees"]["min_notional_quote_units"]):
            return []
        return [
            {
                "side": "buy",
                "symbol": SYMBOL,
                "notional_quote_units": spend,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        ]


def main():
    bot = BreakoutSurfer()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
