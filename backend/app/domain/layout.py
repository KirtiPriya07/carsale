"""The results grid as the buyer sees it, spelled out for the model. Counted by code, never by the LLM."""

from __future__ import annotations

from collections.abc import Collection, Mapping


def scroll_position(grid_ids: list[str], visible_ids: Collection[str], partial_ids: Collection[str] = ()) -> str:
    """How many cars their screen shows right now, and where in the list they have scrolled to."""
    total = len(grid_ids)
    seen = set(visible_ids)
    at = [n for n, cid in enumerate(grid_ids, 1) if cid in seen]
    if not at:
        return f"no car is visible on their screen right now, {total} in their grid (mention only if they ask)"
    cut = len(set(partial_ids) & set(grid_ids) & seen)
    how = f"{len(at) - cut} fully and {cut} only partly (cut off)" if cut else "all of them fully"
    return (f"{len(at)} cars on their screen: {how}; #{at[0]} to #{at[-1]} of {total}; "
            f"{at[0] - 1} above, {total - at[-1]} below")


def describe_rows(grid_ids: list[str], visible_ids: Collection[str], columns: int, names: Mapping[str, str],
                  partial_ids: Collection[str] = ()) -> str:
    """Rows top to bottom; L = place counted from the left, R = from the right."""
    seen, cut = set(visible_ids), set(partial_ids)
    rows: dict[int, list[str]] = {}
    for i, cid in enumerate(grid_ids):
        if cid in seen and cid in names:
            rows.setdefault(i // columns, []).append(cid)
    shown = [rows[r] for r in sorted(rows)]
    if not shown:
        return ""

    def car(cid: str) -> str:
        return f"{cid} {names[cid]}" + (" (partly)" if cid in cut else "")

    if columns == 1:
        return "one column, top to bottom: " + "; ".join(f"{n}) {car(row[0])}" for n, row in enumerate(shown, 1))
    parts = []
    for n, row in enumerate(shown):
        label = "row" if len(shown) == 1 else "TOP row" if n == 0 else "BOTTOM row" if n == len(shown) - 1 else (
            f"row {n + 1} from top")
        parts.append(f"{label}: " + " ; ".join(f"[L{i + 1} R{len(row) - i}] {car(c)}" for i, c in enumerate(row)))
    return f"{columns} across. " + " || ".join(parts)
