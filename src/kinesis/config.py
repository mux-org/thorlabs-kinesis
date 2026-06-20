"""Configuration model and loader.

This container controls a *single* stage.  The config is a flat YAML file mounted
into the container and read once at startup; it describes the one device plus the
service-wide poll/timeout settings.  A ``device`` of ``emulator://`` is backed by
an in-process protocol-level emulator instead of real hardware -- the API,
routing, and client code are identical either way.  To control several stages,
run several containers.

``type`` is the device-class discriminator.  Only ``flipper`` is implemented in
v0.1, but the device/transport seams dispatch on it so a second device class is
additive.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

EMULATOR_SCHEME = "emulator://"


class AppConfig(BaseModel):
    # -- service-wide settings ----------------------------------------------
    poll_interval: float = Field(
        0.10, gt=0, description="Status-bit poll period while a move settles (s)."
    )
    default_timeout: float = Field(
        10.0, gt=0, description="Hard cap on any ?wait (s)."
    )

    # -- the single device ---------------------------------------------------
    name: str | None = Field(
        None,
        description="Optional human label for this stage; echoed in responses/logs. "
        "Not an address -- the container is the unit of addressing.",
    )
    type: str = Field("flipper", description="Device class. Only 'flipper' in v0.1.")
    device: str = Field(..., description="Serial device path, or 'emulator://'.")
    serial: str | None = Field(
        None,
        description="Optional 8-digit unit serial; verified against the device on open.",
    )
    default_wait: float = Field(
        3.0,
        ge=0,
        description="Seconds a no-argument move blocks server-side (0 = fire-and-forget).",
    )
    position_labels: dict[int, str] | None = Field(
        None, description="Optional human labels for positions, e.g. {1: in, 2: out}."
    )

    # Emulator-only behaviour (ignored for real hardware).
    transit_time: float = Field(
        0.4, gt=0, description="Emulated flip transit duration (s)."
    )
    model: str = Field("MFF101", description="Model string the emulator reports.")

    @property
    def is_emulated(self) -> bool:
        return self.device.strip().lower().startswith(EMULATOR_SCHEME)

    @property
    def identifier(self) -> str:
        """Stable label for logs and error bodies (never the null name)."""
        return self.name or self.device

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v != "flipper":
            raise ValueError(f"unsupported device type {v!r} (only 'flipper' in v0.1)")
        return v

    @field_validator("position_labels")
    @classmethod
    def _label_keys(cls, v):
        if v is not None and set(v) - {1, 2}:
            raise ValueError("position_labels keys must be 1 and/or 2")
        return v

    def label_for(self, position: int | None) -> str | None:
        if position is None or not self.position_labels:
            return None
        return self.position_labels.get(position)


def load_config(path: str | Path) -> AppConfig:
    path = Path(path)
    data = yaml.safe_load(path.read_text()) or {}
    return AppConfig.model_validate(data)
