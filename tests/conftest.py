"""Shared test fixtures.

Everything runs against the in-process APT emulator -- no hardware, no sockets.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from kinesis.app import app
from kinesis.config import AppConfig
from kinesis.controller import DeviceController


def make_config(**overrides) -> AppConfig:
    data = {
        "poll_interval": 0.02,
        "default_timeout": 5.0,
        "name": "test",
        "type": "flipper",
        "device": "emulator://",
        "serial": "37000001",
        "default_wait": 2.0,
        "transit_time": 0.05,
        "position_labels": {1: "in", 2: "out"},
    }
    data.update(overrides)
    return AppConfig.model_validate(data)


@pytest.fixture
def config() -> AppConfig:
    return make_config()


@pytest_asyncio.fixture
async def client(config):
    controller = DeviceController(config)
    await controller.startup()
    app.state.controller = controller
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await controller.shutdown()
