"""The results grid as the buyer sees it, spelled out for the model. Positions are counted by code, never by the LLM."""

from __future__ import annotations

from collections.abc import Mapping

MAX_CARS = 16  # keeps the note short (rule 8)


def describe_rows(grid_ids: list[str], visible_ids: list[str], columns: int, names: Mapping[str, str]) -> str:
    """Rows top to bottom; L = place counted from the left, R = from the right."""
    seen = set(visible_ids)
    rows: dict[int, list[str]] = {}
    for i, cid in enumerate(grid_ids):
        if cid in seen and cid in names:
            rows.setdefault(i // columns, []).append(cid)
    shown = [rows[r] for r in sorted(rows)]
    if not shown:
        return ""
    if columns == 1:
        column = [row[0] for row in shown][:MAX_CARS]
        return "one column, top to bottom: " + "; ".join(f"{n}) {c} {names[c]}" for n, c in enumerate(column, 1))
    parts, listed = [], 0
    for n, row in enumerate(shown):
        if listed >= MAX_CARS:
            break
        listed += len(row)
        label = "row" if len(shown) == 1 else "TOP row" if n == 0 else "BOTTOM row" if n == len(shown) - 1 else (
            f"row {n + 1} from top")
        cars = " ; ".join(f"[L{i + 1} R{len(row) - i}] {c} {names[c]}" for i, c in enumerate(row))
        parts.append(f"{label}: {cars}")
    return f"{columns} across. " + " || ".join(parts)
