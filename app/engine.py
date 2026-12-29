"""Background loop: Gamma discovery + CLOB quotes + dump/hedge paper logic."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

import httpx

from app.clob import TopOfBook, fetch_books
from app.config import settings
from app.gamma import fetch_active_window
from app.paper import PaperPortfolio

logger = logging.getLogger(__name__)


@dataclass
class PricePoint:
    ts: float
    ask: float


class TradingEngine:
    def __init__(self, portfolio: PaperPortfolio) -> None:
        self.portfolio = portfolio
        self._http: httpx.AsyncClient | None = None
        self._task: asyncio.Task[None] | None = None

        self.halted = False
        self.halt_reason = ""

        self._day = date.today()
        self._day_start_equity = portfolio.equity_usd()

        self.phase: str = "idle"
        self.leg1_side: str | None = None
        self.leg1_shares: float = 0.0
        self.leg1_avg_px: float = 0.0
        self.leg1_started_mono: float = 0.0

        self.up_hist: deque[PricePoint] = deque(maxlen=500)
        self.down_hist: deque[PricePoint] = deque(maxlen=500)

        self.last_market: dict[str, Any] | None = None
        self.last_quotes: dict[str, Any] = {}
        self.last_pair_cost: float | None = None
        self.signals: list[dict[str, Any]] = []

        self._last_condition_id: str | None = None
        self._depth_sig_throttle_key: str | None = None
        self._depth_sig_throttle_mono: float = 0.0

    def _log_signal(self, msg: str, **extra: Any) -> None:
        row = {"ts": datetime.now(timezone.utc).isoformat(), "msg": msg, **extra}
        self.signals.append(row)
        if len(self.signals) > settings.log_buffer:
            self.signals = self.signals[-settings.log_buffer :]
        logger.info("%s %s", msg, extra)

    def _rollover_day(self) -> None:
        today = date.today()
        if today != self._day:
            self._day = today
            self._day_start_equity = self.portfolio.equity_usd()

    def _daily_pnl(self) -> float:
        self._rollover_day()
        return self.portfolio.equity_usd() - self._day_start_equity

    def _reset_cycle(self) -> None:
        self.phase = "idle"
        self.leg1_side = None
        self.leg1_shares = 0.0
        self.leg1_avg_px = 0.0
        self.leg1_started_mono = 0.0
        self._depth_sig_throttle_key = None
        self._depth_sig_throttle_mono = 0.0

    def _log_depth_skip(self, *, msg: str, now_mono: float, **extra: Any) -> None:
        key = f"{msg}|" + "|".join(f"{k}={extra[k]}" for k in sorted(extra))
        if (
            key == self._depth_sig_throttle_key
            and (now_mono - self._depth_sig_throttle_mono) < settings.signal_depth_throttle_sec
        ):
            return
        self._depth_sig_throttle_key = key
        self._depth_sig_throttle_mono = now_mono
        self._log_signal(msg, **extra)

    def _trim_hist(self, hist: deque[PricePoint], now: float) -> None:
        cutoff = now - settings.dump_lookback_sec
        while hist and hist[0].ts < cutoff:
            hist.popleft()

    def _dump_detected(self, now: float, side: str, ask: float, hist: deque[PricePoint]) -> bool:
        self._trim_hist(hist, now)
        if len(hist) < 2:
            return False
        peak = max(p.ask for p in hist)
        if peak <= 1e-9:
            return False
        drop = (peak - ask) / peak
        return drop >= settings.dump_drop_threshold

    async def _tick(self) -> None:
        assert self._http is not None
        if self.halted:
            return

        self._rollover_day()
        if self._daily_pnl() <= -settings.max_daily_loss_usd:
            self.halted = True
            self.halt_reason = "max_daily_loss"
            self._log_signal("halt", reason=self.halt_reason)
            return

        m = await fetch_active_window(self._http)
        if not m:
            self.last_market = None
            self.last_quotes = {}
            return

        now_mono = asyncio.get_running_loop().time()
        now_wall = datetime.now(timezone.utc)

        if self._last_condition_id and self._last_condition_id != m.condition_id:
            old_cid = self._last_condition_id
            if settings.window_unhedged_exit_enabled and self.phase == "leg1_open" and self.leg1_side:
                qu = self.last_quotes.get("up") or {}
                qd = self.last_quotes.get("down") or {}
                bid_exit = qu.get("bid") if self.leg1_side == "up" else qd.get("bid")
                if bid_exit is None or (isinstance(bid_exit, (int, float)) and bid_exit <= 0):
                    bid_exit = self.leg1_avg_px * 0.5
                fee_old = float(self.last_market.get("fee_rate", m.fee_rate)) if self.last_market else m.fee_rate
                slug_old = str((self.last_market or {}).get("slug", m.slug))
                self.portfolio.apply_sell(
                    slug=slug_old,
                    condition_id=old_cid,
                    kind="window_exit",
                    side=self.leg1_side,
                    shares=self.leg1_shares,
                    price=float(bid_exit),
                    fee_rate=fee_old,
                    note="window change unhedged",
                )
                self._log_signal("window_leg1_exit", side=self.leg1_side, bid=bid_exit)
            settled = self.portfolio.settle_condition(old_cid)
            if settled > 0:
                self._log_signal("settle", condition_id=old_cid, credit_usd=round(settled, 4))
            self._log_signal("window_change", slug=m.slug)
            self._reset_cycle()
            self.up_hist.clear()
            self.down_hist.clear()
        self._last_condition_id = m.condition_id

        books = await fetch_books(self._http, m)
        up_tob = books.get(m.token_up) or TopOfBook()
        dn_tob = books.get(m.token_down) or TopOfBook()
        bid_up, ask_up = up_tob.bid, up_tob.ask
        bid_dn, ask_dn = dn_tob.bid, dn_tob.ask

        if ask_up is None or ask_dn is None:
            self._log_signal("missing_quotes", slug=m.slug)
            return

        secs_into = (now_wall - m.event_start).total_seconds()
        time_to_end = (m.end_date - now_wall).total_seconds()

        self.last_market = {
            "slug": m.slug,
            "question": m.question,
            "condition_id": m.condition_id,
            "end_date": m.end_date.isoformat(),
            "event_start": m.event_start.isoformat(),
            "secs_into_window": round(secs_into, 1),
            "secs_to_end": round(time_to_end, 1),
            "fee_rate": m.fee_rate,
        }
        self.last_quotes = {
            "up": {
                "bid": bid_up,
                "ask": ask_up,
                "bid_size": round(up_tob.bid_size, 4),
                "ask_size": round(up_tob.ask_size, 4),
            },
            "down": {
                "bid": bid_dn,
                "ask": ask_dn,
                "bid_size": round(dn_tob.bid_size, 4),
                "ask_size": round(dn_tob.ask_size, 4),
            },
        }

        # Update history (after we may read dump — use pre-append snapshot for peak)
        dump_side: str | None = None
        if self._dump_detected(now_mono, "up", ask_up, self.up_hist):
            dump_side = "up"
        elif self._dump_detected(now_mono, "down", ask_dn, self.down_hist):
            dump_side = "down"

        self.up_hist.append(PricePoint(now_mono, ask_up))
        self.down_hist.append(PricePoint(now_mono, ask_dn))

        if self.phase == "idle":
            if secs_into > settings.probe_window_sec:
                return
            if time_to_end <= settings.settlement_buffer_sec:
                return
            if dump_side is None:
                return
            if settings.leg1_notional_usd > settings.max_position_usd:
                self._log_signal("skip_leg1_max_position")
                return

            px = ask_up if dump_side == "up" else ask_dn
            fee = m.fee_rate
            shares = settings.leg1_notional_usd / px
            gross = shares * px
            if gross * (1 + fee) > settings.max_position_usd:
                shares = settings.max_position_usd / (px * (1 + fee))

            entry_tob = up_tob if dump_side == "up" else dn_tob
            if settings.require_leg1_ask_depth and (entry_tob.ask_size or 0.0) + 1e-9 < shares:
                self._log_depth_skip(
                    "leg1_skip_depth",
                    now_mono=now_mono,
                    side=dump_side,
                    need=round(shares, 4),
                    have=round(entry_tob.ask_size, 4),
                )
                return

            ok = self.portfolio.apply_buy(
                slug=m.slug,
                condition_id=m.condition_id,
                kind="leg1",
                side=dump_side,
                shares=shares,
                price=px,
                fee_rate=fee,
                note=f"dump {dump_side} ask={px:.4f}",
            )
            if not ok:
                self._log_signal("leg1_skip_insufficient_cash")
                return

            self.phase = "leg1_open"
            self.leg1_side = dump_side
            self.leg1_shares = shares
            self.leg1_avg_px = px
            self.leg1_started_mono = now_mono
            self._log_signal("leg1", side=dump_side, shares=round(shares, 4), price=px)
            return

        if self.phase == "leg1_open":
            assert self.leg1_side is not None
            fee = m.fee_rate
            other_tob = dn_tob if self.leg1_side == "up" else up_tob
            other_ask = other_tob.ask
            if other_ask is None:
                return
            pair_gross = self.leg1_avg_px + other_ask
            self.last_pair_cost = pair_gross

            depth_ok = (not settings.require_hedge_ask_depth) or (
                (other_tob.ask_size or 0.0) + 1e-9 >= self.leg1_shares
            )
            if not depth_ok:
                self._log_depth_skip(
                    "hedge_skip_depth",
                    now_mono=now_mono,
                    need=round(self.leg1_shares, 4),
                    have=round(other_tob.ask_size, 4),
                )

            if settings.fee_aware_hedge_gate:
                pair_post_fee = self.leg1_avg_px * (1 + fee) + other_ask * (1 + fee)
                price_ok = pair_post_fee <= 1.0 - settings.pair_profit_buffer
            else:
                price_ok = pair_gross <= settings.target_pair_cost

            if depth_ok and price_ok:
                other_side = "down" if self.leg1_side == "up" else "up"
                ok = self.portfolio.apply_buy(
                    slug=m.slug,
                    condition_id=m.condition_id,
                    kind="hedge",
                    side=other_side,
                    shares=self.leg1_shares,
                    price=other_ask,
                    fee_rate=fee,
                    note=f"hedge pair_gross={pair_gross:.4f}",
                )
                if ok:
                    self.portfolio.note_matched_pair(m.condition_id, self.leg1_shares)
                    self._log_signal("hedge", pair_cost=round(pair_gross, 4), side=other_side)
                    self._reset_cycle()
                    self.last_pair_cost = None
                else:
                    self._log_signal("hedge_failed_cash")
                return

            if settings.hedge_timeout_stop_enabled and (
                now_mono - self.leg1_started_mono >= settings.hedge_timeout_sec
            ):
                bid_exit = bid_up if self.leg1_side == "up" else bid_dn
                if bid_exit is None or bid_exit <= 0:
                    bid_exit = self.leg1_avg_px * 0.5
                self.portfolio.apply_sell(
                    slug=m.slug,
                    condition_id=m.condition_id,
                    kind="stop",
                    side=self.leg1_side,
                    shares=self.leg1_shares,
                    price=bid_exit,
                    fee_rate=fee,
                    note="hedge timeout",
                )
                self._log_signal("stop_timeout", bid=bid_exit)
                self._reset_cycle()
                self.last_pair_cost = None

    async def run_forever(self) -> None:
        self._http = httpx.AsyncClient(headers={"User-Agent": "gabagool-paper/1.0"})
        try:
            while True:
                try:
                    await self._tick()
                except Exception:
                    logger.exception("tick failed")
                await asyncio.sleep(settings.poll_interval_sec)
        finally:
            await self._http.aclose()
            self._http = None

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._task = asyncio.create_task(self.run_forever(), name="engine")

    def status(self) -> dict[str, Any]:
        snap = self.portfolio.snapshot()
        return {
            **snap,
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "phase": self.phase,
            "leg1_side": self.leg1_side,
            "leg1_shares": round(self.leg1_shares, 4) if self.leg1_shares else 0.0,
            "leg1_avg_px": round(self.leg1_avg_px, 4) if self.leg1_avg_px else None,
            "last_pair_cost": None if self.last_pair_cost is None else round(self.last_pair_cost, 4),
            "daily_pnl_usd": round(self._daily_pnl(), 4),
            "market": self.last_market,
            "quotes": self.last_quotes,
        }
