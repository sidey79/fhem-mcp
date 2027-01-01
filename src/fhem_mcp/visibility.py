"""Operator-defined device visibility filter.

The operator selects with a devspec subset which devices an MCP client may see.
The expressions are evaluated here, never by FHEM and never from caller input, so
that devices which are only written to a config file are covered as well.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
import re


ENV_VISIBLE = "FHEM_MCP_VISIBLE_DEVICES"
ENV_HIDDEN = "FHEM_MCP_HIDDEN_DEVICES"
ENV_ALLOW_LOGS = "FHEM_MCP_ALLOW_UNFILTERED_LOGS"
ENV_FILTER_USERNAME = "FHEM_MCP_FILTER_USERNAME"
ENV_FILTER_PASSWORD_FILE = "FHEM_MCP_FILTER_PASSWORD_FILE"
DEFAULT_ROOT_CONFIG = "fhem.cfg"

_TRUE_VALUES = ("1", "true", "yes", "on")
_FALSE_VALUES = ("0", "false", "no", "off")
_KEYS = ("NAME", "TYPE", "room", "group")
_LIST_KEYS = ("room", "group")


@dataclass(frozen=True)
class DeviceFacts:
    """The only properties of a device a devspec can look at."""

    device_type: str | None = None
    room: str | None = None
    group: str | None = None


@dataclass(frozen=True)
class _Condition:
    key: str
    pattern: re.Pattern[str]

    def matches(self, name: str, facts: DeviceFacts) -> bool:
        value = {
            "NAME": name,
            "TYPE": facts.device_type,
            "room": facts.room,
            "group": facts.group,
        }[self.key]
        if value is None:
            return False
        if self.key in _LIST_KEYS:
            return self.pattern.search(value) is not None
        return self.pattern.fullmatch(value) is not None


def _compile_condition(part: str) -> _Condition:
    part = part.strip()
    if not part:
        raise ValueError("empty devspec element")
    if part.startswith("{"):
        raise ValueError(f"Perl expressions are not supported: {part!r}")
    if part.startswith(("i:", "r:", "a:")):
        raise ValueError(f"the i:, r: and a: prefixes are not supported: {part!r}")
    key, separator, value = part.partition("=")
    if not separator:
        key, value = "NAME", part
        if any(ch in part for ch in "~<>"):
            raise ValueError(f"unsupported devspec operator: {part!r}")
    if key not in _KEYS:
        raise ValueError(
            f"unsupported devspec key or operator in {part!r}; use NAME, TYPE, room or group"
        )
    if not value:
        raise ValueError(f"empty devspec value: {part!r}")
    # A comma splits "{1,3}" into two halves which would silently match nothing.
    if value.count("{") != value.count("}"):
        raise ValueError(f"unbalanced braces (a comma separates elements): {part!r}")
    try:
        pattern = re.compile(value)
        if key in _LIST_KEYS:
            # Like FHEM's devspec2array: one entry of the comma separated list.
            pattern = re.compile(f"(?:^|,)(?:{value})(?:,|$)")
    except re.error as exc:
        raise ValueError(f"invalid regex in {part!r}: {exc}") from exc
    return _Condition(key, pattern)


class Devspec:
    """``a,b`` is a union, ``a:FILTER=b`` an intersection."""

    def __init__(self, text: str, option: str) -> None:
        self.option = option
        try:
            self.elements = tuple(
                (
                    element.strip(),
                    tuple(map(_compile_condition, element.split(":FILTER="))),
                )
                for element in text.split(",")
            )
        except ValueError as exc:
            raise ValueError(f"{option}: {exc}") from exc

    @staticmethod
    def _all(conditions: tuple[_Condition, ...], name: str, facts: DeviceFacts) -> bool:
        return all(condition.matches(name, facts) for condition in conditions)

    def matches(self, name: str, facts: DeviceFacts) -> bool:
        return any(self._all(conditions, name, facts) for _, conditions in self.elements)

    def unmatched(self, views: tuple[Mapping[str, DeviceFacts], ...]) -> list[str]:
        """Elements that select no device in any view, usually a typo."""
        return [
            element
            for element, conditions in self.elements
            if not any(
                self._all(conditions, name, facts)
                for view in views
                for name, facts in view.items()
            )
        ]


@dataclass(frozen=True)
class VisibilityPolicy:
    visible: Devspec | None = None
    hidden: Devspec | None = None

    def matches(self, name: str, facts: DeviceFacts) -> bool:
        if self.visible is not None and not self.visible.matches(name, facts):
            return False
        return self.hidden is None or not self.hidden.matches(name, facts)

    def visible_names(self, *views: Mapping[str, DeviceFacts]) -> frozenset[str]:
        """A device is visible if it passes in every view that knows it."""
        names = {name for view in views for name in view}
        return frozenset(
            name
            for name in names
            if all(self.matches(name, view[name]) for view in views if name in view)
        )

    def unmatched(self, *views: Mapping[str, DeviceFacts]) -> list[str]:
        return [
            f"{devspec.option}: {element!r}"
            for devspec in (self.visible, self.hidden)
            if devspec is not None
            for element in devspec.unmatched(views)
        ]


@dataclass(frozen=True)
class VisibilitySettings:
    """Everything the operator configured for the filter."""

    policy: VisibilityPolicy
    root_config: str = DEFAULT_ROOT_CONFIG
    allow_unfiltered_logs: bool = False
    username: str | None = None
    password: str | None = None
    ca_file: str | None = None

    @classmethod
    def from_options(
        cls,
        environ: Mapping[str, str],
        visible_devices: str | None = None,
        hidden_devices: str | None = None,
        root_config: str = DEFAULT_ROOT_CONFIG,
        allow_unfiltered_logs: bool | None = None,
        ca_file: str | None = None,
    ) -> VisibilitySettings | None:
        """Command line values win over the environment. ``None``: no filter."""
        if visible_devices is None:
            visible_devices = environ.get(ENV_VISIBLE)
        if hidden_devices is None:
            hidden_devices = environ.get(ENV_HIDDEN)
        if allow_unfiltered_logs is None:
            allow_unfiltered_logs = _parse_switch(environ.get(ENV_ALLOW_LOGS))
        if visible_devices is None and hidden_devices is None:
            return None

        username = environ.get(ENV_FILTER_USERNAME)
        password_file = environ.get(ENV_FILTER_PASSWORD_FILE)
        if (username is None) != (password_file is None):
            raise ValueError(
                f"{ENV_FILTER_USERNAME} and {ENV_FILTER_PASSWORD_FILE} must be set together"
            )
        password = None
        if password_file is not None:
            password = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")

        return cls(
            policy=VisibilityPolicy(
                visible=None if visible_devices is None else Devspec(visible_devices, "visible-devices"),
                hidden=None if hidden_devices is None else Devspec(hidden_devices, "hidden-devices"),
            ),
            root_config=root_config,
            allow_unfiltered_logs=allow_unfiltered_logs,
            username=username,
            password=password,
            ca_file=ca_file,
        )


def _parse_switch(value: str | None) -> bool:
    if value is None or value.lower() in _FALSE_VALUES:
        return False
    if value.lower() in _TRUE_VALUES:
        return True
    raise ValueError(f"{ENV_ALLOW_LOGS} must be one of {'/'.join(_TRUE_VALUES + _FALSE_VALUES)}")
