"""Tests for FlipperDevice against the emulator transport (no asyncio)."""

from __future__ import annotations

import time

import pytest

from kinesis.device import FlipperDevice
from kinesis.emulator import EmulatedFlipper
from kinesis.errors import SerialMismatch
from kinesis.transport import EmulatorTransport


def make_device(serial="37000001", expected="37000001", transit=0.05, start=1):
    flipper = EmulatedFlipper(serial=int(serial), transit_time=transit, start_position=start)
    dev = FlipperDevice("test", EmulatorTransport(flipper), expected_serial=expected)
    dev.open()
    return dev


def settle(dev, target, timeout=2.0):
    deadline = time.monotonic() + timeout
    while dev.read_state().position != target:
        if time.monotonic() >= deadline:
            raise AssertionError(f"did not reach position {target}")
        time.sleep(0.01)


def test_initial_state_position_one():
    dev = make_device(start=1)
    st = dev.read_state()
    assert st.position == 1
    assert st.moving is False


def test_flip_toggles_both_ways():
    dev = make_device(start=1)
    target = dev.flip()
    assert target == 2
    settle(dev, 2)
    assert dev.read_state().position == 2

    target = dev.flip()
    assert target == 1
    settle(dev, 1)
    assert dev.read_state().position == 1


def test_flip_reports_moving_midflight():
    dev = make_device(start=1, transit=0.3)
    dev.flip()
    # immediately after issuing, the unit should report in-motion (no settled limit)
    st = dev.read_state()
    assert st.moving is True
    assert st.position is None
    settle(dev, 2)


def test_info_reports_serial_and_model():
    dev = make_device(serial="37003814", expected=None)
    info = dev.info()
    assert info.serial == 37003814
    assert info.model == "MFF101"


def test_serial_mismatch_refuses_open():
    flipper = EmulatedFlipper(serial=37000099)
    dev = FlipperDevice("test", EmulatorTransport(flipper), expected_serial="37000001")
    with pytest.raises(SerialMismatch):
        dev.open()


def test_move_completed_is_drained():
    # After a flip completes the emulator queues an unsolicited MOVE_COMPLETED.
    # A subsequent state read must still parse the GET_STATUSBITS reply cleanly.
    dev = make_device(start=1, transit=0.02)
    dev.flip()
    time.sleep(0.05)  # let the move finish and queue MOVE_COMPLETED
    st = dev.read_state()  # drains MOVE_COMPLETED, returns the real status
    assert st.position == 2
    assert st.moving is False
