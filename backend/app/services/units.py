"""Units of measurement. Only units of the same kind can be converted; anything else is an error, never a guess."""
from __future__ import annotations

KINDS = {"mass": {"mg": 1e-6, "g": 1e-3, "kg": 1.0, "t": 1000.0}, "volume": {"ml": 1e-3, "l": 1.0, "kl": 1000.0}, "count": {"pcs": 1.0, "dozen": 12.0, "thousand": 1000.0}, "length": {"mm": 1e-3, "cm": 1e-2, "m": 1.0, "km": 1000.0}}
ALL = {u: (k, f) for k, v in KINDS.items() for u, f in v.items()}
SAME = {"kgs": "kg", "kilogram": "kg", "gram": "g", "gm": "g", "gms": "g", "tonne": "t", "ton": "t", "litre": "l", "liter": "l", "ltr": "l", "lt": "l", "pc": "pcs", "piece": "pcs", "pieces": "pcs", "nos": "pcs", "no": "pcs", "each": "pcs", "ea": "pcs", "metre": "m", "meter": "m"}


class UnitError(ValueError):
    pass


def clean(u: str) -> str:
    x = (u or "").strip().lower().rstrip(".")
    x = SAME.get(x, x)
    if x not in ALL:
        raise UnitError(f"'{u}' is not a known unit. Use one of: {', '.join(ALL)}.")
    return x


def convert(q: float, a: str, b: str) -> float:
    a, b = clean(a), clean(b)
    if ALL[a][0] != ALL[b][0]:
        raise UnitError(f"{a} cannot be turned into {b}: one measures {ALL[a][0]}, the other {ALL[b][0]}.")
    return q * ALL[a][1] / ALL[b][1]


def whole(u: str) -> bool:
    return ALL[clean(u)][0] == "count"
