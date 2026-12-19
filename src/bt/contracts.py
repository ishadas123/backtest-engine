"""Module contracts. v1, FROZEN 29 Nov 2026 (owner approved). Changing one needs an ADR.
v1.1 (12 Dec 2026, owner approved, docs/ADR-0004): Order.attached_stop_pct, optional, default None (additive).

See docs/CONTRACTS_V1_REVIEW.md for what changed from v0 and why.

Every stream builds against these types.
Rules encoded here:
  * strategies see closed bars only (BarView exposes no open bar);
  * an order created on bar N is filled on bar N+1 (engine rule, tested);
  * prices are Decimal; timestamps are naive IST datetimes;
  * time intervals are half-open: bars(start, end) returns start <= ts < end;
  * BarView.now is the END time of the last closed bar (the moment the decision is made);
  * quantity on Order, Fill and positions is in LOTS (owner decision, 29 Nov). Units = lots * Instrument.lot_size,
    and lot_size is read per instrument from the catalog (it changed over the years). Indices and
    equity use lot_size 1. CostModel.cost receives UNITS: the engine converts before calling it;
  * a limit order that is not filled on its next bar stays open until the session ends, then is cancelled.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Mapping, Protocol, Sequence, runtime_checkable


class Segment(str, Enum):
    INDEX = "INDEX"
    EQ = "EQ"
    FUT = "FUT"
    OPT = "OPT"


class OptionType(str, Enum):
    CE = "CE"
    PE = "PE"


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class DataTier(str, Enum):
    A_EOD = "A_EOD"   # end-of-day exchange files
    B_1M = "B_1M"     # 1-minute candles (Kite, recorded or vendor)


class PriceOrigin(str, Enum):
    OBSERVED = "OBSERVED"
    MODELED = "MODELED"   # opt-in only, always labelled


@dataclass(frozen=True)
class Instrument:
    instrument_id: int
    underlying: str
    segment: Segment
    expiry: date | None = None
    strike: Decimal | None = None
    option_type: OptionType | None = None
    lot_size: int = 1
    tradingsymbol: str = ""


@dataclass(frozen=True)
class Bar:
    instrument_id: int
    ts: datetime            # bar START time, naive IST
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int = 0
    oi: int | None = None
    origin: PriceOrigin = PriceOrigin.OBSERVED


@dataclass(frozen=True)
class Order:
    order_id: int
    instrument_id: int
    side: Side
    quantity: int           # in LOTS; units = quantity * Instrument.lot_size
    order_type: OrderType = OrderType.MARKET
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    created_bar_ts: datetime | None = None   # fills no earlier than the NEXT bar
    group_id: str | None = None              # ties the legs of one structure (e.g. an iron fly) together
    attached_stop_pct: Decimal | None = None  # v1.1: when this order fills, the engine attaches a protective STOP this many percent
                                              # from the ACTUAL fill price (above a SELL fill, below a BUY fill), watched from the same bar


@dataclass(frozen=True)
class Fill:
    order_id: int
    instrument_id: int
    ts: datetime
    side: Side
    quantity: int           # in LOTS, same as Order.quantity
    price: Decimal
    costs: Decimal          # total of all cost components for this fill


@runtime_checkable
class DataProvider(Protocol):
    """Candle access. Kite adapter, recorder, replay and vendor all implement this."""

    def bars(self, instrument_id: int, start: datetime, end: datetime,
             timeframe_minutes: int) -> Sequence[Bar]: ...

    def data_tier(self) -> DataTier: ...


@runtime_checkable
class InstrumentCatalog(Protocol):
    def resolve(self, underlying: str, segment: Segment, expiry: date | None = None,
                strike: Decimal | None = None,
                option_type: OptionType | None = None) -> Instrument | None: ...

    def expiries(self, underlying: str, on_date: date) -> Sequence[date]: ...

    def trading_days(self, start: date, end: date) -> Sequence[date]: ...


@dataclass(frozen=True)
class BarView:
    """What a strategy may see at decision time: closed bars only."""
    now: datetime
    history: Mapping[int, Sequence[Bar]] = field(default_factory=dict)
    positions: Mapping[int, int] = field(default_factory=dict)   # instrument_id -> signed LOTS held now (v1 rule)


@runtime_checkable
class Strategy(Protocol):
    """Reusable by a future live worker. Pure function of what it is shown."""

    def on_bar(self, view: BarView) -> Sequence[Order]: ...


@runtime_checkable
class CostModel(Protocol):
    def cost(self, segment: Segment, side: Side, quantity: int, price: Decimal,  # quantity in UNITS
             on_date: date, is_exercise: bool = False) -> Decimal: ...


@runtime_checkable
class Portfolio(Protocol):
    def apply_fill(self, fill: Fill) -> None: ...

    def mark(self, ts: datetime, prices: Mapping[int, Decimal]) -> Decimal: ...

    def positions(self) -> Mapping[int, int]: ...      # instrument_id -> signed quantity in LOTS


@dataclass(frozen=True)
class RunConfig:
    """Frozen snapshot stored as JSON; a run is launched with run_id only."""
    strategy: str
    params: Mapping[str, object]
    start: date
    end: date
    data_tier: DataTier
    seed: int = 0
    initial_capital: Decimal = Decimal("0")
    allow_modeled_prices: bool = False     # MODELED prices are opt-in and always labelled
