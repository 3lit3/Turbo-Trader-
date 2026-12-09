"""Selectable multi-timeframe configurations.

Exactly two complete, mutually exclusive mappings are supported:

* ``A`` (default, current behaviour): H1 trend -> M15 order blocks -> M5 entry.
* ``B`` (original):                   H4 trend -> H1 order blocks -> M15 entry.

The entry timeframe is *part of* the configuration and is never mixed across
configurations. Every timeframe is derived from the same closed M5 base stream,
so switching configuration never changes the data feed or the broker calls.
"""
from __future__ import annotations

from dataclasses import dataclass

#: Seconds per bar for every timeframe the engine can derive from M5.
TF_SECONDS: dict[str, int] = {
    "M5": 5 * 60,
    "M15": 15 * 60,
    "H1": 60 * 60,
    "H4": 4 * 60 * 60,
}

#: Dashboard labels.
TF_LABEL: dict[str, str] = {"M5": "5M", "M15": "15M", "H1": "1H", "H4": "4H"}

DEFAULT_CONFIG = "A"


@dataclass(frozen=True, slots=True)
class TimeframeConfig:
    """One complete role mapping: trend, order block and entry timeframe."""

    key: str
    name: str
    trend: str
    order_block: str
    entry: str

    @property
    def label(self) -> str:
        return (f"{TF_LABEL[self.trend]} trend · "
                f"{TF_LABEL[self.order_block]} OB · "
                f"{TF_LABEL[self.entry]} entry")

    @property
    def arrow(self) -> str:
        return (f"{TF_LABEL[self.trend]} → {TF_LABEL[self.order_block]} → "
                f"{TF_LABEL[self.entry]}")

    @property
    def entry_seconds(self) -> int:
        return TF_SECONDS[self.entry]

    def as_dict(self) -> dict[str, str]:
        return {
            "config": self.key,
            "name": self.name,
            "label": self.label,
            "arrow": self.arrow,
            "trend": self.trend,
            "order_block": self.order_block,
            "entry": self.entry,
        }


CONFIGS: dict[str, TimeframeConfig] = {
    "A": TimeframeConfig(
        key="A",
        name="Current configuration",
        trend="H1",
        order_block="M15",
        entry="M5",
    ),
    "B": TimeframeConfig(
        key="B",
        name="Original configuration",
        trend="H4",
        order_block="H1",
        entry="M15",
    ),
}


def resolve(key: str | None) -> TimeframeConfig:
    """Return the configuration for ``key`` (case-insensitive), or raise."""
    normalized = (key or DEFAULT_CONFIG).strip().upper()
    try:
        return CONFIGS[normalized]
    except KeyError as exc:
        raise ValueError(
            f"unknown timeframe configuration {key!r}; use 'A' or 'B'"
        ) from exc


def options() -> list[dict[str, str]]:
    """Serialisable list for the dashboard selector."""
    return [cfg.as_dict() for cfg in CONFIGS.values()]
