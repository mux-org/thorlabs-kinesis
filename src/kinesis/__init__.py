"""Thorlabs Kinesis motion-device REST API.

A containerised FastAPI service controlling a single Thorlabs Kinesis motion
device over HTTP, with an in-process protocol-level APT emulator for
development and testing without hardware.  Version 0.1 implements the MFF10x
motorized filter flipper; the device seam is deliberately generic so other
Kinesis motion devices can be added behind it later.  Run one container per
stage.
"""

__version__ = "0.1.0"
