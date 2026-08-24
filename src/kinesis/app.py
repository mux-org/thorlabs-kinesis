"""FastAPI application exposing one Thorlabs Kinesis stage over REST.

This container fronts a *single* device, so the routes are unqualified
(``/state``, ``/flip``, ``/info``, ``/identify``, ``/health``) -- the container is
the unit of addressing.  Run one container per stage.

``/flip`` blocks server-side until the target position latches, bounded by the
device's ``default_wait`` (override with ``?wait=<seconds>``, capped by
``default_timeout``); ``?wait=0`` returns immediately for fire-and-forget.  The
same non-blocking core (issue -> poll-settled, lock released between polls) is
what generalises to slower future devices.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from .config import load_config
from .controller import DeviceController
from .device import DeviceState
from .errors import DeviceUnavailable, MoveNotConfirmed
from .models import (
    FlipResponse,
    HealthResponse,
    InfoResponse,
    StateResponse,
)

log = logging.getLogger("kinesis")

CONFIG_PATH = os.environ.get("CONFIG", "/app/config.yaml")
API_KEY = os.environ.get("API_KEY")  # optional; auth disabled when unset


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = load_config(CONFIG_PATH)
    controller = DeviceController(config)
    app.state.controller = controller
    await controller.startup()
    log.info("started with device: %s", config.identifier)
    try:
        yield
    finally:
        await controller.shutdown()


async def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    if API_KEY is not None and x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="invalid or missing API key")


app = FastAPI(
    title="Thorlabs Kinesis Motion API",
    version="0.1.0",
    dependencies=[Depends(require_api_key)],
    lifespan=lifespan,
)


def _controller(request: Request) -> DeviceController:
    return request.app.state.controller


def _stage_name(request: Request) -> str | None:
    """The configured stage label for error bodies (null, never the device path)."""
    ctl = getattr(request.app.state, "controller", None)
    return ctl.config.name if ctl is not None else None


# -- exception handlers -----------------------------------------------------
@app.exception_handler(DeviceUnavailable)
async def _unavailable(request: Request, exc: DeviceUnavailable):
    return JSONResponse(
        status_code=503, content={"detail": str(exc), "device": _stage_name(request)}
    )


@app.exception_handler(MoveNotConfirmed)
async def _not_confirmed(request: Request, exc: MoveNotConfirmed):
    state = getattr(exc, "last_state", None)
    body = {"detail": str(exc), "device": _stage_name(request)}
    if isinstance(state, DeviceState):
        body["state"] = {"position": state.position, "moving": state.moving}
    return JSONResponse(status_code=504, content=body)


# -- helpers ----------------------------------------------------------------
def _state_response(ctl: DeviceController, state: DeviceState) -> StateResponse:
    cfg = ctl.config
    return StateResponse(
        name=cfg.name,
        type=cfg.type,
        position=state.position,
        label=cfg.label_for(state.position),
        moving=state.moving,
        connected=ctl.connected,
    )


def _effective_wait(wait: float | None, default_wait: float, cap: float) -> float:
    w = default_wait if wait is None else wait
    if w <= 0:
        return 0.0
    return min(w, cap)


# -- health -----------------------------------------------------------------
@app.get("/health", response_model=HealthResponse)
async def health(request: Request):
    ctl = _controller(request)
    try:
        st = await ctl.read_state()
        return HealthResponse(
            status="ok",
            name=ctl.config.name,
            connected=True,
            position=st.position,
            moving=st.moving,
        )
    except DeviceUnavailable:
        return HealthResponse(
            status="unavailable", name=ctl.config.name, connected=False
        )


# -- identity & reads -------------------------------------------------------
@app.get("/state", response_model=StateResponse)
async def get_state(request: Request):
    """Live position/moving/connected.

    Degrades instead of 503-ing, matching ``/info`` and ``/health``: an
    unreachable device returns 200 with ``connected=false``, a null position, and
    the reason in ``detail``.  This is what lets a client tell "the flipper is
    unplugged" (go find a cable) from "this service is down" (go restart a
    container) -- as a 503 both look identical from the browser.

    READS degrade; WRITES do not.  ``/flip`` still raises DeviceUnavailable ->
    503, because accepting a motion command for a device that is not on the wire
    would be a lie.
    """
    ctl = _controller(request)
    try:
        state = await ctl.read_state()
    except DeviceUnavailable as exc:
        cfg = ctl.config
        return StateResponse(
            name=cfg.name,
            type=cfg.type,
            position=None,
            label=None,
            moving=False,
            connected=False,
            detail=exc.detail,
        )
    return _state_response(ctl, state)


@app.get("/info", response_model=InfoResponse)
async def get_info(request: Request):
    """Identity of this stage. Degrades instead of 503-ing: configured fields are
    always returned; hardware fields are null when the device is unreachable."""
    ctl = _controller(request)
    cfg = ctl.config
    base = dict(
        name=cfg.name,
        type=cfg.type,
        device=cfg.device,
        emulated=cfg.is_emulated,
        positions=cfg.position_labels,
    )
    try:
        info = await ctl.info()
        return InfoResponse(
            **base,
            connected=True,
            model=info.model,
            serial=info.serial,
            firmware=info.firmware,
            hw_version=info.hw_version,
        )
    except DeviceUnavailable:
        return InfoResponse(**base, connected=False)


# -- actions ----------------------------------------------------------------
@app.post("/flip", response_model=FlipResponse)
async def flip(
    request: Request,
    response: Response,
    wait: float | None = Query(default=None),
):
    ctl = _controller(request)
    eff = _effective_wait(wait, ctl.config.default_wait, ctl.config.default_timeout)
    state, settled, waited = await ctl.flip(eff)
    response.status_code = 200 if settled else 202
    return FlipResponse(
        position=state.position,
        label=ctl.config.label_for(state.position),
        moving=state.moving,
        settled=settled,
        waited=waited,
    )


@app.post("/identify", status_code=204)
async def identify(request: Request):
    ctl = _controller(request)
    await ctl.identify()
    return Response(status_code=204)
