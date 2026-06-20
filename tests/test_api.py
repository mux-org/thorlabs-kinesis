"""End-to-end HTTP tests against the emulator-backed app (single stage)."""

from __future__ import annotations

import pytest


async def test_health_ok(client):
    r = await client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["name"] == "test"
    assert body["connected"] is True
    assert body["position"] == 1


async def test_state_has_label(client):
    r = await client.get("/state")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "test"
    assert body["type"] == "flipper"
    assert body["position"] == 1
    assert body["label"] == "in"
    assert body["moving"] is False
    assert body["connected"] is True


async def test_flip_blocks_and_settles(client):
    r = await client.post("/flip")  # default_wait blocks
    assert r.status_code == 200
    body = r.json()
    assert body["settled"] is True
    assert body["position"] == 2
    assert body["label"] == "out"
    assert body["moving"] is False
    assert "name" not in body  # flip is an action response, not identity

    # flipping back returns to position 1
    r = await client.post("/flip")
    assert r.json()["position"] == 1


async def test_flip_fire_and_forget(client):
    r = await client.post("/flip?wait=0")
    assert r.status_code == 202
    body = r.json()
    assert body["settled"] is False
    assert body["waited"] is False


async def test_info(client):
    r = await client.get("/info")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "test"
    assert body["type"] == "flipper"
    assert body["device"] == "emulator://"
    assert body["emulated"] is True
    assert body["connected"] is True
    assert body["serial"] == 37000001
    assert body["model"] == "MFF101"
    # position labels are static identity, surfaced for the UI's In|Out control.
    # JSON object keys are strings.
    assert body["positions"] == {"1": "in", "2": "out"}


async def test_identify(client):
    r = await client.post("/identify")
    assert r.status_code == 204


async def test_unknown_route_404(client):
    # The old per-name routes are gone; nothing lives under /devices.
    r = await client.get("/devices/test/state")
    assert r.status_code == 404
