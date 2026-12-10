"""Coordinate mapping between the workstation canvas and the device panel.

All functions are pure and are covered by portrait, landscape, letterbox,
zoom, pan and invalid-input tests. Nothing here sends a command.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


class MappingError(ValueError):
    """A viewport or device coordinate cannot be mapped safely."""


@dataclass(frozen=True)
class Viewport:
    """Displayed canvas geometry in CSS pixels."""

    width: float
    height: float
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0

    def validated(self):
        for label, value in (
            ("viewport width", self.width),
            ("viewport height", self.height),
            ("zoom", self.zoom),
            ("pan x", self.pan_x),
            ("pan y", self.pan_y),
        ):
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                raise MappingError(f"{label} must be a finite number")
        if self.width <= 0 or self.height <= 0:
            raise MappingError("viewport dimensions must be positive")
        if not 0.1 <= self.zoom <= 8.0:
            raise MappingError("zoom must be between 0.1 and 8.0")
        if abs(self.pan_x) > 100_000 or abs(self.pan_y) > 100_000:
            raise MappingError("pan offset is outside the supported range")
        return self


@dataclass(frozen=True)
class FrameGeometry:
    """Encoded frame size and the physical panel size it represents."""

    frame_width: int
    frame_height: int
    panel_width: int
    panel_height: int
    rotation: int = 0

    def validated(self):
        for label, value in (
            ("frame width", self.frame_width),
            ("frame height", self.frame_height),
            ("panel width", self.panel_width),
            ("panel height", self.panel_height),
        ):
            if not isinstance(value, int) or value <= 0:
                raise MappingError(f"{label} must be a positive integer")
        if self.frame_width > 16_384 or self.frame_height > 16_384:
            raise MappingError("frame dimensions exceed the supported range")
        if self.rotation not in (0, 1, 2, 3):
            raise MappingError("rotation must be 0, 1, 2 or 3")
        return self


@dataclass(frozen=True)
class ContentRect:
    left: float
    top: float
    width: float
    height: float


def content_rect(viewport: Viewport, frame: FrameGeometry, *, fit="contain"):
    """Return the on-screen rectangle that displays the device frame."""
    viewport.validated()
    frame.validated()
    if fit not in {"contain", "cover"}:
        raise MappingError("fit must be contain or cover")
    base = min(
        viewport.width / frame.frame_width,
        viewport.height / frame.frame_height,
    )
    if fit == "cover":
        base = max(
            viewport.width / frame.frame_width,
            viewport.height / frame.frame_height,
        )
    scale = base * viewport.zoom
    width = frame.frame_width * scale
    height = frame.frame_height * scale
    left = (viewport.width - width) / 2 + viewport.pan_x
    top = (viewport.height - height) / 2 + viewport.pan_y
    return ContentRect(left, top, width, height)


def device_point(x, y, viewport: Viewport, frame: FrameGeometry, *, fit="contain"):
    """Map a canvas point to a validated device pixel coordinate.

    The returned coordinate is in the device's current rotation, so a
    landscape stream maps to a landscape panel. Points outside the displayed
    content (letterbox area or beyond the zoomed frame) are rejected rather
    than clamped, which prevents accidental taps on the wrong control.
    """
    for label, value in (("x", x), ("y", y)):
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise MappingError(f"{label} must be a finite number")
    rect = content_rect(viewport, frame, fit=fit)
    if rect.width <= 0 or rect.height <= 0:
        raise MappingError("displayed frame has no area")
    if not (rect.left <= x <= rect.left + rect.width):
        raise MappingError("point is outside the displayed device frame")
    if not (rect.top <= y <= rect.top + rect.height):
        raise MappingError("point is outside the displayed device frame")
    scale_x = frame.panel_width / rect.width
    scale_y = frame.panel_height / rect.height
    device_x = round((x - rect.left) * scale_x)
    device_y = round((y - rect.top) * scale_y)
    device_x = max(0, min(frame.panel_width - 1, device_x))
    device_y = max(0, min(frame.panel_height - 1, device_y))
    return device_x, device_y


def normalized_point(nx, ny, frame: FrameGeometry, *, stream_generation, current_generation):
    """Map normalised stream coordinates (0..1) and reject stale generations."""
    if stream_generation != current_generation:
        raise MappingError(
            "coordinates were captured for a stale stream generation"
        )
    for label, value in (("x", nx), ("y", ny)):
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            raise MappingError(f"normalised {label} must be a finite number")
        if value < 0 or value > 1:
            raise MappingError(f"normalised {label} must be between 0 and 1")
    frame.validated()
    x = round(float(nx) * (frame.panel_width - 1))
    y = round(float(ny) * (frame.panel_height - 1))
    return max(0, min(frame.panel_width - 1, x)), max(0, min(frame.panel_height - 1, y))


def panel_dimensions(physical_width, physical_height, rotation):
    """Swap the panel size for a 90/270 degree rotation."""
    if rotation in (1, 3):
        return int(physical_height), int(physical_width)
    return int(physical_width), int(physical_height)


__all__ = [
    "ContentRect",
    "FrameGeometry",
    "MappingError",
    "Viewport",
    "content_rect",
    "device_point",
    "normalized_point",
    "panel_dimensions",
]
