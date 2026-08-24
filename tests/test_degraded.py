"""The device-absent contract: reads degrade to 200, writes still 503.

These cover the production case where a flipper's udev symlink is not present
because the unit is unplugged.  The service must still start and serve -- a
container that exits here takes the whole bring-up script down with it.

The serial-mismatch case matters as much as the absent case: the device path is
resolved live on every reconnect (the host's /dev is bind-mounted rather than
passed through with ``--device``), so a wrong or colliding udev rule can point
this container at a different unit between one poll and the next.  The on-open
serial check is what turns that into a refusal instead of a wrong optic.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from kinesis.app import app
from kinesis.config import AppConfig
from kinesis.controller import DeviceController
from kinesis.device import FlipperDevice
from kinesis.emulator import EmulatedFlipper
from kinesis.errors import DeviceUnavailable
from kinesis.transport import EmulatorTransport

MISSING_DEVICE = "/nonexistent/flipper-under-test"


def _config(**overrides) -> AppConfig:
    data = {
        "poll_interval": 0.02,
        "default_timeout": 5.0,
        "name": "test",
        "type": "flipper",
        "device": MISSING_DEVICE,
        "default_wait": 2.0,
        "transit_time": 0.05,
        "position_labels": {1: "in", 2: "out"},
    }
    data.update(overrides)
    return AppConfig.model_validate(data)


async def _make_client(**overrides):
    controller = DeviceController(_config(**overrides))
    await controller.startup()  # must not raise, whatever the device does
    app.state.controller = controller
    return controller


@pytest_asyncio.fixture
async def down_client():
    """A flipper whose device path cannot exist."""
    controller = await _make_client()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c
    await controller.shutdown()


async def test_service_starts_with_no_device(down_client):
    """The whole point: a missing device must not stop the service coming up."""
    r = await down_client.get("/health")
    assert r.status_code == 200
    assert r.json()["connected"] is False


async def test_state_degrades_to_200(down_client):
    r = await down_client.get("/state")
    assert r.status_code == 200
    body = r.json()
    assert body["connected"] is False
    assert body["position"] is None
    assert body["label"] is None
    assert body["moving"] is False
    # Config-sourced identity is still present, so the UI can label the row.
    assert body["name"] == "test"
    assert body["type"] == "flipper"
    # The reason survives -- it used to ride the 503 body.
    assert body["detail"]


async def test_info_still_labels_the_positions(down_client):
    """Position labels come from config, so the In|Out control stays meaningful."""
    body = (await down_client.get("/info")).json()
    assert body["connected"] is False
    assert body["name"] == "test"
    assert body["positions"] == {"1": "in", "2": "out"}


async def test_flip_still_503(down_client):
    """Reads degrade; writes must not. Accepting a flip for an absent unit lies."""
    r = await down_client.post("/flip")
    assert r.status_code == 503


def test_serial_mismatch_routes_through_the_degraded_path():
    """A mismatched unit must degrade like an absent one, not blow up.

    ``test_device.py::test_serial_mismatch_refuses_open`` covers the refusal
    itself.  What matters here is the subclassing: SerialMismatch IS a
    DeviceUnavailable, so /state reports connected:false with the mismatch in
    ``detail`` (and /flip still 503s) instead of escaping as an unhandled 500.
    That is the only signal an operator gets when a udev rule points this
    container at the wrong unit.
    """
    flipper = EmulatedFlipper(serial=37000099)
    dev = FlipperDevice("test", EmulatorTransport(flipper), expected_serial="37000001")
    with pytest.raises(DeviceUnavailable) as excinfo:
        dev.open()
    assert "serial mismatch" in excinfo.value.detail
