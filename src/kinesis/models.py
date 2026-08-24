"""Request/response schemas for the REST API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class StateResponse(BaseModel):
    """Live device state.

    Returned with 200 even when the device is unreachable (``connected=false``,
    null position) rather than 503, so a client can distinguish "the device is
    not there" from "this service is not there".  Commands still 503 -- see the
    ``/state`` handler.
    """

    name: str | None = Field(None, description="Optional human label for this stage.")
    type: str
    position: int | None = Field(
        None, description="1 or 2, or null when between/unknown."
    )
    label: str | None = Field(None, description="Human label for the position, if any.")
    moving: bool
    connected: bool
    detail: str | None = Field(
        None,
        description="Why the device is unreachable, when connected is false "
        "(e.g. a serial mismatch); null while connected. Carries the reason that "
        "used to ride the 503 body.",
    )


class FlipResponse(BaseModel):
    position: int | None = None
    label: str | None = None
    moving: bool
    settled: bool = Field(
        ..., description="True if the device reached a hard limit within the wait window."
    )
    waited: bool = False


class InfoResponse(BaseModel):
    """Identity of this stage: configured fields always present; hardware-reported
    fields are null when the device is unreachable (the endpoint never 503s)."""

    name: str | None = None
    type: str
    device: str = Field(..., description="Configured serial path, or 'emulator://'.")
    emulated: bool
    connected: bool
    positions: dict[int, str] | None = Field(
        None,
        description="Configured human labels for the device's positions, e.g. "
        "{1: in, 2: out}. Static identity from config; null if unlabeled.",
    )
    model: str | None = None
    serial: int | None = None
    firmware: str | None = None
    hw_version: int | None = None


class HealthResponse(BaseModel):
    status: str = Field(..., description="'ok' or 'unavailable'.")
    name: str | None = None
    connected: bool
    position: int | None = None
    moving: bool = False
