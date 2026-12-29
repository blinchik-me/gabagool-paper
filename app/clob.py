"""CLOB REST — лучший bid/ask и **размер на лучшем уровне** (для paper-реализма)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings
from app.gamma import UpDownMarket

# Схлопываем цены уровней (строки/дрейф float).
_PRICE_KEY_DP = 6


def _pkey(p: float) -> float:
    return round(float(p), _PRICE_KEY_DP)


def _sum_size_at_best(levels: list[tuple[float, float]], best: float) -> float:
    """Суммарный size на лучшей цене (несколько заявок на одном уровне)."""
    if not levels:
        return 0.0
    t = _pkey(best)
    total = 0.0
    for px, sz in levels:
        if _pkey(px) == t:
            total += sz
    return total


def _parse_side(raw: list[Any]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for row in raw or []:
        if not isinstance(row, dict):
            continue
        try:
            p = float(row["price"])
            s = float(row.get("size", 0) or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if s < 0:
            continue
        out.append((p, s))
    return out


@dataclass
class TopOfBook:
    bid: float | None = None
    bid_size: float = 0.0
    ask: float | None = None
    ask_size: float = 0.0


def _top_from_levels(bid_levels: list[tuple[float, float]], ask_levels: list[tuple[float, float]]) -> TopOfBook:
    best_bid = max((p for p, _ in bid_levels), default=None)
    best_ask = min((p for p, _ in ask_levels), default=None)
    bid_sz = _sum_size_at_best(bid_levels, best_bid) if best_bid is not None else 0.0
    ask_sz = _sum_size_at_best(ask_levels, best_ask) if best_ask is not None else 0.0
    return TopOfBook(bid=best_bid, bid_size=bid_sz, ask=best_ask, ask_size=ask_sz)


def _top_of_book(book: dict[str, Any]) -> TopOfBook:
    bid_levels = _parse_side(book.get("bids"))
    ask_levels = _parse_side(book.get("asks"))
    top = _top_from_levels(bid_levels, ask_levels)

    ltp = book.get("last_trade_price")
    if ltp is not None and str(ltp).strip() != "":
        try:
            p = float(ltp)
            if top.bid is None:
                top = TopOfBook(bid=p, bid_size=0.0, ask=top.ask, ask_size=top.ask_size)
            if top.ask is None:
                # Синтетический ask без глубины — хедж по этой цене запрещаем (ask_size=0).
                top = TopOfBook(bid=top.bid, bid_size=top.bid_size, ask=p, ask_size=0.0)
        except (TypeError, ValueError):
            pass

    return top


def _merge_gamma_refs(
    books: dict[str, TopOfBook],
    market: UpDownMarket,
) -> dict[str, TopOfBook]:
    out = dict(books)

    def fill(tid: str, ref: float | None) -> None:
        if ref is None:
            return
        t = out.get(tid) or TopOfBook()
        nb, nsb, na, nsa = t.bid, t.bid_size, t.ask, t.ask_size
        if na is None:
            na = ref
            nsa = 0.0  # нет реальной глубины по Gamma
        if nb is None:
            nb = ref
            nsb = 0.0
        out[tid] = TopOfBook(bid=nb, bid_size=nsb, ask=na, ask_size=nsa)

    fill(market.token_up, market.ref_up)
    fill(market.token_down, market.ref_down)
    return out


async def _one_book(client: httpx.AsyncClient, token_id: str) -> tuple[str, TopOfBook]:
    r = await client.get(f"{settings.clob_base}/book", params={"token_id": token_id}, timeout=30.0)
    r.raise_for_status()
    data: dict[str, Any] = r.json()
    return token_id, _top_of_book(data)


async def fetch_books(client: httpx.AsyncClient, market: UpDownMarket) -> dict[str, TopOfBook]:
    a, b = await asyncio.gather(
        _one_book(client, market.token_up),
        _one_book(client, market.token_down),
    )
    raw = dict([a, b])
    return _merge_gamma_refs(raw, market)
