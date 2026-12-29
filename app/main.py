from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from app.auth_middleware import BasicAuthMiddleware
from app.config import settings
from app.engine import TradingEngine
from app.paper import PaperPortfolio

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

portfolio = PaperPortfolio(settings.starting_balance_usd)
engine = TradingEngine(portfolio)

_DASHBOARD = Path(__file__).resolve().parent / "static" / "dashboard.html"


@asynccontextmanager
async def lifespan(_: FastAPI):
    engine.start()
    yield
    t = engine._task
    if t and not t.done():
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Gabagool-style paper trader", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
_u, _p = settings.dashboard_auth_user, settings.dashboard_auth_password
if (_u or "").strip() and (_p or "").strip():
    app.add_middleware(
        BasicAuthMiddleware,
        user=_u.strip(),
        password=_p.strip(),
    )
else:
    logging.getLogger(__name__).warning(
        "Basic Auth выключен: задайте DASHBOARD_AUTH_USER и DASHBOARD_AUTH_PASSWORD "
        "(файл .env рядом с docker-compose.yml — см. README)."
    )


@app.get("/")
async def index() -> HTMLResponse:
    return HTMLResponse(_DASHBOARD.read_text(encoding="utf-8"))


@app.get("/api/status")
async def api_status() -> dict:
    return engine.status()


@app.get("/api/signals")
async def api_signals() -> dict:
    return {"items": list(reversed(engine.signals[-100:]))}


@app.get("/api/trades")
async def api_trades() -> dict:
    return {"items": portfolio.recent_trades(100)}


@app.get("/health")
async def health() -> dict:
    return {"ok": True}
