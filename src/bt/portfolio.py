"""Portfolio: positions in LOTS, average-cost PnL in money, a trade log and an equity curve.

Money rules (each has a test):
  * units = lots x Instrument.lot_size. Prices are per unit. PnL = (exit - entry) x units for a long position,
    the reverse for a short one.
  * Costs are paid on every fill and reduce cash at once. Net PnL of a trade = gross PnL - its share of entry and
    exit costs.
  * equity = initial capital + realised gross PnL - all costs + unrealised PnL at the marked prices.
  * A fill larger than the open position closes it and opens the rest in the other direction.
  * There is no margin model yet: cash may go negative. Margin is a Phase 2 item (open item O18).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Mapping

from bt.contracts import Fill, Instrument, Side


class PortfolioError(Exception):
    pass


@dataclass(frozen=True)
class TradeRecord:
    instrument_id: int
    direction: str            # LONG or SHORT
    entry_ts: datetime
    exit_ts: datetime
    lots: int
    entry_price: Decimal
    exit_price: Decimal
    gross_pnl: Decimal
    costs: Decimal
    net_pnl: Decimal


@dataclass
class _Pos:
    lots: int = 0                          # signed
    avg_price: Decimal = Decimal("0")      # per unit
    entry_ts: datetime | None = None
    entry_costs: Decimal = Decimal("0")    # costs of the fills that built the open position


class SimplePortfolio:
    def __init__(self, instruments: Mapping[int, Instrument], initial_capital: Decimal | str | int = 0):
        self._inst = dict(instruments)
        self.initial_capital = Decimal(str(initial_capital))
        self.realised_gross = Decimal("0")
        self.total_costs = Decimal("0")
        self._pos: dict[int, _Pos] = {}
        self.trades: list[TradeRecord] = []
        self.curve: list[tuple[datetime, Decimal]] = []

    # ---- contracts.Portfolio
    def positions(self) -> dict[int, int]:
        return {i: p.lots for i, p in self._pos.items() if p.lots != 0}

    def apply_fill(self, fill: Fill) -> None:
        inst = self._inst.get(fill.instrument_id)
        if inst is None:
            raise PortfolioError(f"unknown instrument {fill.instrument_id}")
        if fill.quantity <= 0:
            raise PortfolioError("fill quantity must be positive lots")
        signed = fill.quantity if fill.side == Side.BUY else -fill.quantity
        pos = self._pos.setdefault(fill.instrument_id, _Pos())
        lot = Decimal(inst.lot_size)
        self.total_costs += fill.costs
        if pos.lots == 0 or (pos.lots > 0) == (signed > 0):
            old_units, new_units = abs(pos.lots) * lot, abs(signed) * lot
            pos.avg_price = (pos.avg_price * old_units + fill.price * new_units) / (old_units + new_units)
            pos.lots += signed
            pos.entry_costs += fill.costs
            pos.entry_ts = pos.entry_ts or fill.ts
            return
        closing = min(abs(signed), abs(pos.lots))
        frac_pos = Decimal(closing) / Decimal(abs(pos.lots))
        frac_fill = Decimal(closing) / Decimal(abs(signed))
        direction = 1 if pos.lots > 0 else -1
        gross = (fill.price - pos.avg_price) * Decimal(closing) * lot * direction
        costs = pos.entry_costs * frac_pos + fill.costs * frac_fill
        self.realised_gross += gross
        self.trades.append(TradeRecord(
            instrument_id=fill.instrument_id, direction="LONG" if direction > 0 else "SHORT",
            entry_ts=pos.entry_ts or fill.ts, exit_ts=fill.ts, lots=closing, entry_price=pos.avg_price,
            exit_price=fill.price, gross_pnl=gross, costs=costs, net_pnl=gross - costs))
        pos.entry_costs -= pos.entry_costs * frac_pos
        pos.lots += signed if abs(signed) <= abs(pos.lots) else -pos.lots
        remaining = abs(signed) - closing
        if pos.lots == 0:
            pos.avg_price, pos.entry_ts, pos.entry_costs = Decimal("0"), None, Decimal("0")
        if remaining:                                   # flipped: the rest opens the other way
            pos.lots = remaining if signed > 0 else -remaining
            pos.avg_price = fill.price
            pos.entry_ts = fill.ts
            pos.entry_costs = fill.costs * (Decimal(remaining) / Decimal(abs(signed)))

    def unrealised(self, prices: Mapping[int, Decimal]) -> Decimal:
        total = Decimal("0")
        for iid, p in self._pos.items():
            if p.lots:
                if iid not in prices:
                    raise PortfolioError(f"no price to mark instrument {iid}")
                total += (prices[iid] - p.avg_price) * Decimal(p.lots) * Decimal(self._inst[iid].lot_size)
        return total

    def equity(self, prices: Mapping[int, Decimal]) -> Decimal:
        return self.initial_capital + self.realised_gross - self.total_costs + self.unrealised(prices)

    def mark(self, ts: datetime, prices: Mapping[int, Decimal]) -> Decimal:
        eq = self.equity(prices)
        self.curve.append((ts, eq))
        return eq
