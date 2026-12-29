"""Paper portfolio (virtual USDC, no on-chain orders)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any


@dataclass
class TradeRecord:
    ts: str
    market_slug: str
    condition_id: str
    kind: str  # leg1 | hedge | stop | window_exit
    side: str  # up | down
    shares: float
    price: float
    fee_rate: float
    cash_delta: float
    note: str


class PaperPortfolio:
    def __init__(self, starting_cash: float) -> None:
        self._lock = Lock()
        self.cash_usd = float(starting_cash)
        self.starting_cash = float(starting_cash)
        self.trades: list[TradeRecord] = []
        # Полные пары (одинаковое число шеров UP+DOWN): при экспирации — $1 за шер пары; до смены окна считаем как ожидаемую выплату.
        self._pending_matched_shares: dict[str, float] = {}

    def apply_buy(self, *, slug: str, condition_id: str, kind: str, side: str, shares: float, price: float, fee_rate: float, note: str) -> bool:
        if shares <= 0 or price <= 0:
            return False
        gross = shares * price
        fee = gross * fee_rate
        total = gross + fee
        with self._lock:
            if total > self.cash_usd + 1e-9:
                return False
            self.cash_usd -= total
            self.trades.append(
                TradeRecord(
                    ts=datetime.now(timezone.utc).isoformat(),
                    market_slug=slug,
                    condition_id=condition_id,
                    kind=kind,
                    side=side,
                    shares=shares,
                    price=price,
                    fee_rate=fee_rate,
                    cash_delta=-total,
                    note=note,
                )
            )
        return True

    def note_matched_pair(self, condition_id: str, shares: float) -> None:
        """После успешного hedge: S шеров UP + S DOWN → при резолве рынка выплата $·S (один исход даёт $1/шер)."""
        if shares <= 0 or not condition_id:
            return
        with self._lock:
            self._pending_matched_shares[condition_id] = self._pending_matched_shares.get(condition_id, 0.0) + shares

    def settle_condition(self, condition_id: str) -> float:
        """Смена 15m окна: зачисляем виртуальную выплату по набранным парам этого condition_id."""
        if not condition_id:
            return 0.0
        with self._lock:
            s = self._pending_matched_shares.pop(condition_id, 0.0)
            if s <= 0:
                return 0.0
            credit = s * 1.0
            self.cash_usd += credit
            return credit

    def equity_usd(self) -> float:
        with self._lock:
            pending = sum(self._pending_matched_shares.values())
            return float(self.cash_usd + pending)

    def apply_sell(self, *, slug: str, condition_id: str, kind: str, side: str, shares: float, price: float, fee_rate: float, note: str) -> None:
        gross = shares * price
        fee = gross * fee_rate
        net = gross - fee
        with self._lock:
            self.cash_usd += net
            self.trades.append(
                TradeRecord(
                    ts=datetime.now(timezone.utc).isoformat(),
                    market_slug=slug,
                    condition_id=condition_id,
                    kind=kind,
                    side=side,
                    shares=shares,
                    price=price,
                    fee_rate=fee_rate,
                    cash_delta=net,
                    note=note,
                )
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            pending = sum(self._pending_matched_shares.values())
            equity = float(self.cash_usd + pending)
            return {
                "cash_usd": round(self.cash_usd, 4),
                "pending_settlement_usd": round(pending, 4),
                "equity_usd": round(equity, 4),
                "starting_cash_usd": self.starting_cash,
                "total_pnl_usd": round(equity - self.starting_cash, 4),
                "cash_only_pnl_usd": round(self.cash_usd - self.starting_cash, 4),
                "trade_count": len(self.trades),
            }

    def recent_trades(self, n: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.trades[-n:]
        return [
            {
                "ts": t.ts,
                "slug": t.market_slug,
                "kind": t.kind,
                "side": t.side,
                "shares": round(t.shares, 4),
                "price": round(t.price, 4),
                "cash_delta": round(t.cash_delta, 4),
                "note": t.note,
            }
            for t in reversed(rows)
        ]
