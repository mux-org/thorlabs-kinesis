"""Transport seam between :class:`~kinesis.device.FlipperDevice` and a serial line.

A ``Transport`` is the thin byte pipe the device writes APT frames to and reads
bytes back from.  Two implementations exist:

* :class:`SerialTransport`  -- a real ``pyserial`` connection to a Thorlabs FTDI
  ``/dev/ttyUSB*`` (115200 8-N-1, RTS/CTS hardware flow control, per the APT
  documentation's FTDI setup, section 2.1).
* :class:`EmulatorTransport` -- an in-process fake that routes frames to one
  :class:`~kinesis.emulator.EmulatedFlipper` and buffers its replies.

Both honour the same ``write(bytes)`` / ``read(size) -> bytes`` contract, so the
device logic runs byte-for-byte unchanged against hardware and the emulator.
Each Thorlabs USB unit is its own port (no shared multidrop bus), so one
transport corresponds to exactly one device.

``write`` purges any pending input first: APT is request/response with occasional
unsolicited event frames (e.g. ``MOVE_COMPLETED``), and purging guarantees the
bytes read after a request are that request's reply, not a stale event -- which
is how the "drain unsolicited frames" requirement is met without demultiplexing.
"""

from __future__ import annotations

import abc

import serial


class Transport(abc.ABC):
    """A byte pipe carrying APT frames for one Thorlabs USB unit."""

    @abc.abstractmethod
    def open(self) -> None:
        """Open the underlying resource. Raise on failure."""

    @abc.abstractmethod
    def close(self) -> None:
        """Close the underlying resource (idempotent)."""

    @property
    @abc.abstractmethod
    def is_open(self) -> bool:
        ...

    @abc.abstractmethod
    def write(self, data: bytes) -> None:
        """Purge stale input, then write a frame."""

    @abc.abstractmethod
    def read(self, size: int) -> bytes:
        """Read up to ``size`` bytes (may block up to the configured timeout)."""


class SerialTransport(Transport):
    """Real FTDI serial connection to a Thorlabs USB unit."""

    def __init__(self, device: str, *, timeout: float = 0.2):
        self._device = device
        self._timeout = timeout
        self._conn: serial.Serial | None = None

    def open(self) -> None:
        if self._conn is not None and self._conn.is_open:
            return
        # 115200 8-N-1 with RTS/CTS flow control and RTS asserted, per APT 2.1.
        self._conn = serial.Serial(
            self._device,
            baudrate=115200,
            timeout=self._timeout,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            bytesize=serial.EIGHTBITS,
            rtscts=True,
        )
        self._conn.rts = True
        # The APT FTDI setup purges both buffers after opening.
        self._conn.reset_input_buffer()
        self._conn.reset_output_buffer()

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    @property
    def is_open(self) -> bool:
        return self._conn is not None and self._conn.is_open

    def write(self, data: bytes) -> None:
        if self._conn is None:
            raise serial.SerialException("port not open")
        self._conn.reset_input_buffer()
        self._conn.write(data)

    def read(self, size: int) -> bytes:
        if self._conn is None:
            raise serial.SerialException("port not open")
        return self._conn.read(size)

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"SerialTransport(device={self._device!r}, open={self.is_open})"


class EmulatorTransport(Transport):
    """In-process fake that drives one :class:`EmulatedFlipper`."""

    def __init__(self, flipper) -> None:
        self._flipper = flipper
        self._rx = b""
        self._open = False

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    def write(self, data: bytes) -> None:
        if not self._open:
            raise OSError("emulator transport not open")
        from . import apt

        # Purge stale input (mirrors SerialTransport), then dispatch each frame.
        self._rx = b""
        msgs, _ = apt.parse_frames(data)
        for msg in msgs:
            self._rx += self._flipper.handle(msg)

    def read(self, size: int) -> bytes:
        out, self._rx = self._rx[:size], self._rx[size:]
        return out

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"EmulatorTransport(serial={self._flipper.serial}, open={self._open})"
