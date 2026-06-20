"""Thorlabs APT protocol codec.

The Kinesis/APT wire protocol is little-endian binary.  Every message starts
with a 6-byte header; messages that carry a payload set the high bit of the
destination byte and follow the header with a data packet:

* **Header-only (6 bytes):** ``[id_lo, id_hi, param1, param2, dest, source]``
* **With data:** ``[id_lo, id_hi, len_lo, len_hi, dest|0x80, source]`` + ``len`` data bytes

For a directly-connected USB unit the host is ``source = 0x01`` and the device
is ``dest = 0x50`` (generic USB unit).  This module owns the byte layout so the
device layer and the emulator share one definition; nothing else pokes at raw
bytes.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

# -- addressing -------------------------------------------------------------
HOST = 0x01
GENERIC_USB = 0x50
DATA_FLAG = 0x80  # OR'd into dest when a data packet follows

# -- message ids (subset used by the MFF10x flipper) ------------------------
MGMSG_MOD_IDENTIFY = 0x0223
MGMSG_HW_REQ_INFO = 0x0005
MGMSG_HW_GET_INFO = 0x0006
MGMSG_MOT_MOVE_JOG = 0x046A
MGMSG_MOT_REQ_STATUSBITS = 0x0429
MGMSG_MOT_GET_STATUSBITS = 0x042A
MGMSG_MOT_MOVE_COMPLETED = 0x0464

# -- jog directions ---------------------------------------------------------
JOG_FORWARD = 0x01  # drives toward the CW hard limit
JOG_REVERSE = 0x02  # drives toward the CCW hard limit

# -- status bits (MGMSG_MOT_GET_STATUSBITS dword) ---------------------------
SB_CWHARDLIMIT = 0x00000001
SB_CCWHARDLIMIT = 0x00000002
SB_INMOTIONCW = 0x00000010
SB_INMOTIONCCW = 0x00000020
SB_INMOTION = SB_INMOTIONCW | SB_INMOTIONCCW
SB_CONNECTED = 0x00000100


@dataclass(frozen=True)
class Message:
    """A decoded APT frame.

    For header-only frames ``param1``/``param2`` carry the two header bytes and
    ``data`` is empty; for data-packet frames ``data`` holds the payload and the
    params are zero.
    """

    msgid: int
    param1: int = 0
    param2: int = 0
    data: bytes = b""
    dest: int = GENERIC_USB
    source: int = HOST


# -- framing ----------------------------------------------------------------
def pack_header(
    msgid: int, param1: int = 0, param2: int = 0, *, dest: int = GENERIC_USB,
    source: int = HOST,
) -> bytes:
    """Encode a header-only (6-byte) message."""
    return struct.pack("<HBBBB", msgid, param1 & 0xFF, param2 & 0xFF, dest, source)


def pack_with_data(
    msgid: int, data: bytes, *, dest: int = GENERIC_USB, source: int = HOST
) -> bytes:
    """Encode a message carrying a data packet."""
    return struct.pack("<HHBB", msgid, len(data), dest | DATA_FLAG, source) + data


def parse_frames(buf: bytes) -> tuple[list[Message], bytes]:
    """Frame as many whole messages as ``buf`` contains.

    Returns the decoded messages and any trailing partial bytes, which the
    caller should prepend to the next read.
    """
    msgs: list[Message] = []
    i, n = 0, len(buf)
    while n - i >= 6:
        msgid, b2, b3, dest, source = struct.unpack("<HBBBB", buf[i : i + 6])
        if dest & DATA_FLAG:
            datalen = b2 | (b3 << 8)
            total = 6 + datalen
            if n - i < total:
                break  # data packet not fully arrived yet
            msgs.append(
                Message(
                    msgid=msgid,
                    data=buf[i + 6 : i + total],
                    dest=dest & ~DATA_FLAG,
                    source=source,
                )
            )
            i += total
        else:
            msgs.append(Message(msgid=msgid, param1=b2, param2=b3, dest=dest, source=source))
            i += 6
    return msgs, buf[i:]


# -- host -> device convenience builders ------------------------------------
def req_status(chan: int = 1) -> bytes:
    return pack_header(MGMSG_MOT_REQ_STATUSBITS, chan, 0)


def move_jog(direction: int, chan: int = 1) -> bytes:
    return pack_header(MGMSG_MOT_MOVE_JOG, chan, direction)


def identify(chan: int = 1) -> bytes:
    return pack_header(MGMSG_MOD_IDENTIFY, chan, 0)


def req_info() -> bytes:
    return pack_header(MGMSG_HW_REQ_INFO)


# -- device -> host builders (used by the emulator) -------------------------
def get_status(status: int, chan: int = 1) -> bytes:
    data = struct.pack("<HI", chan, status & 0xFFFFFFFF)
    return pack_with_data(MGMSG_MOT_GET_STATUSBITS, data, dest=HOST, source=GENERIC_USB)


def move_completed(status: int, chan: int = 1) -> bytes:
    data = struct.pack("<HI", chan, status & 0xFFFFFFFF)
    return pack_with_data(MGMSG_MOT_MOVE_COMPLETED, data, dest=HOST, source=GENERIC_USB)


def get_info(
    serial: int,
    model: str,
    *,
    hw_type: int = 16,
    firmware: tuple[int, int, int] = (1, 0, 3),
    hw_version: int = 2,
    nchannels: int = 1,
) -> bytes:
    """Build an 84-byte HW_GET_INFO data packet.

    Layout: serial(long)@0, model(char[8])@4, type(word)@12, firmware(4)@14,
    internal-use(60)@18, hw_version(word)@78, mod_state(word)@80, nchannels(word)@82.
    """
    major, interim, minor = firmware
    data = bytearray(84)
    struct.pack_into("<I", data, 0, serial & 0xFFFFFFFF)
    model_bytes = model.encode("ascii", "replace")[:8]
    data[4 : 4 + len(model_bytes)] = model_bytes
    struct.pack_into("<H", data, 12, hw_type)
    # firmware is reported as 4 bytes: minor, interim, major, unused.
    data[14], data[15], data[16], data[17] = minor & 0xFF, interim & 0xFF, major & 0xFF, 0
    struct.pack_into("<H", data, 78, hw_version)
    struct.pack_into("<H", data, 82, nchannels)
    return pack_with_data(MGMSG_HW_GET_INFO, bytes(data), dest=HOST, source=GENERIC_USB)


# -- decoders ---------------------------------------------------------------
def decode_status(data: bytes) -> tuple[int, int]:
    """Return ``(chan, status_bits)`` from a GET_STATUSBITS / MOVE_COMPLETED packet."""
    if len(data) < 6:
        raise ValueError(f"status packet too short: {len(data)} bytes")
    chan, status = struct.unpack("<HI", data[:6])
    return chan, status


@dataclass
class HardwareInfo:
    serial: int
    model: str
    hw_type: int
    firmware: str
    hw_version: int
    nchannels: int = field(default=1)


def decode_info(data: bytes) -> HardwareInfo:
    """Parse an HW_GET_INFO data packet into a :class:`HardwareInfo`."""
    if len(data) < 84:
        raise ValueError(f"HW_GET_INFO packet too short: {len(data)} bytes")
    serial = struct.unpack_from("<I", data, 0)[0]
    model = data[4:12].split(b"\x00", 1)[0].decode("ascii", "replace").strip()
    hw_type = struct.unpack_from("<H", data, 12)[0]
    minor, interim, major = data[14], data[15], data[16]
    hw_version = struct.unpack_from("<H", data, 78)[0]
    nchannels = struct.unpack_from("<H", data, 82)[0]
    return HardwareInfo(
        serial=serial,
        model=model,
        hw_type=hw_type,
        firmware=f"{major}.{interim}.{minor}",
        hw_version=hw_version,
        nchannels=nchannels,
    )
