"""Set-up data of the company: lines, shifts, calendars, stops, changeovers, materials, recipes, stock, deliveries and people.

One table of fields (KINDS) drives everything: the forms, the templates, the checks, the import and the explanation of what is needed.
- Every change is checked, and written to the change history with the old and the new values.
- Nothing is ever deleted. A record is switched off, so old plans stay explainable. An approved recipe is not changed; it gets a new version.
- An import is checked first and saved in one step, all of it or nothing."""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (AuditLog, CalendarDay, Changeover, LabourNeed, LineProduct, LineStop, Destination, Material, MaterialIncoming, MaterialLot, MaterialPolicy, PastOrder, Plant, PlantProduct, Product, ProductionLine, Recipe,
                      RecipeItem, Setting, StaffGroup, WorkShift)
from . import bizcal, units
from .analytics import ApiError
from .planner import DAYS

MAX_ROWS, MAX_BYTES = 20_000, 5_000_000


@dataclass
class F:
    name: str
    label: str
    type: str = "text"          # text int number percent date datetime time bool choice days breaks unit | plant product line shift material recipe
    required: bool = False
    help: str = ""
    options: tuple = ()
    default: object = None
    low: float | None = None
    high: float | None = None
    example: str = ""
    needs: str | None = None    # data right a person needs to see it


@dataclass
class Kind:
    title: str
    text: str
    model: type
    fields: list[F]
    unique: tuple = ()
    group: str = ""
    dataset: bool = False
    more: dict = field(default_factory=dict)


PLANT = F("plant_id", "Plant", "plant", True, "Plant code or name", example="PLANT-1")
FROM, TO = F("valid_from", "Valid from", "date", example="2027-01-01"), F("valid_to", "Valid to", "date", example="2027-12-31")
KINDS: dict[str, Kind] = {
    "lines": Kind("Production lines", "Every line that makes products. Without lines, plans use the daily figures of the plant.", ProductionLine,
                  [PLANT, F("code", "Line code", required=True, example="L1"), F("name", "Line name", required=True, example="Filling line 1")], ("plant_id", "code"), "Lines"),
    "line-products": Kind("Products per line", "What each line may make, and how fast. A product that is not listed is never put on the line.", LineProduct,
                          [F("line_id", "Line", "line", True, "Plant code / line code", example="PLANT-1 / L1"), F("product_id", "Product", "product", True, "Product code or name", example="SKU-1"),
                           F("units_per_hour", "Units per hour", "number", True, "Units made in an hour, rejects included, at normal speed", low=0.001, example="1200"),
                           F("efficiency_pct", "Speed really reached (%)", "percent", default=100.0, low=1, high=100, help="Normal losses in speed. 100 if units per hour is what you really make", example="92"),
                           F("batch_units", "Batch size (units)", "int", low=1, help="Only whole batches are planned. Empty: any quantity", example="600"), F("can_pause", "A batch may pause", "bool", default=True, help="No: a batch has to finish before the shift ends", example="yes")], ("line_id", "product_id"), "Lines"),
    "shifts": Kind("Shifts", "Working hours, breaks and overtime, per plant or per line.", WorkShift,
                   [PLANT, F("line_id", "Only this line", "line", help="Empty: all lines of the plant", example=""), F("name", "Shift name", required=True, example="Morning"), F("start", "Starts", "time", True, example="06:00"),
                    F("end", "Ends", "time", True, "An end before the start is on the next day", example="14:00"), F("weekdays", "Days", "days", default="Mon Tue Wed Thu Fri Sat", example="Mon Tue Wed Thu Fri Sat"),
                    F("breaks", "Breaks", "breaks", help="For example 10:00-10:30; 12:00-12:15", example="10:00-10:30"), F("rate_pct", "Speed in this shift (%)", "percent", default=100.0, low=1, high=100, example="100"),
                    F("overtime", "Overtime shift", "bool", default=False, help="Used only when a plan is allowed to use overtime", example="no"), F("extra_cost_hour", "Extra cost per hour (₹)", "number", low=0, needs="cost", help="What an hour of this shift costs more than a normal hour, for one line", example=""), FROM, TO], ("plant_id", "line_id", "name", "valid_from"), "Shifts and calendar"),
    "calendar": Kind("Plant calendar", "Closed days of one plant, part-day closures and extra working days. Company-wide closed days are under Settings.", CalendarDay,
                     [PLANT, F("date_from", "From", "date", True, example="2027-01-26"), F("date_to", "To", "date", help="Empty: one day", example="2027-01-26"), F("kind", "Closed or open", "choice", options=("closed", "open"), default="closed", example="closed"),
                      F("start", "From time", "time", help="Only for a part of the day", example=""), F("end", "To time", "time", example=""), F("reason", "Reason", example="Republic Day")], ("plant_id", "date_from", "kind", "start"), "Shifts and calendar"),
    "stops": Kind("Planned stops", "Maintenance and other planned stops of a line.", LineStop,
                  [F("line_id", "Line", "line", True, "Plant code / line code", example="PLANT-1 / L1"), F("starts_at", "Starts", "datetime", True, example="2027-01-10 08:00"), F("ends_at", "Ends", "datetime", True, example="2027-01-10 14:00"),
                   F("kind", "Kind", "choice", options=("maintenance", "cleaning", "trial", "other"), default="maintenance", example="maintenance"), F("reason", "Reason", example="Yearly service")], ("line_id", "starts_at"), "Shifts and calendar"),
    "changeovers": Kind("Changeover times", "Minutes from one product to the next. A to B and B to A are separate. Empty means any.", Changeover,
                        [F("line_id", "Line", "line", help="Empty: every line", example=""), F("from_product_id", "From product", "product", help="Empty: any", example="SKU-1"), F("to_product_id", "To product", "product", help="Empty: any", example="SKU-2"),
                         F("minutes", "Minutes", "number", True, low=0, high=10_000, example="45"), F("cost", "Cost (₹)", "number", default=0.0, low=0, needs="cost", help="Cleaning, lost material and set-up", example="2500"), F("note", "Note", example="")], ("line_id", "from_product_id", "to_product_id"), "Lines"),
    "materials": Kind("Materials", "Raw materials, packaging, consumables and intermediate products.", Material,
                      [F("code", "Material code", required=True, example="RM-1"), F("name", "Material name", required=True, example="Perfume oil"), F("category", "Kind", "choice", options=("raw", "packaging", "consumable", "intermediate"), default="raw", example="raw"),
                       F("unit", "Unit", "unit", True, f"One of {', '.join(units.ALL)}", example="kg"), F("unit_cost", "Cost per unit (₹)", "number", low=0, needs="cost", example="850"), F("supplier", "Supplier", example=""), F("lead_days", "Days from order to delivery", "int", low=0, high=1000, example="14")], ("code",), "Materials"),
    "stock-rules": Kind("Safety stock", "The quantity of a material that plans must leave untouched at a plant.", MaterialPolicy,
                        [PLANT, F("material_id", "Material", "material", True, "Material code or name", example="RM-1"), F("safety_stock", "Safety stock", "number", default=0.0, low=0, example="200"), F("reorder_point", "Order again at", "number", low=0, example="500")], ("material_id", "plant_id"), "Materials"),
    "stock": Kind("Material stock", "The last count of each material, per plant and batch.", MaterialLot,
                  [PLANT, F("material_id", "Material", "material", True, "Material code or name", example="RM-1"), F("batch", "Batch", default="", example="B-1042"), F("quantity", "Quantity", "number", True, "In the unit of the material", low=0, example="1500"),
                   F("counted_on", "Counted on", "date", True, example="2027-01-04"), F("expires_on", "Expires on", "date", example=""), F("status", "Status", "choice", options=("released", "quarantine", "blocked"), default="released", help="Only released stock is used", example="released"), F("location", "Location", example="")],
                  ("plant_id", "material_id", "batch"), "Materials", True),
    "deliveries": Kind("Deliveries on their way", "Material that was ordered. Only confirmed deliveries are planned with, from the day after they arrive.", MaterialIncoming,
                       [PLANT, F("material_id", "Material", "material", True, "Material code or name", example="RM-1"), F("quantity", "Quantity", "number", True, low=0.000001, example="800"), F("due_on", "Arrives on", "date", True, example="2027-01-12"),
                        F("confirmed", "Confirmed by the supplier", "bool", default=False, example="yes"), F("reference", "Purchase order", example="PO-7781")], ("plant_id", "material_id", "due_on", "reference"), "Materials", True),
    "recipes": Kind("Recipes", "A version of what goes into a product, or into an intermediate product. Only an approved version is used.", Recipe,
                    [F("product_id", "Product", "product", help="The finished product", example="SKU-1"), F("material_id", "Or intermediate", "material", help="Fill in this one instead, for an intermediate product", example=""), F("plant_id", "Only at this plant", "plant", help="Empty: every plant", example=""),
                     F("version", "Version", required=True, example="v1"), F("output_quantity", "Makes this many units", "number", True, "The quantities below are for this many units", low=0.000001, example="1000"),
                     F("output_is", "Units are", "choice", options=("made", "good"), default="made", help="made: rejects still have to be added. good: the quantities already include rejects", example="made"), F("status", "Status", "choice", options=("draft", "approved", "ended"), default="draft", example="draft"), FROM, TO], ("product_id", "material_id", "plant_id", "version"), "Materials"),
    "recipe-items": Kind("Recipe lines", "The materials of a recipe.", RecipeItem,
                         [F("recipe_id", "Recipe", "recipe", True, "Product or material code / version", example="SKU-1 / v1"), F("material_id", "Material", "material", True, example="RM-1"), F("quantity", "Quantity", "number", True, "For the number of units the recipe makes", low=0.000001, example="12.5"),
                          F("unit", "Unit", "unit", True, "Is converted to the unit of the material", example="kg"), F("loss_pct", "Lost in production (%)", "percent", default=0.0, low=0, high=90, help="Spillage and trimming, not rejected units", example="1.5"),
                          F("substitute_id", "Approved substitute", "material", help="Shown as an option. It is never used by itself", example="")], ("recipe_id", "material_id"), "Materials"),
    "people": Kind("People per shift", "How many people with a skill work in a shift. Numbers only, no names.", StaffGroup,
                   [PLANT, F("shift_id", "Shift", "shift", help="Plant code / shift name. Empty: the same in every shift", example="PLANT-1 / Morning"), F("skill", "Skill", required=True, example="Operator"), F("people", "People", "int", True, low=0, high=100_000, example="24"),
                    F("absent", "Away on average", "int", default=0, low=0, help="Leave, illness and training", example="2"), F("cost_hour", "Average cost per hour (₹)", "number", low=0, needs="workforce", help="Average of the group. Shown for information: making cost already includes it", example=""), FROM, TO], ("plant_id", "shift_id", "skill", "valid_from"), "People"),
    "crews": Kind("Crew per product", "How many people one line needs while it makes a product.", LabourNeed,
                  [F("product_id", "Product", "product", True, example="SKU-1"), F("line_id", "Line", "line", help="Empty: every line", example=""), F("skill", "Skill", required=True, example="Operator"), F("people", "People", "int", True, low=1, high=10_000, example="6")], ("product_id", "line_id", "skill"), "People"),
    "past-orders": Kind("Past orders", "Orders that were decided in the past, as they really happened. Only used to compare: what would this app have advised with what was known on that day?", PastOrder,
                        [F("reference", "Order number", required=True, example="SO-10452"), F("decided_on", "Decided on", "date", True, "The day somebody chose the plant", example="2026-08-03"), F("product_id", "Product", "product", True, example="SKU-1"), F("destination_id", "City", "city", True, example="Delhi"),
                         F("plant_id", "Plant that made it", "plant", True, example="PLANT-1"), F("quantity", "Good units", "int", True, low=1, example="24000"), F("due_date", "Asked for by", "date", example="2026-08-20"), F("making_cost", "Real making cost (₹)", "number", low=0, needs="cost", help="For the whole order, from the books", example="612000"),
                         F("freight_cost", "Real freight (₹)", "number", low=0, needs="cost", example="48000"), F("ready_on", "Ready on", "date", example="2026-08-14"), F("delivered_on", "Delivered on", "date", example="2026-08-18")], ("reference",), "Past", True),
}


def kind(k: str) -> Kind:
    if k not in KINDS:
        raise ApiError(404, "unknown_kind", "There is no such set-up list.")
    return KINDS[k]


# ---------------- reading values ----------------
class Bad(ValueError):
    pass


class Names:
    """Codes and names <-> ids. Loaded once for a whole file."""

    def __init__(self, db: Session):
        low = lambda s: re.sub(r"\s+", " ", str(s)).strip().lower()
        self.low, self.by, self.say = low, {}, {}
        P = db.scalars(select(Plant)).all()
        self.plants = {p.id: p for p in P}
        self._put("plant", [(p.id, p.name, (p.code, p.name)) for p in P])
        self._put("product", [(p.id, p.name, (p.code, p.name)) for p in db.scalars(select(Product))])
        self._put("city", [(p.id, p.name, (p.name,)) for p in db.scalars(select(Destination))])
        L = db.scalars(select(ProductionLine)).all()
        self.lines = {x.id: x for x in L}
        both = lambda pid, x: tuple(f"{a} / {b}" for a in (self.plants[pid].code, self.plants[pid].name) for b in x)
        self._put("line", [(x.id, f"{self.plants[x.plant_id].code} / {x.code}", both(x.plant_id, (x.code, x.name))) for x in L if x.active])
        for x in L:
            self.say[("line", x.id)] = f"{self.plants[x.plant_id].code} / {x.code}"
        S = db.scalars(select(WorkShift)).all()
        self.shifts = {x.id: x for x in S}
        self._put("shift", [(x.id, f"{self.plants[x.plant_id].code} / {x.name}", both(x.plant_id, (x.name,))) for x in S if x.active])
        M = db.scalars(select(Material)).all()
        self.materials = {x.id: x for x in M}
        self._put("material", [(x.id, x.name, (x.code, x.name)) for x in M if x.active])
        self.recipes = {x.id: x for x in db.scalars(select(Recipe))}
        codes = {p.id: p.code for p in db.scalars(select(Product))}
        of = lambda r: codes.get(r.product_id) or (self.materials[r.material_id].code if r.material_id else "?")
        self._put("recipe", [(r.id, f"{of(r)} / {r.version}" + (f" ({self.plants[r.plant_id].code})" if r.plant_id else ""), (f"{of(r)} / {r.version}" + (f" ({self.plants[r.plant_id].code})" if r.plant_id else ""),)) for r in self.recipes.values() if r.active])

    def _put(self, what, rows):
        d = self.by.setdefault(what, {})
        for i, say, keys in rows:
            self.say[(what, i)] = say
            for k in keys:
                d.setdefault(self.low(k), i)

    def find(self, what, v):
        if isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit() and self.low(v) not in self.by[what]):
            if (what, int(v)) in self.say:
                return int(v)
        i = self.by[what].get(self.low(re.sub(r"\s*/\s*", " / ", str(v))))
        if i is None:
            raise Bad(f"This {what} is not on file. " + ("Add it under Plants and products first." if what in ("plant", "product") else "Add it under Prices and freight first." if what == "city" else f"Add it to the {'materials' if what == 'material' else what + 's'} first."))
        return i


REFS = ("city", "plant", "product", "line", "shift", "material", "recipe")


def number(v) -> float:
    if isinstance(v, bool):
        raise Bad("Enter a number.")
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        t = re.sub(r"[₹\s]|rs\.?", "", str(v), flags=re.I)
        if not re.fullmatch(r"[+-]?(\d{1,3}(,\d{2,3})+|\d+)(\.\d+)?|[+-]?\.\d+", t):
            raise Bad("Enter a number, for example 1250 or 1,250.5.")
        x = float(t.replace(",", ""))
    if not math.isfinite(x) or abs(x) > 1e12:
        raise Bad("This number is too large.")
    return x


def a_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    t = str(v).strip()
    for f in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(t, f).date()
            if 2000 <= d.year <= 2100:
                return d
        except ValueError:
            pass
    raise Bad("Enter a date as 2027-01-31 or 31/01/2027.")


def a_time(v) -> str:
    if hasattr(v, "strftime"):
        return v.strftime("%H:%M")
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})(?::\d{2})?\s*(am|pm)?", str(v).strip(), re.I)
    if m:
        h, mi = int(m[1]), int(m[2])
        if m[3] and 1 <= h <= 12:
            h = h % 12 + (12 if m[3].lower() == "pm" else 0)
        if h < 24 and mi < 60:
            return f"{h:02d}:{mi:02d}"
    raise Bad("Enter a time as 06:00.")


def read(f: F, v, n: Names):
    """One value, cleaned. Raises Bad with a sentence for the person."""
    if v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, float) and math.isnan(v)):
        if f.required:
            raise Bad("This field is required.")
        return f.default
    if f.type in REFS:
        return n.find(f.type, v)
    if f.type in ("number", "percent", "int"):
        x = number(str(v).rstrip("% ") if f.type == "percent" else v)
        if f.type == "int":
            if x != int(x):
                raise Bad("Enter a whole number.")
            x = int(x)
        if f.low is not None and x < f.low:
            raise Bad(f"Must be {'more than 0' if 0 < f.low < .01 else f'at least {f.low:g}'}.")
        if f.high is not None and x > f.high:
            raise Bad(f"Must be at most {f.high:g}.")
        return x
    if f.type == "date":
        return a_date(v)
    if f.type == "datetime":
        if isinstance(v, datetime):
            return v.replace(tzinfo=None)
        m = re.fullmatch(r"(\S+)[T ]+(\d{1,2}:\d{2}(?::\d{2})?)(?:\.\d+)?", str(v).strip())
        if not m:
            raise Bad("Enter a date and a time as 2027-01-31 08:00.")
        return datetime.combine(a_date(m[1]), datetime.strptime(a_time(m[2]), "%H:%M").time())
    if f.type == "time":
        return a_time(v)
    if f.type == "bool":
        t = str(v).strip().lower()
        if t in ("yes", "y", "true", "1", "1.0", "ja", "haan"):
            return True
        if t in ("no", "n", "false", "0", "0.0"):
            return False
        raise Bad("Enter yes or no.")
    if f.type == "choice":
        t = str(v).strip().lower()
        if t not in f.options:
            raise Bad(f"Choose one of: {', '.join(f.options)}.")
        return t
    if f.type == "unit":
        try:
            return units.clean(str(v))
        except units.UnitError as e:
            raise Bad(str(e)) from e
    if f.type == "days":
        got = {d for w in re.split(r"[\s,;/]+", str(v).strip()) for d in DAYS if w and d.lower() == w[:3].lower()}
        words = [w for w in re.split(r"[\s,;/]+", str(v).strip()) if w]
        if not got or any(w[:3].lower() not in [d.lower() for d in DAYS] for w in words):
            raise Bad("Enter days as Mon Tue Wed.")
        return " ".join(d for d in DAYS if d in got)
    if f.type == "breaks":
        out = []
        for part in re.split(r"[;,]", str(v)):
            if part.strip():
                ab = re.split(r"\s*[-–]\s*", part.strip())
                if len(ab) != 2:
                    raise Bad("Enter breaks as 10:00-10:30; 12:00-12:15.")
                a, b = a_time(ab[0]), a_time(ab[1])
                if a == b:
                    raise Bad("A break must last some minutes.")
                out.append(f"{a}-{b}")
        return "; ".join(out) or None
    t = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v).strip()
    col = 160
    if len(t) > col:
        raise Bad(f"At most {col} characters.")
    if t[:1] in "=@" or (t[:1] in "+-" and not re.fullmatch(r"[+-]?[\d.,]*", t)):
        raise Bad("Text may not start with = + - or @.")        # would run as a formula when the list is opened in Excel
    return t


def whole(k: str, x: dict, n: Names, db: Session) -> dict:
    """Checks across the fields of one record. {field: sentence}."""
    e, later = {}, lambda a, b: x.get(a) and x.get(b) and x[b] < x[a]
    if later("valid_from", "valid_to"):
        e["valid_to"] = "Ends before it starts."
    if k == "calendar":
        x["date_to"] = x.get("date_to") or x.get("date_from")
        if later("date_from", "date_to"):
            e["date_to"] = "Ends before it starts."
        if bool(x.get("start")) != bool(x.get("end")):
            e["end"] = "Give both times, or none for the whole day."
        if x.get("kind") == "open" and x.get("start"):
            e["start"] = "An extra working day uses the hours of the shifts, so leave the times empty."
    if k == "stops" and x.get("starts_at") and x.get("ends_at") and x["ends_at"] <= x["starts_at"]:
        e["ends_at"] = "Ends before it starts."
    if k == "shifts":
        if x.get("start") and x.get("start") == x.get("end"):
            e["end"] = "Starts and ends at the same time. For work around the clock, enter two or three shifts."
        if x.get("line_id") and x.get("plant_id") and n.lines[x["line_id"]].plant_id != x["plant_id"]:
            e["line_id"] = "This line belongs to another plant."
        if x.get("breaks") and x.get("start") and x.get("end") and "end" not in e:
            from .planner import cut, span
            d = date(2026, 1, 5)
            a, b = span(d, x["start"], x["end"])
            for br in x["breaks"].split(";"):
                p, q = span(d, *(t.strip() for t in br.split("-")))
                if p < a:
                    p, q = p + timedelta(days=1), q + timedelta(days=1)
                if p < a or q > b:
                    e["breaks"] = "A break lies outside the shift."
            if "breaks" not in e and not cut([(a, b)], [span(d, *(t.strip() for t in br.split("-"))) for br in x["breaks"].split(";")]):
                e["breaks"] = "The breaks take up the whole shift."
    if k == "past-orders":
        if x.get("decided_on") and x["decided_on"] >= bizcal.today():
            e["decided_on"] = "This is not in the past."
        for a in ("due_date", "ready_on", "delivered_on"):
            if later("decided_on", a):
                e[a] = "Lies before the decision."
        if x.get("plant_id") and x.get("product_id") and not e and x["quantity"] > 1e9:
            e["quantity"] = "This number is too large."
    if k == "people":
        if x.get("shift_id") and x.get("plant_id") and n.shifts[x["shift_id"]].plant_id != x["plant_id"]:
            e["shift_id"] = "This shift belongs to another plant."
        if (x.get("absent") or 0) > (x.get("people") or 0):
            e["absent"] = "More people are away than there are."
    if k == "changeovers" and x.get("from_product_id") and x.get("from_product_id") == x.get("to_product_id"):
        e["to_product_id"] = "From and to are the same product."
    if k == "stock":
        if x.get("counted_on") and x["counted_on"] > bizcal.today():
            e["counted_on"] = "The count lies in the future."
        if later("counted_on", "expires_on"):
            pass                                            # stock that has expired is real stock. It is just never used
    if k == "recipes" and bool(x.get("product_id")) == bool(x.get("material_id")):
        e["product_id"] = "Give a product or an intermediate product, not both."
    if k == "recipes" and x.get("status") == "approved" and not e:
        t = _twin(db, KINDS[k], x, None)
        if t is None or not db.scalar(select(RecipeItem.id).where(RecipeItem.recipe_id == t.id, RecipeItem.active.is_(True)).limit(1)):
            e["status"] = "Save it as draft, add its materials, and then approve it. An empty recipe cannot be approved."
    if k == "recipe-items" and x.get("recipe_id") and x.get("material_id"):
        r, m = n.recipes[x["recipe_id"]], n.materials[x["material_id"]]
        if r.status == "approved":
            e["recipe_id"] = "This recipe is approved, so it cannot be changed. Make a new version."
        if r.material_id == m.id:
            e["material_id"] = "A material cannot contain itself."
        if x.get("substitute_id") == m.id:
            e["substitute_id"] = "The substitute is the same material."
        try:
            if x.get("unit"):
                units.convert(1, x["unit"], m.unit)
        except units.UnitError as u:
            e["unit"] = str(u)
    if k == "line-products" and x.get("line_id") and x.get("product_id"):
        ok = db.scalar(select(PlantProduct.id).where(PlantProduct.plant_id == n.lines[x["line_id"]].plant_id, PlantProduct.product_id == x["product_id"], PlantProduct.is_compatible.is_(True)))
        if not ok:
            e["product_id"] = "This plant is not allowed to make this product. Change that under Plants and products first."
    return e


def parse(k: str, raw: dict, n: Names, db: Session, base: dict | None = None) -> tuple[dict, dict]:
    """(clean values, {field: what is wrong})."""
    K, x, e = kind(k), {}, {}
    for f in K.fields:
        if f.name not in raw and base is not None:
            x[f.name] = base[f.name]
            continue
        try:
            x[f.name] = read(f, raw.get(f.name), n)
        except Bad as b:
            e[f.name] = str(b)
    if not e:
        e = whole(k, x, n, db)
    return x, e


# ---------------- records ----------------
def _scope(K: Kind, q, ds: int | None):
    return q.where(K.model.dataset_id == ds) if K.dataset else q


def _twin(db: Session, K: Kind, x: dict, ds: int | None):
    if not K.unique:
        return None
    q = _scope(K, select(K.model), ds)
    for c in K.unique:
        col, v = getattr(K.model, c), x.get(c)
        q = q.where(col.is_(None) if v is None else col == v)
    return db.scalar(q.order_by(K.model.active.desc()))


def plain(v):
    return v.isoformat(sep=" ", timespec="minutes") if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) else v


def values(K: Kind, r) -> dict:
    return {f.name: getattr(r, f.name) for f in K.fields}


def plant_of(r, n: Names) -> int | None:
    if getattr(r, "plant_id", None):
        return r.plant_id
    return n.lines[r.line_id].plant_id if getattr(r, "line_id", None) else None


def view(K: Kind, r, n: Names, data: frozenset | None = None) -> dict:
    out = {"id": r.id, "active": r.active, "is_demo": r.is_demo, "updated_at": r.updated_at.isoformat() if r.updated_at else None, "updated_by": r.updated_by, "plant_id": plant_of(r, n), "say": {}}
    for f in K.fields:
        v = getattr(r, f.name)
        if f.needs and data is not None and f.needs not in data:
            v = None; out.setdefault("hidden", []).append(f.name)
        out[f.name] = plain(v)
        if f.type in REFS and v is not None:
            out["say"][f.name] = n.say.get((f.type, v), "?")
    if K.model is Recipe:
        out["items"] = None
    return out


def rows(db: Session, k: str, ds: int | None, plants: tuple | None = None, plant_id: int | None = None, data: frozenset | None = None, off: bool = False) -> list[dict]:
    K, n = kind(k), Names(db)
    q = _scope(K, select(K.model), ds).order_by(K.model.id)
    out = [view(K, r, n, data) for r in db.scalars(q if off else q.where(K.model.active.is_(True)))]
    if plants is not None:
        out = [r for r in out if r["plant_id"] is None or r["plant_id"] in plants]
    return [r for r in out if plant_id is None or r["plant_id"] in (None, plant_id)]


def _log(db, action, k, r, before, after, actor):
    db.add(AuditLog(action=action, detail={"list": k, "id": r.id, "before": before and {a: plain(b) for a, b in before.items()}, "after": after and {a: plain(b) for a, b in after.items()}}, actor=actor))


def tell(db: Session, actor: str, ds: int | None = None):
    """The promise check runs after a change. Several changes in a row wait for one check."""
    import uuid

    from ..models import AutomationEvent
    from . import analytics as an, automation as au
    for i in [ds] if ds else [an.resolve_dataset(db, None).id]:
        if not db.scalar(select(AutomationEvent.id).where(AutomationEvent.type == "setup.changed", AutomationEvent.dataset_id == i, AutomationEvent.processed_at.is_(None)).limit(1)):
            au.emit(db, "setup.changed", f"setup:{uuid.uuid4().hex}", i, {}, actor)


def _fail(e: dict, K: Kind):
    lab = {f.name: f.label for f in K.fields}
    raise ApiError(422, "check_fields", " ".join(f"{lab[a]}: {b}" for a, b in e.items()), {"fields": e})


def save(db: Session, k: str, raw: dict, actor: str, ds: int | None, rid: int | None = None, n: Names | None = None, demo: bool = False, commit: bool = True, may: tuple | None = None):
    K, n = kind(k), n or Names(db)
    if unknown := set(raw) - {f.name for f in K.fields}:
        raise ApiError(422, "unknown_field", f"Unknown field: {sorted(unknown)[0]}.")
    r = db.get(K.model, rid) if rid else None
    if rid and (r is None or (K.dataset and r.dataset_id != ds)):
        raise ApiError(404, "not_found", "This record does not exist.")
    before = values(K, r) if r else None
    _frozen(k, r, raw, n)
    x, e = parse(k, raw, n, db, before)
    if e:
        _fail(e, K)
    twin = _twin(db, K, x, ds)
    if twin and twin is not r:
        if twin.active:
            raise ApiError(409, "duplicate", "There is already a record like this. Change that one.", {"id": twin.id})
        if r is None:
            r, before = twin, None                         # it was switched off before: switch it on again with the new values
    if r is None:
        r = K.model(**({"dataset_id": ds} if K.dataset else {}), is_demo=demo); db.add(r)
    for a, b in x.items():
        setattr(r, a, b)
    r.active, r.updated_by = True, actor
    db.flush()
    _log(db, "setup_changed" if before else "setup_added", k, r, before, x, actor)
    if k != "past-orders":
        tell(db, actor, ds)
    if commit:
        db.commit()
    return r


def _frozen(k: str, r, raw: dict, n: Names):
    if k == "recipes" and r is not None and r.status in ("approved", "ended"):
        old = values(KINDS[k], r)
        ch = {a for a, b in raw.items() if a in old and str(plain(old[a]) if old[a] is not None else "") != str(plain(b) if b is not None else "")}
        if ch - {"status", "valid_to"} or (r.status == "ended" and ch):
            raise ApiError(409, "recipe_fixed", "An approved recipe is not changed, so that old plans can still be explained. End it, and make a new version.")
        if raw.get("status") == "draft":
            raise ApiError(409, "recipe_fixed", "An approved recipe cannot go back to draft. End it, and make a new version.")
    if k == "recipe-items" and r is not None and n.recipes[r.recipe_id].status != "draft":
        raise ApiError(409, "recipe_fixed", "This recipe is approved, so it cannot be changed. Make a new version.")


def switch_off(db: Session, k: str, rid: int, actor: str, ds: int | None):
    K, n = kind(k), Names(db)
    r = db.get(K.model, rid)
    if r is None or not r.active or (K.dataset and r.dataset_id != ds):
        raise ApiError(404, "not_found", "This record does not exist.")
    if k == "recipe-items":
        _frozen(k, r, {}, n)
    if k in USED_BY:
        for m, col, what in USED_BY[k]:
            if db.scalar(select(m.id).where(getattr(m, col) == rid, m.active.is_(True)).limit(1)):
                raise ApiError(409, "in_use", f"This is still used in {what}. Remove it there first.")
    before = values(K, r)
    r.active, r.updated_by = False, actor
    _log(db, "setup_switched_off", k, r, before, None, actor)
    tell(db, actor, ds)
    db.commit()


USED_BY = {"lines": [(LineProduct, "line_id", "“Products per line”"), (WorkShift, "line_id", "“Shifts”")], "shifts": [(StaffGroup, "shift_id", "“People per shift”")],
           "materials": [(RecipeItem, "material_id", "“Recipe lines”"), (MaterialLot, "material_id", "“Material stock”"), (Recipe, "material_id", "“Recipes”")]}


# ---------------- files ----------------
def _csv_safe(v):
    t = "" if v is None else str(v)
    return "'" + t if t[:1] in "=+-@" and not re.fullmatch(r"[+-]?[\d.,]+", t) else t


def template(k: str, xlsx: bool = False) -> bytes:
    K = kind(k)
    head, ex = [f.label + (" *" if f.required else "") for f in K.fields], [f.example for f in K.fields]
    if not xlsx:
        s = io.StringIO(); w = csv.writer(s); w.writerow(head); w.writerow(ex)
        return ("\ufeff" + s.getvalue()).encode()
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook(); a = wb.active; a.title = "Data"; a.append(head); a.append(ex)
    for cell in a[1]:
        cell.font = Font(bold=True); a.column_dimensions[cell.column_letter].width = max(14, len(str(cell.value)) + 3)
    b = wb.create_sheet("How to fill in"); b.append(["Column", "Required", "What to enter", "Example"])
    for f in K.fields:
        b.append([f.label, "yes" if f.required else "no", f.help or {"choice": "One of: " + ", ".join(f.options)}.get(f.type, ""), f.example])
    b.append([]); b.append(["The second row of the first sheet is an example. Delete it before you import."])
    for c_, w_ in zip("ABCD", (28, 10, 70, 26)):
        b.column_dimensions[c_].width = w_
    out = io.BytesIO(); wb.save(out)
    return out.getvalue()


def _table(name: str, data: bytes) -> tuple[list[str], list[list]]:
    if len(data) > MAX_BYTES:
        raise ApiError(413, "too_large", "The file is larger than 5 MB.")
    if name.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        from .ingestion import safe_zip
        if zipfile.is_zipfile(io.BytesIO(data)):          # anything else is answered as unreadable below
            safe_zip(data)
        try:
            ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
            t = [list(r) for r in ws.iter_rows(values_only=True, max_row=MAX_ROWS + 2)]
        except Exception as e:  # noqa: BLE001
            raise ApiError(422, "unreadable", "This Excel file cannot be opened. Save it again as .xlsx or .csv.") from e
    elif name.lower().endswith(".csv"):
        for enc in ("utf-8-sig", "cp1252"):
            try:
                s = data.decode(enc); break
            except UnicodeDecodeError:
                continue
        else:
            raise ApiError(422, "unreadable", "This file is not readable text. Save it as CSV (UTF-8).")
        first = s.split("\n", 1)[0]
        t = [r for _, r in zip(range(MAX_ROWS + 2), csv.reader(io.StringIO(s), delimiter=max(",;\t", key=first.count)))]
    else:
        raise ApiError(422, "file_type", "Use a .csv or .xlsx file.")
    if not t or not any(t[0]):
        raise ApiError(422, "empty", "The file has no column names in its first row.")
    if len(t) > MAX_ROWS + 1:
        raise ApiError(422, "too_long", f"The file has more than {MAX_ROWS:,} rows. Split it up.")
    return [str(c or "") for c in t[0]], t[1:]


def check_file(db: Session, k: str, name: str, data: bytes, ds: int | None) -> dict:
    """What an import would do, without doing it."""
    K, n = kind(k), Names(db)
    head, body = _table(name, data)
    norm = lambda s: re.sub(r"[^a-z0-9%₹]+", " ", s.lower()).strip()
    want = {norm(f.label): f for f in K.fields} | {norm(f.name): f for f in K.fields} | {norm(f.name.removesuffix("_id")): f for f in K.fields}
    cols, unknown = {}, []
    for i, h in enumerate(head):
        f = want.get(norm(h))
        if f and f.name not in cols:
            cols[f.name] = i
        elif h.strip():
            unknown.append(h.strip()[:60])
    if miss := [f.label for f in K.fields if f.required and f.name not in cols]:
        raise ApiError(422, "missing_columns", f"The file has no column for: {', '.join(miss)}. Start from the template.", {"missing": miss, "unknown": unknown})
    out, errors, seen, tally = [], [], {}, {"new": 0, "changed": 0, "same": 0}
    example = [f.example for f in K.fields]
    for i, row in enumerate(body, 2):
        cell = lambda j: row[j] if j < len(row) else None
        if not any(str(v).strip() for v in row if v is not None):
            continue
        raw = {f: cell(j) for f, j in cols.items()}
        if i == 2 and [str(raw.get(f.name) or "") for f in K.fields] == example:
            continue                                       # the example row of the template
        x, e = parse(k, raw, n, db)
        if not e:
            key = tuple(x.get(c) for c in K.unique)
            if K.unique and key in seen:
                e = {K.unique[0]: f"The same record as in row {seen[key]}."}
            seen[key] = i
        if e:
            lab = {f.name: f.label for f in K.fields}
            errors += [{"row": i, "column": lab[a], "text": b} for a, b in e.items()]
            continue
        twin = _twin(db, K, x, ds)
        if twin is not None and k == "recipes" and twin.active and twin.status != "draft" and any(plain(v) != plain(getattr(twin, a)) for a, v in x.items() if a not in ("valid_to",)):
            errors.append({"row": i, "column": "Version", "text": "This version is approved and cannot be changed. Use a new version."}); continue
        what = "new" if twin is None or not twin.active else "same" if all(plain(getattr(twin, a)) == plain(b) for a, b in x.items()) else "changed"
        tally[what] += 1
        out.append((i, what, x, twin.id if twin is not None else None))
    show = [{"row": i, "what": w, "values": {f.label: (n.say.get((f.type, x[f.name]), "") if f.type in REFS and x[f.name] is not None else plain(x[f.name])) for f in K.fields}} for i, w, x, _ in out[:50]]
    return {"kind": k, "title": K.title, "rows": len(out) + len({e["row"] for e in errors}), "ready": len(out), **tally, "errors": errors[:200], "error_count": len(errors), "ignored_columns": unknown, "preview": show, "_rows": out}


def import_file(db: Session, k: str, name: str, data: bytes, ds: int | None, actor: str) -> dict:
    K, c = kind(k), check_file(db, k, name, data, ds)
    if c["error_count"]:
        raise ApiError(422, "has_errors", f"{c['error_count']} values need to be corrected first. Nothing was imported.", {"errors": c["errors"]})
    if not c["ready"]:
        raise ApiError(422, "empty", "The file has no rows to import.")
    try:
        for _, what, x, rid in c.pop("_rows"):
            if what == "same":
                continue
            r = db.get(K.model, rid) if rid else K.model(**({"dataset_id": ds} if K.dataset else {}))
            before = values(K, r) if rid else None
            for a, b in x.items():
                setattr(r, a, b)
            r.active, r.updated_by = True, actor
            db.add(r); db.flush()
            _log(db, "setup_changed" if before else "setup_added", k, r, before, x, actor)
        db.add(AuditLog(action="setup_imported", detail={"list": k, "file": re.sub(r"[^\w. -]", "", name)[:80], "new": c["new"], "changed": c["changed"], "same": c["same"]}, actor=actor))
        tell(db, actor, ds)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {x: c[x] for x in ("kind", "title", "new", "changed", "same")}


def history(db: Session, limit: int = 100, data: frozenset | None = None) -> list[dict]:
    """data: what the person may see. Costs in old and new values are left out for others."""
    hide = {k: {f.name for f in K.fields if f.needs and data is not None and f.needs not in data} for k, K in KINDS.items()}
    cut = lambda k, x: x and {a: "hidden" if a in hide.get(k, ()) and b is not None else b for a, b in x.items()}
    q = select(AuditLog).where(AuditLog.action.like("setup_%")).order_by(AuditLog.id.desc()).limit(limit)
    return [{"id": a.id, "at": a.ts.isoformat(), "by": a.actor, "action": a.action, **(a.detail or {}), **({k: cut(a.detail.get("list"), a.detail.get(k)) for k in ("before", "after")} if (a.detail or {}).get("list") in KINDS and "after" in a.detail else {}), "title": KINDS[a.detail["list"]].title if (a.detail or {}).get("list") in KINDS else None} for a in db.scalars(q)]


# ---------------- rules ----------------
def set_rules(db: Session, actor: str, minimum: str | None = None, changeover: float | None = None, clear_changeover: bool = False) -> dict:
    from . import feasible
    old = rules(db)
    if minimum is not None:
        if minimum not in ("partial", "conditional", "verified"):
            raise ApiError(422, "bad_level", "Choose partial, conditional or verified.")
        _set(db, feasible.KEY, {"level": minimum})
    if clear_changeover:
        _set(db, "changeover_default", {"minutes": None})
    elif changeover is not None:
        _set(db, "changeover_default", {"minutes": changeover})
    db.add(AuditLog(action="setup_rules", detail={"before": old, "after": rules(db)}, actor=actor)); db.commit()
    return rules(db)


def _set(db, key, val):
    r = db.get(Setting, key)
    if r:
        r.value = val
    else:
        db.add(Setting(key=key, value=val))
    db.flush()


def rules(db: Session) -> dict:
    from . import feasible
    r = db.get(Setting, "changeover_default")
    return {"minimum": feasible.minimum(db), "changeover_minutes": (r.value or {}).get("minutes") if r else None}


def describe() -> list[dict]:
    """The fields of every list, for the forms and for docs/DATA_REQUIREMENTS.md."""
    return [{"key": k, "title": K.title, "text": K.text, "group": K.group, "fields": [{"name": f.name, "label": f.label, "type": f.type, "required": f.required, "help": f.help, "options": list(f.options), "default": f.default, "needs": f.needs} for f in K.fields]} for k, K in KINDS.items()]
