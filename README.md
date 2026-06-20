# Thorlabs Kinesis Motion API

A containerised FastAPI service for controlling a **single** Thorlabs **Kinesis**
motion device over a REST API, plus an in-process **protocol-level APT emulator**
for development and testing without hardware.

One container fronts one stage; the routes are unqualified (`/state`, `/flip`,
…) and the container is the unit of addressing. **To control several stages, run
several containers**, each with its own config and device passthrough.

Version 0.1 implements the **MFF10x motorized filter flipper** (a two-position
device). The internal seams — transport, device, emulator — are deliberately
device-class-agnostic, so other Kinesis motion devices can be added behind the
same API later without reworking the surface.

The flipper speaks the binary **APT** protocol over a Thorlabs FTDI USB serial
port (115200 8-N-1, RTS/CTS). This service wraps that protocol behind HTTP,
serialises access to the port, and surfaces motion outcomes as meaningful HTTP
status codes.

## Quick start (no hardware)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"

cp config.example.yaml config.yaml          # edit to use 'device: emulator://'
CONFIG=config.yaml kinesis-api               # serves on 127.0.0.1:8000

# in another shell:
curl localhost:8000/state
curl -X POST localhost:8000/flip
curl localhost:8000/state
```

Interactive API docs are at `http://localhost:8000/docs`.

## Configuration

The config is a flat static YAML file (`config.example.yaml`), read once at
startup, describing the one device this container controls. A device whose
`device` is `emulator://` is backed by the simulator; everything else is
identical.

```yaml
poll_interval: 0.10     # status-bit poll period while a flip settles
default_timeout: 10.0   # hard cap on any ?wait

name: nd_filter                     # optional human label; not an address
type: flipper
device: /dev/thorlabs-nd-filter     # a STABLE udev symlink, not /dev/ttyUSB0
serial: "37003814"                  # optional; verified against the unit on open
default_wait: 3.0
position_labels: {1: in, 2: out}
```

| Field | Meaning |
|---|---|
| `name` | Human label for this stage; echoed in responses/logs and used as the operator-facing **display name** in the palmcao UI — set it to something presentable (e.g. `ND Filter`). Optional, but recommended. Not an address — the container is. |
| `type` | Device class. Only `flipper` in v0.1. |
| `device` | Serial symlink, or `emulator://` |
| `serial` | Optional 8-digit unit serial; if set, the unit's reported serial is checked on open (refuses on mismatch — catches a mis-cabled passthrough) |
| `default_wait` | Seconds a no-argument `/flip` blocks server-side (0 = fire-and-forget) |
| `position_labels` | Optional human labels for positions 1 and 2 |
| `transit_time`/`model` | Emulator behaviour (ignored for hardware) |

## API

| Method & path | Purpose |
|---|---|
| `GET /health` | Service + device status (`ok` / `unavailable`) |
| `GET /state` | Position (1/2/null), label, moving, connected |
| `GET /info` | Identity: configured fields always (incl. `positions` labels); model/serial/firmware/hw when reachable |
| `POST /flip` | Toggle to the other position |
| `POST /identify` | Blink the unit's LED (locate it physically) |

`/info` never returns `503`: the configured fields (`type`, `device`, `emulated`,
`name`, `connected`, `positions`) are always present, and the hardware-reported
fields are `null` when the unit is unreachable — so it stays useful for debugging
a device that won't connect. The palmcao UI reads `name` and `positions` from
here, so a flipper is named in exactly one place: this config.

### Positions and flip semantics

A flipper has two mechanical hard-limit positions. By convention **position 1 =
CCW hard limit, position 2 = CW hard limit**; `position_labels` attach human
names. `/flip` reads which limit is currently held and jogs toward the other,
then polls the status bits until that limit latches — so `/state` is always
verified against the hardware, never assumed.

`/flip` blocks server-side up to the device's `default_wait` (override with
`?wait=<seconds>`, capped by `default_timeout`); the lock is released between
polls, so a long wait never starves a concurrent `/state` read. `?wait=0`
returns `202` immediately for fire-and-forget. This same non-blocking core
(issue → poll-settled) is what generalises to slower future motion devices,
which would simply set a small/zero `default_wait` and have clients poll
`/state`.

```
POST /flip          -> 200 {position: 2, label: out, settled: true}   (~0.5s)
POST /flip?wait=0   -> 202 {position: null, moving: true, settled: false}
```

### Errors

| Situation | Status |
|---|---|
| Bad request (validation) | `422` |
| Port won't open / serial dropped / serial mismatch | `503` |
| Flip issued but target not confirmed within the wait window (jam) | `504` |

A `504` body carries the last-read state so the client can see how far it got.
There is no CONEX-style deferred error model — APT has none for the MFF.

## Deployment (Podman)

1. **Find the unit's USB identity** on the host:
   ```bash
   lsusb | grep -i -E 'thorlabs|future technology|0403'
   ```
   Thorlabs units are FTDI (vendor `0403`). Note the **product ID**:
   - `6001` (stock FTDI): the kernel `ftdi_sio` driver binds automatically and a
     `/dev/ttyUSB*` appears.
   - `faf0` (Thorlabs APT): `ftdi_sio` may **not** auto-bind. Install
     `udev/98-thorlabs-ftdi-new_id.rules` (provided) so the driver is told about
     the PID and the port appears.

2. **Install the udev rules** so each unit gets a stable name (edit the serial):
   ```bash
   sudo cp udev/99-thorlabs-kinesis.rules /etc/udev/rules.d/
   sudo cp udev/98-thorlabs-ftdi-new_id.rules /etc/udev/rules.d/   # only if PID is faf0
   sudo udevadm control --reload && sudo udevadm trigger
   ```
   Map the resulting `/dev/thorlabs-*` symlink in `config.yaml`.

3. **Build and run:**
   ```bash
   podman build -t thorlabs-kinesis -f Dockerfile .
   podman run -d --name kinesis \
     -p 127.0.0.1:8000:8000 \
     -v ./config.yaml:/app/config.yaml:ro \
     --device=/dev/thorlabs-nd-filter \
     thorlabs-kinesis
   ```
   or `podman-compose up` using `compose.yaml`. For multiple stages, run this
   once per stage with a distinct `--name`, port, config, and `--device`.

**Hotplug caveat:** with per-device passthrough, a unit physically unplugged and
replugged may reappear on a new `/dev/ttyUSB*` minor the running container can't
see — restart the container to recover. The udev rules key the symlink on the
unit's serial, so a replug into any port still resolves to the same name.

## Security

No authentication by default — bind to `127.0.0.1` or a trusted lab subnet. To
require a shared key, set `API_KEY=…`; clients then send `X-API-Key: …`.

## Testing

```bash
pip install -e ".[dev]"
pytest
```

Tests run entirely against the emulator: the APT codec is exercised byte-for-byte
(`tests/test_apt.py`), the `FlipperDevice` choreography against the fake unit
(`tests/test_device.py`), and the HTTP surface end-to-end (`tests/test_api.py`).

## Project layout

```
src/kinesis/
  config.py      # flat YAML -> pydantic model (one device)
  apt.py         # APT binary codec (framing, message builders, decoders)
  transport.py   # Transport seam: SerialTransport | EmulatorTransport
  emulator.py    # Protocol-level fake MFF10x flipper
  device.py      # Device protocol + blocking FlipperDevice logic
  controller.py  # Single-device transport, lock, lazy reconnect, settle polling
  models.py      # Request/response schemas
  app.py         # FastAPI routes + error mapping
udev/            # Stable device-naming rules + FTDI new_id hook
Dockerfile, compose.yaml
```

## Deliberately out of scope (v0.1)

Absolute go-to-position, relative moves, homing (a flipper has none), `stop`
(a flip is sub-second), and EEPROM parameter writes (`MFF_OPERPARAMS` — flip
transit time / operating mode). The latter write to flash and are
alignment/calibration concerns: do them once on the bench in Kinesis, not over a
runtime API.
