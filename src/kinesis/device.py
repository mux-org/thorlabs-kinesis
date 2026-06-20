"""Device seam and the MFF10x flipper implementation.

``FlipperDevice`` is the only :class:`Device` in v0.1.  All methods are
*blocking*; the async API layer runs them in a worker thread under the per-device
lock.  The device talks to a :class:`~kinesis.transport.Transport` and owns the
APT request/response choreography, but never the byte layout -- that lives in
:mod:`kinesis.apt`.

Position convention: **position 1 = CCW hard limit, position 2 = CW hard limit.**
Anchoring positions to the hard-limit status bits (rather than to "forward/reverse",
which the APT doc warns is device-dependent) makes ``flip`` self-consistent: read
which limit is held, jog toward the *other* limit, and let the caller poll until
that limit latches.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from . import apt
from .errors import DeviceUnavailable, SerialMismatch
from .transport import Transport


@dataclass
class DeviceState:
    """Generic device state surfaced to the API.

    ``position`` is device-class specific in meaning but always an optional small
    integer index; ``moving`` is universal.
    """

    position: int | None
    moving: bool
    raw_status: int = 0


@runtime_checkable
class Device(Protocol):
    type: str
    name: str

    def open(self) -> None: ...
    def close(self) -> None: ...
    def read_state(self) -> DeviceState: ...
    def info(self) -> apt.HardwareInfo: ...
    def identify(self) -> None: ...


class FlipperDevice:
    """One MFF10x motorized filter flipper on a dedicated transport."""

    type = "flipper"

    def __init__(
        self,
        name: str,
        transport: Transport,
        *,
        expected_serial: str | None = None,
        chan: int = 1,
        op_timeout: float = 0.5,
    ):
        self.name = name
        self._transport = transport
        self._expected_serial = expected_serial
        self._chan = chan
        self._op_timeout = op_timeout
        self._rxbuf = b""

    # -- lifecycle -----------------------------------------------------------
    def open(self) -> None:
        self._transport.open()
        if self._expected_serial is not None:
            info = self.info()
            if str(info.serial) != str(self._expected_serial).strip():
                raise SerialMismatch(
                    self.name, str(self._expected_serial).strip(), str(info.serial)
                )

    def close(self) -> None:
        self._transport.close()

    # -- APT request/response plumbing --------------------------------------
    def _read_message(self, expected_id: int, timeout: float) -> apt.Message:
        """Accumulate bytes until a frame with ``expected_id`` arrives.

        Other frames (e.g. unsolicited ``MOVE_COMPLETED``) are drained/ignored.
        """
        deadline = time.monotonic() + timeout
        while True:
            msgs, self._rxbuf = apt.parse_frames(self._rxbuf)
            for msg in msgs:
                if msg.msgid == expected_id:
                    return msg
                # else: drain unsolicited / stale frame
            if time.monotonic() >= deadline:
                raise DeviceUnavailable(
                    self.name, f"no APT reply 0x{expected_id:04X} within {timeout}s"
                )
            chunk = self._transport.read(64)
            if chunk:
                self._rxbuf += chunk
            else:
                time.sleep(0.005)

    def _query(self, request: bytes, expected_id: int) -> apt.Message:
        self._rxbuf = b""
        self._transport.write(request)  # purges stale input first
        return self._read_message(expected_id, self._op_timeout)

    def _command(self, request: bytes) -> None:
        self._rxbuf = b""
        self._transport.write(request)

    # -- queries -------------------------------------------------------------
    def read_state(self) -> DeviceState:
        msg = self._query(apt.req_status(self._chan), apt.MGMSG_MOT_GET_STATUSBITS)
        _, status = apt.decode_status(msg.data)
        return DeviceState(
            position=self._position_from_status(status),
            moving=bool(status & apt.SB_INMOTION),
            raw_status=status,
        )

    def info(self) -> apt.HardwareInfo:
        msg = self._query(apt.req_info(), apt.MGMSG_HW_GET_INFO)
        return apt.decode_info(msg.data)

    # -- actions -------------------------------------------------------------
    def identify(self) -> None:
        self._command(apt.identify(self._chan))

    def flip(self) -> int:
        """Issue a jog toward the opposite position; return the target position.

        The caller (controller) polls :meth:`read_state` until ``position`` equals
        this target, or times out.
        """
        current = self.read_state().position
        if current == 2:
            direction, target = apt.JOG_REVERSE, 1
        else:
            # at position 1, or unknown -> drive to a defined opposite end (CW = 2).
            direction, target = apt.JOG_FORWARD, 2
        self._command(apt.move_jog(direction, self._chan))
        return target

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _position_from_status(status: int) -> int | None:
        if status & apt.SB_INMOTION:
            return None
        if status & apt.SB_CWHARDLIMIT:
            return 2
        if status & apt.SB_CCWHARDLIMIT:
            return 1
        return None
