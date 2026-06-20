"""Protocol-level emulator of a Thorlabs MFF10x filter flipper.

The emulator speaks the *real* binary APT protocol: it consumes decoded
:class:`~kinesis.apt.Message` frames and returns the bytes a real unit would, so
the :class:`~kinesis.device.FlipperDevice` framing/parsing code runs unchanged
against it.  It models the two mechanical hard-limit positions, simulates flip
transit over wall-clock time, and emits the unsolicited ``MOVE_COMPLETED`` frame
a real unit sends after a jog (so the device layer's drain path is exercised).

Position convention (matching the device layer): position 1 = CCW hard limit,
position 2 = CW hard limit.  Behaviour is nominal only -- it never fabricates
jams or timeouts.
"""

from __future__ import annotations

import time

from . import apt
from .apt import Message


class EmulatedFlipper:
    def __init__(
        self,
        *,
        serial: int = 37000001,
        model: str = "MFF101",
        transit_time: float = 0.4,
        start_position: int = 1,
    ):
        self.serial = int(serial)
        self.model = model
        self._transit = max(transit_time, 1e-6)
        self._status = apt.SB_CCWHARDLIMIT if start_position == 1 else apt.SB_CWHARDLIMIT
        self._target = self._status
        self._moving = False
        self._move_end = 0.0
        self._motion_bit = 0
        self._pending: list[bytes] = []

    # -- time-based motion ---------------------------------------------------
    def _advance(self) -> None:
        if self._moving and time.monotonic() >= self._move_end:
            self._moving = False
            self._status = self._target
            # A real unit emits MOVE_COMPLETED unsolicited once the move ends.
            self._pending.append(apt.move_completed(apt.SB_CONNECTED | self._status))

    def _status_word(self) -> int:
        if self._moving:
            return apt.SB_CONNECTED | self._motion_bit
        return apt.SB_CONNECTED | self._status

    def _begin_jog(self, direction: int) -> None:
        target = apt.SB_CWHARDLIMIT if direction == apt.JOG_FORWARD else apt.SB_CCWHARDLIMIT
        if self._status == target and not self._moving:
            return  # jogging into the limit it already holds -> no motion
        self._target = target
        self._motion_bit = (
            apt.SB_INMOTIONCW if direction == apt.JOG_FORWARD else apt.SB_INMOTIONCCW
        )
        self._moving = True
        self._move_end = time.monotonic() + self._transit

    # -- frame handling ------------------------------------------------------
    def handle(self, msg: Message) -> bytes:
        """Process one decoded frame; return response bytes to buffer (may be empty)."""
        self._advance()
        out = b"".join(self._pending)
        self._pending.clear()

        if msg.msgid == apt.MGMSG_MOT_REQ_STATUSBITS:
            return out + apt.get_status(self._status_word())
        if msg.msgid == apt.MGMSG_MOT_MOVE_JOG:
            self._begin_jog(msg.param2)
            return out
        if msg.msgid == apt.MGMSG_HW_REQ_INFO:
            return out + apt.get_info(self.serial, self.model)
        if msg.msgid == apt.MGMSG_MOD_IDENTIFY:
            return out  # blinks an LED; nothing on the wire
        return out  # anything else: silently accepted
