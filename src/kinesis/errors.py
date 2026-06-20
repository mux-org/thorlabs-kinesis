"""Error model for the Kinesis API.

Unlike the CONEX ASCII controller, APT has no deferred per-command error code to
read back for the MFF flipper.  Failures fall into three buckets:

* **connectivity** -- the port will not open, or comms drop mid-operation -> 503;
* **request validation** -- bad position/label/query -> 422 (handled by
  FastAPI/pydantic before reaching the device);
* **unconfirmed move** -- a flip was issued but the target hard-limit bit never
  latched within the wait window (jam / obstruction) -> 504, with the last-read
  state in the body.
"""

from __future__ import annotations


class KinesisError(Exception):
    """Base class for all Kinesis-API errors."""


class DeviceUnavailable(KinesisError):
    """The device's serial port could not be opened or dropped mid-operation."""

    def __init__(self, name: str, detail: str):
        self.name = name
        self.detail = detail
        super().__init__(f"Device {name!r} is unavailable: {detail}")


class SerialMismatch(DeviceUnavailable):
    """The unit's reported serial did not match the configured ``serial``.

    Treated as unavailable (503): the configured device is not the one actually
    on the wire, so we refuse to drive it rather than move the wrong hardware.
    """

    def __init__(self, name: str, expected: str, actual: str):
        self.expected = expected
        self.actual = actual
        super().__init__(
            name, f"serial mismatch: configured {expected!r}, device reports {actual!r}"
        )


class MoveNotConfirmed(KinesisError):
    """A move was issued but the target position was not confirmed in time."""

    def __init__(self, name: str, detail: str):
        self.name = name
        self.detail = detail
        super().__init__(f"Move on {name!r} not confirmed: {detail}")
