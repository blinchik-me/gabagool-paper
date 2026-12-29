"""Gamma API — discovery of active Up/Down windows."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import settings


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass
class UpDownMarket:
    condition_id: str
    slug: str
    question: str
    token_up: str
    token_down: str
    end_date: datetime
    event_start: datetime
    fee_rate: float
    # Справочные цены из Gamma (outcomePrices), порядок = Up, Down — подставляем, если в CLOB нет ask
    ref_up: float | None = None
    ref_down: float | None = None


def _parse_clob_token_ids(raw: Any) -> tuple[str, str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
        except json.JSONDecodeError:
            return None
    elif isinstance(raw, list) and len(raw) >= 2:
        arr = raw
    else:
        return None
    if len(arr) < 2:
        return None
    return str(arr[0]), str(arr[1])


def _parse_outcome_prices(m: dict[str, Any]) -> tuple[float | None, float | None]:
    raw = m.get("outcomePrices")
    if raw is None:
        return None, None
    if isinstance(raw, str):
        try:
            arr = json.loads(raw)
        except json.JSONDecodeError:
            return None, None
    elif isinstance(raw, list):
        arr = raw
    else:
        return None, None
    if len(arr) < 2:
        return None, None
    try:
        return float(arr[0]), float(arr[1])
    except (TypeError, ValueError):
        return None, None


def _fee_from_market(m: dict[str, Any]) -> float:
    fs = m.get("feeSchedule") or {}
    rate = fs.get("rate")
    if isinstance(rate, (int, float)):
        return float(rate)
    return settings.taker_fee_rate


async def fetch_active_window(client: httpx.AsyncClient) -> UpDownMarket | None:
    """Pick the current acceptingOrders market in the configured series."""
    params = {
        "series_slug": settings.series_slug,
        "active": "true",
        "closed": "false",
        "limit": "25",
        "order": "endDate",
        "ascending": "true",
    }
    r = await client.get(f"{settings.gamma_base}/events", params=params, timeout=30.0)
    r.raise_for_status()
    events: list[dict[str, Any]] = r.json()
    now = datetime.now(timezone.utc)

    candidates: list[tuple[datetime, UpDownMarket]] = []

    for ev in events:
        markets = ev.get("markets") or []
        if not markets:
            continue
        m = markets[0]
        if not m.get("acceptingOrders", False):
            continue
        tokens = _parse_clob_token_ids(m.get("clobTokenIds"))
        if not tokens:
            continue
        end = _parse_dt(m.get("endDate"))
        ev_start = _parse_dt(m.get("eventStartTime")) or _parse_dt(ev.get("startTime"))
        if not end or not ev_start:
            continue

        if end <= now:
            continue
        if (end - now).total_seconds() < settings.settlement_buffer_sec:
            continue

        # Not yet started
        if ev_start > now:
            continue

        ref_u, ref_d = _parse_outcome_prices(m)
        ud = UpDownMarket(
            condition_id=str(m.get("conditionId", "")),
            slug=str(m.get("slug", ev.get("slug", ""))),
            question=str(m.get("question", "")),
            token_up=tokens[0],
            token_down=tokens[1],
            end_date=end,
            event_start=ev_start,
            fee_rate=_fee_from_market(m),
            ref_up=ref_u,
            ref_down=ref_d,
        )
        if ud.condition_id:
            candidates.append((end, ud))

    if not candidates:
        return None
    # Closest resolving = current window among started events
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]
