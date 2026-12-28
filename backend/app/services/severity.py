"""How serious is an alert? The answer follows from what it means for the business, and the company can change it in Settings.

Critical is kept for a delivery that is missed or threatened. A figure above its benchmark is a warning, however large it looks."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Setting
from .analytics import ApiError

KEY = "severity"
LEVELS = ("critical", "high", "warning", "info")
EVENTS = {      # event: (name, default level)
    "order_overdue": ("An order is past its delivery date", "critical"),
    "order_delayed": ("An order is expected after its delivery date", "critical"),
    "order_risk": ("Approved work no longer fits the lines or the people, or a waiting plan can no longer arrive in time", "critical"),
    "material_short": ("Material runs short for approved work", "high"),
    "stock_out": ("A product runs out before new stock can arrive", "high"),
    "action_overdue": ("Approved work is past its finish date", "high"),
    "order_waiting": ("An order due within 7 days still waits for approval", "warning"),
    "plant_delivery": ("Late deliveries at a plant", "warning"),
    "plant_quality": ("Rejection rate at a plant", "warning"),
    "plant_machines": ("Machine downtime at a plant", "warning"),
    "plant_cost": ("Operating cost above benchmark", "warning"),
    "plant_output": ("Production below plan", "warning"),
    "inventory_old": ("The stock count is out of date", "warning"),
    "data_old": ("The production data is out of date", "warning"),
    "approvals": ("Proposals wait for approval", "info"),
}


def levels(db: Session) -> dict[str, str]:
    row = db.get(Setting, KEY)
    mine = row.value if row else {}
    return {k: mine[k] if mine.get(k) in LEVELS else d for k, (_, d) in EVENTS.items()}


def report(db: Session) -> dict:
    now = levels(db)
    return {"levels": list(LEVELS), "events": [{"key": k, "label": n, "level": now[k], "default": d} for k, (n, d) in EVENTS.items()]}


def save(db: Session, new: dict[str, str]) -> dict:
    for k, v in new.items():
        if k not in EVENTS or v not in LEVELS:
            raise ApiError(422, "bad_severity", f"'{k}' is not an alert that can be set." if k not in EVENTS else f"'{v}' is not a level. Use {', '.join(LEVELS)}.")
    row = db.get(Setting, KEY)
    db.merge(Setting(key=KEY, value={**(row.value if row else {}), **new}))
    db.commit()
    return report(db)


def below(level: str) -> str:
    """A plant figure that is only a little outside its band counts one level lower."""
    return LEVELS[min(LEVELS.index(level) + 1, len(LEVELS) - 1)]


def worst(xs) -> str | None:
    return min(xs, key=LEVELS.index, default=None)
