"""Device controller: builds the single device from config and serialises access.

A Thorlabs USB unit is its own port (no shared multidrop bus), so this container
owns exactly one device on one transport, guarded by one lock:

* build the :class:`~kinesis.transport.Transport` + :class:`Device` from config;
* guard it with an ``asyncio.Lock`` so concurrent requests can't interleave a
  write/read transaction on the port (e.g. a ``/state`` poll during a ``/flip``);
* offload the blocking serial work to a worker thread;
* fail soft: if the device will not open it is marked unavailable (503) and
  lazily reconnected on the next request.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable, TypeVar

from .config import AppConfig
from .device import Device, DeviceState, FlipperDevice
from .emulator import EmulatedFlipper
from .errors import DeviceUnavailable, MoveNotConfirmed
from .transport import EmulatorTransport, SerialTransport

log = logging.getLogger("kinesis")

T = TypeVar("T")


class DeviceController:
    def __init__(self, config: AppConfig):
        self._config = config
        self._lock = asyncio.Lock()
        self.connected = False
        self.last_error: str | None = None
        self._device = self._build()

    # -- construction --------------------------------------------------------
    def _build(self) -> Device:
        cfg = self._config
        if cfg.is_emulated:
            flipper = EmulatedFlipper(
                serial=int(cfg.serial) if cfg.serial else 37000001,
                model=cfg.model,
                transit_time=cfg.transit_time,
            )
            transport = EmulatorTransport(flipper)
        else:
            transport = SerialTransport(cfg.device)
        return FlipperDevice(cfg.identifier, transport, expected_serial=cfg.serial)

    @property
    def config(self) -> AppConfig:
        return self._config

    @property
    def device(self) -> Device:
        return self._device

    # -- lifecycle -----------------------------------------------------------
    async def startup(self) -> None:
        """Open the port fail-soft. No device motion occurs at startup."""
        try:
            await self._ensure_open()
        except DeviceUnavailable as exc:
            log.warning("device unavailable at startup: %s", exc.detail)

    async def shutdown(self) -> None:
        await asyncio.to_thread(self._device.close)
        log.info("closed device %s", self._config.identifier)

    async def _ensure_open(self) -> None:
        try:
            await asyncio.to_thread(self._device.open)
            self.connected = True
            self.last_error = None
        except DeviceUnavailable as exc:
            self.connected = False
            self.last_error = exc.detail
            raise
        except Exception as exc:  # noqa: BLE001 - port open failure
            self.connected = False
            self.last_error = str(exc)
            raise DeviceUnavailable(self._config.identifier, str(exc))

    # -- transaction primitive ----------------------------------------------
    async def transact(self, fn: Callable[[Device], T]) -> T:
        """Run ``fn(device)`` under the device lock, in a worker thread.

        Lazily (re)opens the port first; on a serial-layer failure the port is
        closed so the next call transparently reconnects.
        """
        if not self.connected:
            await self._ensure_open()
        async with self._lock:
            try:
                return await asyncio.to_thread(fn, self._device)
            except DeviceUnavailable as exc:
                self.connected = False
                self.last_error = exc.detail
                await asyncio.to_thread(self._device.close)
                raise
            except OSError as exc:  # serial dropped mid-transaction
                self.connected = False
                self.last_error = str(exc)
                await asyncio.to_thread(self._device.close)
                raise DeviceUnavailable(self._config.identifier, str(exc))

    # -- high-level operations ----------------------------------------------
    async def read_state(self) -> DeviceState:
        return await self.transact(lambda d: d.read_state())

    async def info(self):
        return await self.transact(lambda d: d.info())

    async def identify(self) -> None:
        await self.transact(lambda d: d.identify())

    async def flip(self, wait: float | None) -> tuple[DeviceState, bool, bool]:
        """Issue a flip; optionally block until settled.

        Returns ``(state, settled, waited)``.  Raises :class:`MoveNotConfirmed`
        (504) if a positive wait elapses without the target latching.
        """
        target = await self.transact(lambda d: d.flip())
        if wait and wait > 0:
            state = await self._wait_settled(target, wait)
            return state, True, True
        state = await self.read_state()
        return state, False, False

    async def _wait_settled(self, target: int, timeout: float) -> DeviceState:
        """Poll until ``position == target``, releasing the lock between polls."""
        deadline = time.monotonic() + timeout
        state = await self.read_state()
        while state.position != target:
            if time.monotonic() >= deadline:
                exc = MoveNotConfirmed(
                    self._config.identifier,
                    f"position {target} not reached within {timeout}s",
                )
                exc.last_state = state  # type: ignore[attr-defined]
                raise exc
            await asyncio.sleep(self._config.poll_interval)
            state = await self.read_state()
        return state
