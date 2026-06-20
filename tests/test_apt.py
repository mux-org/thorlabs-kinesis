"""Byte-level tests for the APT codec."""

from __future__ import annotations

from kinesis import apt


def test_header_roundtrip():
    raw = apt.pack_header(apt.MGMSG_MOT_MOVE_JOG, 0x01, apt.JOG_FORWARD)
    assert raw == bytes([0x6A, 0x04, 0x01, 0x01, apt.GENERIC_USB, apt.HOST])
    msgs, rest = apt.parse_frames(raw)
    assert rest == b""
    assert len(msgs) == 1
    m = msgs[0]
    assert m.msgid == apt.MGMSG_MOT_MOVE_JOG
    assert (m.param1, m.param2) == (0x01, apt.JOG_FORWARD)
    assert m.data == b""


def test_data_packet_roundtrip():
    raw = apt.get_status(apt.SB_CONNECTED | apt.SB_CWHARDLIMIT)
    # data-flag set on the dest byte
    assert raw[4] & apt.DATA_FLAG
    msgs, rest = apt.parse_frames(raw)
    assert rest == b""
    assert msgs[0].msgid == apt.MGMSG_MOT_GET_STATUSBITS
    chan, status = apt.decode_status(msgs[0].data)
    assert chan == 1
    assert status & apt.SB_CWHARDLIMIT
    assert status & apt.SB_CONNECTED


def test_info_roundtrip():
    raw = apt.get_info(37003814, "MFF101", firmware=(2, 1, 3), hw_version=2, nchannels=1)
    msgs, _ = apt.parse_frames(raw)
    info = apt.decode_info(msgs[0].data)
    assert info.serial == 37003814
    assert info.model == "MFF101"
    assert info.firmware == "2.1.3"
    assert info.hw_version == 2
    assert info.nchannels == 1


def test_parse_multiple_and_partial():
    stream = (
        apt.move_completed(apt.SB_CWHARDLIMIT)
        + apt.get_status(apt.SB_CONNECTED | apt.SB_CWHARDLIMIT)
    )
    # chop the last 3 bytes off to simulate a partial trailing frame
    msgs, rest = apt.parse_frames(stream[:-3])
    ids = [m.msgid for m in msgs]
    assert apt.MGMSG_MOT_MOVE_COMPLETED in ids
    assert rest != b""  # partial frame held back
    # feeding the rest completes it
    msgs2, rest2 = apt.parse_frames(rest + stream[-3:])
    assert rest2 == b""
    assert msgs2[0].msgid == apt.MGMSG_MOT_GET_STATUSBITS


def test_jog_direction_encoding():
    assert apt.move_jog(apt.JOG_REVERSE)[3] == apt.JOG_REVERSE
    assert apt.move_jog(apt.JOG_FORWARD)[3] == apt.JOG_FORWARD
