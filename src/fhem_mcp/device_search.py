"""Device rows and filters shared by the config and the live device list.

Callers pass values that are already masked, so a filter cannot probe a secret.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

ROW_ATTRIBUTES = ("alias", "room", "genericDeviceType")


def device_row(
    name: str, device_type: str | None, attributes: Mapping[str, str | None]
) -> dict[str, str | None]:
    row = {"name": name, "type": device_type}
    row.update({key: attributes.get(key) for key in ROW_ATTRIBUTES})
    return row


def _normalize(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    candidate = value.strip().casefold()
    if not candidate:
        raise ValueError(f"{field_name} must not be empty; omit it to disable the filter")
    return candidate


@dataclass(frozen=True)
class DeviceFilter:
    """Case-insensitive filters; a device must match every filter that is set."""

    name_contains: str | None = None
    room: str | None = None
    type: str | None = None
    generic_device_type: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("name_contains", "room", "type", "generic_device_type"):
            object.__setattr__(
                self, field_name, _normalize(getattr(self, field_name), field_name)
            )

    def matches(self, row: Mapping[str, str | None]) -> bool:
        def value(key: str) -> str:
            return (row.get(key) or "").strip().casefold()

        if self.name_contains is not None and not any(
            self.name_contains in value(key) for key in ("name", "alias")
        ):
            return False
        if self.room is not None and self.room not in [
            room.strip() for room in value("room").split(",")
        ]:
            return False
        if self.type is not None and self.type != value("type"):
            return False
        return (
            self.generic_device_type is None
            or self.generic_device_type == value("genericDeviceType")
        )
