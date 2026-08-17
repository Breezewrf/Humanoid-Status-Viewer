from __future__ import annotations

import fcntl
import os
import struct
from dataclasses import dataclass

from .models import CameraMode

# Linux videodev2.h constants and fixed-size structure layouts.
VIDIOC_QUERYCAP = 0x80685600
VIDIOC_ENUM_FMT = 0xC0405602
VIDIOC_ENUM_FRAMESIZES = 0xC02C564A
VIDIOC_ENUM_FRAMEINTERVALS = 0xC034564B
V4L2_BUF_TYPE_VIDEO_CAPTURE = 1
V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE = 9
V4L2_CAP_VIDEO_CAPTURE = 0x00000001
V4L2_CAP_VIDEO_CAPTURE_MPLANE = 0x00001000
V4L2_CAP_DEVICE_CAPS = 0x80000000
V4L2_FRMSIZE_TYPE_DISCRETE = 1
V4L2_FRMSIZE_TYPE_CONTINUOUS = 2
V4L2_FRMSIZE_TYPE_STEPWISE = 3
V4L2_FRMIVAL_TYPE_DISCRETE = 1


@dataclass(frozen=True)
class V4L2Capabilities:
    driver: str
    card: str
    bus_info: str
    modes: tuple[CameraMode, ...]


def _cstring(value: bytes) -> str:
    return value.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def _fourcc(value: int) -> str:
    return bytes((value >> (8 * i)) & 0xFF for i in range(4)).decode(
        "ascii", errors="replace"
    )


def _ioctl(fd: int, request: int, size: int, initial: bytes = b"") -> bytearray:
    buffer = bytearray(size)
    buffer[: len(initial)] = initial
    fcntl.ioctl(fd, request, buffer, True)
    return buffer


def _enum_intervals(fd: int, pixel_format: int, width: int, height: int) -> tuple[float, ...]:
    rates: list[float] = []
    for index in range(256):
        initial = struct.pack("=IIIII", index, pixel_format, width, height, 0)
        try:
            data = _ioctl(fd, VIDIOC_ENUM_FRAMEINTERVALS, 52, initial)
        except OSError:
            break
        interval_type = struct.unpack_from("=I", data, 16)[0]
        if interval_type != V4L2_FRMIVAL_TYPE_DISCRETE:
            break
        numerator, denominator = struct.unpack_from("=II", data, 20)
        if numerator and denominator:
            rates.append(round(denominator / numerator, 3))
    return tuple(sorted(set(rates), reverse=True))


def _enum_sizes(
    fd: int, pixel_format: int, format_name: str, description: str
) -> list[CameraMode]:
    modes: list[CameraMode] = []
    for index in range(256):
        initial = struct.pack("=III", index, pixel_format, 0)
        try:
            data = _ioctl(fd, VIDIOC_ENUM_FRAMESIZES, 44, initial)
        except OSError:
            break
        size_type = struct.unpack_from("=I", data, 8)[0]
        if size_type == V4L2_FRMSIZE_TYPE_DISCRETE:
            width, height = struct.unpack_from("=II", data, 12)
            modes.append(
                CameraMode(
                    format_name,
                    width,
                    height,
                    _enum_intervals(fd, pixel_format, width, height),
                    description,
                )
            )
        elif size_type in (V4L2_FRMSIZE_TYPE_CONTINUOUS, V4L2_FRMSIZE_TYPE_STEPWISE):
            min_width, max_width, step_width, min_height, max_height, step_height = (
                struct.unpack_from("=IIIIII", data, 12)
            )
            size_kind = "continuous" if size_type == V4L2_FRMSIZE_TYPE_CONTINUOUS else "stepwise"
            # Expose the bounds; the config API also accepts intermediate custom sizes.
            for width, height in ((min_width, min_height), (max_width, max_height)):
                modes.append(
                    CameraMode(
                        format_name,
                        width,
                        height,
                        _enum_intervals(fd, pixel_format, width, height),
                        f"{description} ({size_kind}; step {step_width}x{step_height})",
                    )
                )
            break
    return modes


def query_capabilities(path: str) -> V4L2Capabilities:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        capability = _ioctl(fd, VIDIOC_QUERYCAP, 104)
        driver = _cstring(capability[0:16])
        card = _cstring(capability[16:48])
        bus_info = _cstring(capability[48:80])
        capabilities, device_caps = struct.unpack_from("=II", capability, 84)
        effective_caps = device_caps if capabilities & V4L2_CAP_DEVICE_CAPS else capabilities
        if not effective_caps & (
            V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_VIDEO_CAPTURE_MPLANE
        ):
            raise ValueError("device is not a video capture node")

        buffer_type = (
            V4L2_BUF_TYPE_VIDEO_CAPTURE
            if effective_caps & V4L2_CAP_VIDEO_CAPTURE
            else V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE
        )
        modes: list[CameraMode] = []
        for index in range(256):
            initial = struct.pack("=II", index, buffer_type)
            try:
                data = _ioctl(fd, VIDIOC_ENUM_FMT, 64, initial)
            except OSError:
                break
            description = _cstring(data[12:44])
            pixel_format = struct.unpack_from("=I", data, 44)[0]
            format_name = _fourcc(pixel_format)
            modes.extend(_enum_sizes(fd, pixel_format, format_name, description))

        unique = {(m.pixel_format, m.width, m.height): m for m in modes}
        ordered = sorted(
            unique.values(), key=lambda m: (m.pixel_format, m.width * m.height, m.width)
        )
        return V4L2Capabilities(driver, card, bus_info, tuple(ordered))
    finally:
        os.close(fd)
