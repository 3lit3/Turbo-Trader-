"""FastAPI application: dashboard API + static single-page UI."""
from __future__ import annotations

import base64
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.config import BASE_DIR, TUNABLE_FIELDS
from backend.core.db import iso, now_utc
from backend.services.config_store import ConfigError
from backend.services.trading import TradingService

log = logging.getLogger(__name__)
FRONTEND = BASE_DIR / "frontend"


class BacktestRequest(BaseModel):
    symbols: list[str] | None = None
    bars: int | None = None
    initial_balance: float | None = None


class KillSwitchRequest(BaseModel):
    enabled: bool


def _check_auth(request: Request, service: TradingService) -> str:
    settings = service.store.settings
    if not settings.dashboard_password:
        return "local"
    header = request.headers.get("Authorization", "")
    if not header.startswith("Basic "):
        raise HTTPException(status_code=401, detail="authentication required",
                            headers={"WWW-Authenticate": 'Basic realm="SMC"'})
    try:
        raw = base64.b64decode(header[6:]).decode("utf-8")
        username, _, password = raw.partition(":")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=401, detail="invalid credentials") from exc
    if not (secrets.compare_digest(username, settings.dashboard_username)
            and secrets.compare_digest(password, settings.dashboard_password)):
        raise HTTPException(status_code=401, detail="invalid credentials",
                            headers={"WWW-Authenticate": 'Basic realm="SMC"'})
    return username


def create_app(service: TradingService) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):  # noqa: ARG001
        await service.start()
        try:
            yield
        finally:
            await service.stop()

    app = FastAPI(title="SMC Trading Assistant", version="0.1.0", lifespan=lifespan)

    def actor(request: Request) -> str:
        return _check_auth(request, service)

    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        return {
            "ok": True,
            "time": iso(now_utc()),
            "broker": service.broker.name,
            "connected": service.broker.connected,
            "mode": service.store.settings.trading_mode,
            "config_hash": service.store.config_hash(),
        }

    @app.get("/api/overview")
    def overview(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        return service.overview()

    @app.get("/api/scanner")
    def scanner(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        return service.scanner()

    @app.get("/api/signals")
    def signals(request: Request, status: str | None = None, limit: int = 200) -> dict[str, Any]:
        _check_auth(request, service)
        return {"signals": service.db.list_signals(status, min(limit, 500))}

    @app.get("/api/signals/{signal_id}")
    def signal_detail(signal_id: str, request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        row = service.db.get(signal_id)
        if row is None:
            raise HTTPException(status_code=404, detail="signal not found")
        return row

    @app.post("/api/signals/{signal_id}/approve")
    async def approve(signal_id: str, request: Request,
                      payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        who = _check_auth(request, service)
        action_actor = str(payload.get("actor") or who)
        return await service.approve(signal_id, action_actor)

    @app.post("/api/signals/{signal_id}/reject")
    def reject(signal_id: str, request: Request,
               payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        who = _check_auth(request, service)
        return service.reject(signal_id, str(payload.get("actor") or who))

    @app.get("/api/positions")
    def positions(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        try:
            return {"positions": [p.as_dict() for p in service.broker.positions()]}
        except Exception as exc:  # noqa: BLE001
            return {"positions": [], "error": str(exc)}

    @app.post("/api/positions/{ticket}/close")
    def close_position(ticket: int, request: Request) -> dict[str, Any]:
        who = _check_auth(request, service)
        return service.manual_close(ticket, who)

    @app.get("/api/settings")
    def get_settings(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        s = service.store.settings
        return {
            "values": service.store.tunables(),
            "fields": list(TUNABLE_FIELDS),
            "readonly": {
                "broker": s.broker,
                "trading_mode": s.trading_mode,
                "live_trading_enabled": s.live_trading_enabled,
                "config_hash": service.store.config_hash(),
                "symbols": len(service._symbols),  # noqa: SLF001
            },
        }

    @app.post("/api/settings")
    def update_settings(request: Request, values: dict[str, Any] = Body(...)) -> dict[str, Any]:
        who = _check_auth(request, service)
        try:
            service.store.update(values, actor=who)
        except ConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "values": service.store.tunables()}

    @app.post("/api/kill-switch")
    def kill_switch(payload: KillSwitchRequest, request: Request) -> dict[str, Any]:
        who = _check_auth(request, service)
        service.store.update({"kill_switch": payload.enabled}, actor=who)
        service.db.audit("kill_switch", actor=who, detail={"enabled": payload.enabled})
        return {"ok": True, "kill_switch": payload.enabled}

    @app.get("/api/symbols")
    def symbols(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        return {"symbols": [
            {
                "symbol": spec.symbol, "digits": spec.digits, "point": spec.point,
                "tick_size": spec.tick_size, "tick_value_loss": spec.tick_value_loss,
                "volume_min": spec.volume_min, "volume_step": spec.volume_step,
                "volume_max": spec.volume_max, "stops_level": spec.stops_level,
                "spread_points": spec.spread_points,
            }
            for spec in service._specs.values()  # noqa: SLF001
        ]}

    @app.get("/api/chart/{symbol}")
    def chart(symbol: str, request: Request, timeframe: str = "M15", limit: int = 300) -> dict[str, Any]:
        _check_auth(request, service)
        return service.chart(symbol, timeframe, min(limit, 1000))

    @app.get("/api/audit")
    def audit(request: Request, limit: int = 200) -> dict[str, Any]:
        _check_auth(request, service)
        return {"audit": service.db.list_audit(min(limit, 1000))}

    @app.get("/api/backtests")
    def backtests(request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        return {"backtests": service.db.list_backtests()}

    @app.get("/api/backtests/{run_id}")
    def backtest_detail(run_id: str, request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        row = service.db.get_backtest(run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="backtest not found")
        return row

    @app.post("/api/backtests")
    async def run_backtest_endpoint(payload: BacktestRequest, request: Request) -> dict[str, Any]:
        _check_auth(request, service)
        return await service.run_backtest_async(
            symbols=payload.symbols, bars=payload.bars,
            initial_balance=payload.initial_balance,
        )

    @app.exception_handler(ConfigError)
    def config_error_handler(request: Request, exc: ConfigError):  # noqa: ARG001
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")

    @app.get("/")
    def index(request: Request) -> FileResponse:
        _check_auth(request, service)
        return FileResponse(FRONTEND / "index.html")

    log.info("API configured; frontend at %s", FRONTEND)
    return app
