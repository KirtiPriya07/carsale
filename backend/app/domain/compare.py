"""Code-computed comparison (ADR-0022): rows, values and the 'best' per row. The model only narrates."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.protocol.ui import DiffRow

# (label, value getter, formatter, better: "low" | "high" | None)
Row = tuple[str, Callable[[Any], Any], Callable[[Any], str], str | None]

ROWS: list[Row] = [
    ("Price", lambda v: v.price_gbp, lambda x: f"£{x:,}", "low"),
    ("Year", lambda v: v.year, str, "high"),
    ("Mileage", lambda v: v.mileage, lambda x: f"{x:,} mi", "low"),
    ("Fuel", lambda v: v.fuel, str.title, None),
    ("Gearbox", lambda v: v.transmission, str.title, None),
    ("Economy", lambda v: v.mpg, lambda x: f"{x} mpg" if x else "—", "high"),
    ("EV range", lambda v: v.ev_range_mi, lambda x: f"{x} mi" if x else "—", "high"),
    ("Power", lambda v: v.power_hp, lambda x: f"{x} hp", "high"),
    ("Boot", lambda v: v.boot_l, lambda x: f"{x} L", "high"),
    ("Seats", lambda v: v.seats, str, "high"),
    ("Insurance group", lambda v: v.insurance_group, str, "low"),
    ("Colour", lambda v: v.colour, str, None),
]


def compare(vehicles: list[Any]) -> tuple[list[DiffRow], dict[str, str]]:
    """Returns UI rows and {row label: winning short_id} for rows with a clear single winner."""
    rows: list[DiffRow] = []
    winners: dict[str, str] = {}
    for label, get, fmt, better in ROWS:
        raw = [get(v) for v in vehicles]
        if all(x is None for x in raw):
            continue
        best: int | None = None
        nums = [(i, x) for i, x in enumerate(raw) if isinstance(x, int | float)]
        if better and len(nums) == len(raw) and len(set(raw)) > 1:
            target = min(x for _, x in nums) if better == "low" else max(x for _, x in nums)
            tops = [i for i, x in nums if x == target]
            if len(tops) == 1:
                best = tops[0]
                winners[label] = vehicles[best].short_id
        rows.append(DiffRow(label=label, values=[fmt(x) if x is not None else "—" for x in raw], best_index=best))
    return rows, winners
