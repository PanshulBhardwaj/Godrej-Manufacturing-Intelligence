"""Business data beyond production: sales, stock, purchases and environmental readings. One importer, driven by a table of fields.

Uses the file reader, number/date parser and name matching of ingestion.py. Rules for every kind:
* a safe formatting change (₹ signs, commas, spaces, day-first dates) is made and written down with the original value;
* anything that changes meaning (a unit conversion, a very unusual value) needs a person to agree first;
* rows with impossible values are refused, never repaired.
Every import is a version that can be undone.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import or_, delete, func, select, update
from sqlalchemy.orm import Session

from ..models import (AuditLog, DataCorrection, DatasetVersion, EnvironmentRecord, ImportMapping, Plant, Product, PurchaseRecord, ProductionRecord, SalesRecord, StockRecord,
                      UploadBatch, WorkforceRecord)
from . import analytics as an
from . import automation as au
from . import eventdata as ev
from . import ingestion as ing
from .analytics import ApiError

T, N, X = "date", "num", "text"


def _f(label, type_, req, *syn, unit=None):
    return dict(label=label, type=type_, required=req, syn=[label.lower(), *syn], unit=unit)


KINDS: dict[str, dict] = {
    "sales": dict(label="Sales", what="What customers bought, by day or week and product. Needed for demand forecasts.", model=SalesRecord, key=("date", "product_id", "region"), event="sales.imported", total="units", data="profit", fields={
        "date": _f("Date", T, True, "invoice date", "sale date", "week", "month", "order date"), "product": _f("Product", X, True, "sku", "item", "product name", "material description"),
        "region": _f("Region", X, False, "city", "state", "market", "destination", "zone"), "units": _f("Units sold", N, True, "quantity", "qty", "sales qty", "units", "volume", unit="count"), "revenue": _f("Revenue", N, False, "sales value", "net sales", "amount", "value", unit="money")}),
    "stock": dict(label="Stock", what="Counted stock of products and raw materials.", model=StockRecord, key=("date", "plant_id", "item"), event="stock.imported", total="units", data="operations", fields={
        "date": _f("Date", T, True, "count date", "as on", "stock date", "snapshot date"), "plant": _f("Plant", X, False, "location", "warehouse", "site", "factory"), "item": _f("Item", X, True, "product", "material", "sku", "raw material", "item name"),
        "units": _f("Units in stock", N, True, "closing stock", "quantity", "on hand", "stock", "qty", unit="count"), "unit_value": _f("Value per unit", N, False, "unit cost", "rate", "cost per unit", unit="money")}),
    "purchases": dict(label="Purchases", what="Purchase orders and receipts, by supplier and material.", model=PurchaseRecord, key=("order_date", "supplier", "material", "quantity"), event="purchases.imported", total="quantity", data="cost", fields={
        "order_date": _f("Order date", T, True, "po date", "purchase date"), "promised_date": _f("Promised date", T, False, "due date", "expected date", "delivery date"), "received_date": _f("Received date", T, False, "grn date", "receipt date", "actual delivery"),
        "supplier": _f("Supplier", X, True, "vendor", "supplier name", "vendor name"), "material": _f("Material", X, True, "raw material", "item", "description"), "quantity": _f("Quantity", N, True, "qty", "ordered qty", "order quantity", unit="count"),
        "unit_price": _f("Price per unit", N, False, "rate", "unit price", "price", unit="money"), "rejected_quantity": _f("Rejected quantity", N, False, "rejected", "rejected qty", "defective qty", unit="count")}),
    "environment": dict(label="Energy, water and waste", what="Measured readings per plant, by day or month. Needed for sustainability.", model=EnvironmentRecord, key=("date", "plant_id"), event="environment.imported", total="electricity_kwh", data="operations", fields={
        "date": _f("Date", T, True, "month", "reading date", "period"), "plant": _f("Plant", X, True, "site", "factory", "location"),
        "electricity_kwh": _f("Electricity (kWh)", N, False, "electricity", "power consumption", "units consumed", "energy kwh", unit="kwh"), "renewable_kwh": _f("Renewable electricity (kWh)", N, False, "solar", "renewable", "green power", "solar kwh", unit="kwh"),
        "diesel_l": _f("Diesel (litres)", N, False, "diesel", "hsd", unit="litre"), "gas_m3": _f("Natural gas (m³)", N, False, "natural gas", "png", "gas scm", unit="m3"), "coal_kg": _f("Coal (kg)", N, False, "coal", unit="kg"),
        "water_m3": _f("Water used (m³)", N, False, "water", "water consumption", "water withdrawal", unit="m3"), "water_recycled_m3": _f("Water recycled (m³)", N, False, "recycled water", "water reused", unit="m3"),
        "waste_kg": _f("Waste (kg)", N, False, "waste", "waste generated", "solid waste", unit="kg"), "waste_recycled_kg": _f("Waste recycled (kg)", N, False, "recycled waste", "waste recycled", unit="kg")}),
    "workforce": dict(label="Manpower cost", what="Monthly totals per plant, department and employee category. No names or employee numbers.", model=WorkforceRecord, key=("date", "plant_id", "department", "category"), event="workforce.imported", total="headcount", data="workforce", fields={
        "date": _f("Month", T, True, "reporting period", "period", "date", "payroll month"), "plant": _f("Plant", X, True, "site", "factory", "plant id", "plant location", "unit"), "state": _f("State", X, False, "province"),
        "department": _f("Department", X, True, "dept", "function", "cost centre", "section"), "category": _f("Employee category", X, True, "employee type", "employment type", "worker category", "category", "type of employee"),
        "headcount": _f("People", N, False, "workforce count", "headcount", "number of employees", "manpower", "strength", unit="count"), "hours": _f("Hours worked", N, False, "labour hours", "man hours", "total hours"), "overtime_hours": _f("Overtime hours", N, False, "ot hours"),
        "wages": _f("Base wages", N, False, "base wage expenditure", "basic", "wages", "basic pay", "salary", unit="money"), "allowances": _f("Allowances", N, False, "hra and allowances", "da", unit="money"), "overtime_cost": _f("Overtime cost", N, False, "overtime expenditure", "ot cost", "overtime amount", "ot wages", unit="money"),
        "bonus": _f("Bonus and incentives", N, False, "bonus", "incentives", unit="money"), "employer_contributions": _f("Employer contributions", N, False, "pf and esi", "statutory contributions", "employer pf", unit="money"), "benefits": _f("Benefits", N, False, "welfare", "medical and canteen", unit="money"),
        "contract_invoices": _f("Contract labour invoices", N, False, "contract labour expenditure", "contractor invoices", "contract cost", unit="money"), "training": _f("Training", N, False, "training cost", "training expenditure", unit="money"), "other": _f("Other manpower cost", N, False, "other cost", "miscellaneous", unit="money"),
        "payroll_total": _f("Reported total (for checking)", N, False, "total payroll", "gross total", "total manpower cost", "total cost", unit="money")}),
}
KINDS |= ev.KINDS                                    # stoppages, order deliveries and inspections: same importer, their own checks
MODELS = {**{k: v["model"] for k, v in KINDS.items()}, "production": ProductionRecord}
# a unit named in the column heading: (pattern, factor to our unit, words)
UNITS = {"kwh": [(r"\bmwh\b", 1000, "MWh to kWh"), (r"\bgj\b", 277.7778, "GJ to kWh"), (r"\blakh units\b", 1e5, "lakh units to kWh")], "litre": [(r"\bkl\b|kilolit", 1000, "kilolitres to litres")], "m3": [(r"\blit(re|er)s?\b|\bltrs?\b", 0.001, "litres to m³"), (r"\bml\b|megalit", 1000, "megalitres to m³")],
         "kg": [(r"\btonnes?\b|\btons?\b|\bmt\b", 1000, "tonnes to kg"), (r"\bquintals?\b", 100, "quintals to kg")], "money": [(r"\blakhs?\b|\blacs?\b", 1e5, "lakh to rupees"), (r"\bcrores?\b|\bcr\b", 1e7, "crore to rupees"), (r"['’]?000s?\b|\bthousands?\b", 1000, "thousands to rupees")],
         "count": [(r"['’]000s?\b|\bthousands?\b", 1000, "thousands to units"), (r"\blakhs?\b", 1e5, "lakh to units"), (r"\bdozens?\b", 12, "dozens to units")]}
PARTS = [("overtime_hours", "hours"), ("renewable_kwh", "electricity_kwh"), ("waste_recycled_kg", "waste_kg"), ("rejected_quantity", "quantity")]      # a part cannot be larger than its whole


# A manpower file must hold group totals. These headings mean it is about single people.
PERSONAL = re.compile(r"\b(emp(loyee)?|worker|staff)[ _.-]?(name|id|code|no|number)\b|\bname of (the )?(emp|worker|person|staff)|\b(first|last|full|sur)[ _]?name\b|^\s*names?\s*$|\baa?dh?aa?r\b|\bpan( no| number)?\b|\buan\b|\b(pf|esic?) ?(no|number|ip)\b|\bbank\b|\baccount (no|number)\b|\bifsc\b|\bmobile\b|\bphone\b|\be-?mail\b|\bdate of birth\b|\bdob\b", re.I)
CATEGORY = [(r"contract|third.?party|agency|\bcl\b|outsourc", "Contract"), (r"perman|regular|on.?roll|company|confirmed", "Permanent"), (r"apprentic|trainee|intern", "Apprentice"), (r"casual|temporar|daily|season", "Temporary")]


def months(s: pd.Series) -> pd.Series:
    """2026-10 and 10/2026 mean a whole month. Only manpower uses this: everywhere else a day is needed."""
    def full(v):
        t = str(v).strip()
        if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})", t):
            return f"{m[1]}-{int(m[2]):02d}-01"
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{4})", t)
        return f"{m[2]}-{int(m[1]):02d}-01" if m else v
    return s.map(full) if s.dtype == object or str(s.dtype).startswith("str") else s


def personal_columns(df: pd.DataFrame) -> list[str]:
    return [str(c) for c in df.columns if PERSONAL.search(re.sub(r"[_]+", " ", str(c)))]


def fields_of(db: Session, kind: str) -> dict:
    """The fields of a kind. Manpower also has the cost categories the company added in its settings."""
    f = kind_or_404(kind)["fields"]
    if kind != "workforce":
        return f
    from . import manpower
    return {**f, **{c["key"]: _f(c["label"], N, False, unit="money") for c in manpower.setup(db)["custom"]}}


def kind_or_404(kind: str) -> dict:
    if kind not in KINDS:
        raise ApiError(404, "unknown_kind", "Unknown kind of data.")
    return KINDS[kind]


def suggest(kind: str, df: pd.DataFrame, fields: dict | None = None, seen: dict | None = None) -> dict:
    """`seen` keeps what was found out about a column, so trying several kinds of data on one file stays quick."""
    c, out, used, seen = [], {}, set(), {} if seen is None else seen

    def share(col, what, v):
        if (col, what) not in seen:
            seen[(col, what)] = ev.parse_times(v).notna().mean() if what == "time" else ing.parse_dates(v).notna().mean() if what == T else ing.parse_numbers(v, loose=True)[0].notna().mean()
        return seen[(col, what)]
    for f, m in (fields or kind_or_404(kind)["fields"]).items():
        for col in df.columns:
            s = ing._name_score(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(col)), [re.sub(r"\([^)]*\)", "", x) for x in m["syn"]])
            if str(col).strip().lower() in [x.lower() for x in m["syn"]] or f == "hours" and str(col).strip().lower() in ("hours", "hrs"):      # the exact words, also when they look like a unit
                s = 1.0
            if s < 0.5:
                continue
            v = df[col].dropna().astype(str); v = v[v.str.strip() != ""].head(200)          # an empty cell says nothing about the column
            if not len(v):
                if kind in ev.KINDS and s == 1.0:                # the right heading over an empty column: the reasons were asked for and not given
                    c.append((1.0, f, col))
                continue
            ok = (ing.parse_dates(months(v)).notna().mean() if kind == "workforce" else share(col, m["type"], v)) if m["type"] in (T, "time") else share(col, N, v) if m["type"] == N else 1.0 if m["type"] == "yesno" or f == "ref" else 1 - 0.6 * share(col, N, v)
            if s * (1 if ok >= 0.7 else 0.4) >= 0.5:
                c.append((s * (1 if ok >= 0.7 else 0.4), f, col))
    for s, f, col in sorted(c, key=lambda x: -x[0]):
        if f not in out and col not in used:
            out[f] = {"column": col, "confidence": round(float(s), 2), "level": "high" if s >= 0.85 else "review"}; used.add(col)
    return out


def apply_edits(df: pd.DataFrame, mapping: dict, edits: list[dict] | None) -> tuple[pd.DataFrame, list[dict]]:
    """Values a person corrected on the screen. The file itself is never changed; each correction is written down with the original."""
    if not edits:
        return df, []
    df, notes = df.copy(), []
    for e in edits:
        i, f = int(e["row"]) - 2, e["field"]
        if f not in mapping or i not in df.index:
            raise ApiError(422, "bad_edit", "A correction refers to a row or column that is not in this file.")
        old = df.at[i, mapping[f]]
        df.at[i, mapping[f]] = str(e.get("value") or "")[:1000]
        notes.append({"row": int(e["row"]), "field": f, "original": None if old is None or old is pd.NaT or old != old else str(old)[:200], "corrected": str(e.get("value") or "")[:200], "rule": "corrected by a person"})
    return df, notes


class _Ticked(dict):
    """Answers for cleaning.Asks: a point a person has ticked is a yes, everything else a no."""
    def __init__(self, ticked):
        super().__init__({k: "yes" for k in ticked})

    def get(self, k, default=None):
        return "yes" if k in self else "no"

    def __bool__(self):
        return True


def offers(db: Session, kind: str, df: pd.DataFrame, mapping: dict, approved: list[str]) -> tuple[pd.DataFrame, dict, list[dict], list[str]]:
    """Repairs a person may accept: names copied down into merged cells, misspelt names, an ID for a list without one. Nothing is done unless it is ticked."""
    from . import cleaning as cl
    q, info, df, mapping = cl.Asks(_Ticked(approved)), list(df.attrs.get("notes", [])), df.copy(), dict(mapping)
    for f in (f for f in ("start_at", "date", "order_date", "promised_on", "inspected_at", "created_on") if mapping.get(f) in df.columns):
        order = ing.date_order(df[mapping[f]])
        if order == "month":
            info.append(f"'{mapping[f]}' is written month first (07/14/2026 is 14 July). It was read that way.")
        elif order == "mixed":
            info.append(f"'{mapping[f]}' mixes day first and month first. Dates that can be read both ways were read day first, so please check them.")
    use = [f for f in ("plant", "product") if f in mapping and mapping[f] in df]
    if use and len(df):
        std = pd.DataFrame({"_row": df.index + 2, **{f: df[mapping[f]] for f in use}, **{f"_{i}": df[c] for i, c in enumerate(x for f, x in mapping.items() if f not in use and x in df)}}, index=df.index)
        std = cl.fill_down(std, q, info)
        for f in use:
            look = ing._plant_lookup(db) if f == "plant" else ing._product_lookup(db)
            label = {p.id: p.name for p in db.scalars(select(Plant if f == "plant" else Product))}
            key = std[f].map(lambda v: "" if ing.is_blank(v) else ing._norm(v))
            new = cl.names(std, f, key, look, label, False, q)
            hit = new != key
            std.loc[hit, f] = [label[look[k]] for k in new[hit]]
            df[mapping[f]] = std[f]
    if kind in ev.KINDS and "ref" not in mapping:
        what = {"downtime": "stop", "deliveries": "order", "inspections": "inspection"}[kind]
        if q.ask("make_ids", "ref", f"This file has no number for each {what}. The app can make one from the contents of the row. The same row then always gets the same number, so loading the file twice does not count anything twice.", "Make the numbers", "Do not import", must=True, count=len(df)):
            used = [c for c in mapping.values() if c in df]
            df["(made by the app)"] = ["AUTO-" + hashlib.sha1("|".join("" if ing.is_blank(v) else ing._norm(v) for v in r).encode()).hexdigest()[:12] for r in df[used].to_numpy(dtype=object).tolist()]
            mapping["ref"] = "(made by the app)"
    out = [{"id": a["id"], "field": a["field"], "what": a["what"], "why": a["yes"] + ".", "optional": a["id"] != "make_ids", "count": a["count"]} for a in q.items]
    return df, mapping, out, info


def check(db: Session, kind: str, df: pd.DataFrame, mapping: dict, dataset_id: int, edits: list[dict] | None = None, approved: list[str] | None = None) -> dict:
    """Read and test the whole file. Returns clean rows, refused rows, corrections already made, and changes that need a person's agreement."""
    df, by_hand = apply_edits(df, mapping, edits)
    df, mapping, offered, info = offers(db, kind, df, mapping, approved or [])
    if kind in ev.KINDS and "ref" not in mapping and all(f in mapping for f, m in KINDS[kind]["fields"].items() if m["required"] and f != "ref"):      # nothing can be checked before the person has agreed to numbers
        return {"kind": kind, "rows": len(df), "good": 0, "refused": 0, "issues": [], "warnings": [], "corrections": [], "approvals": offered, "clean": df.iloc[:0], "from": None, "to": None, "by_hand": by_hand, "notes": info}
    v = _check(db, kind, df, mapping, dataset_id)
    return {**v, "approvals": [*offered, *v["approvals"]], "by_hand": by_hand, "notes": info}


def _check(db: Session, kind: str, df: pd.DataFrame, mapping: dict, dataset_id: int) -> dict:
    k, issues, fixes, asks = kind_or_404(kind), [], [], []
    fields = fields_of(db, kind)
    if kind == "workforce" and personal_columns(df):
        raise ApiError(422, "personal_data", f"This file is about single people (column {personal_columns(df)[0]!r}). Add the amounts up per plant, department and category first, and leave out names and employee numbers.")
    bad = [f for f in mapping if f not in fields] + [c for c in mapping.values() if c not in df.columns]
    miss = [fields[f]["label"] for f in fields if fields[f]["required"] and f not in mapping]
    if bad or miss or len(set(mapping.values())) < len(mapping):
        raise ApiError(422, "bad_mapping", f"Choose a column for: {', '.join(miss)}." if miss else "Each field needs its own existing column.")
    if kind == "environment" and len(mapping) < 3:
        raise ApiError(422, "bad_mapping", "Choose at least one reading besides date and plant.")
    if kind == "workforce" and not any(fields[f]["unit"] == "money" for f in mapping):
        raise ApiError(422, "bad_mapping", "Choose at least one cost column.")
    if kind in ev.KINDS:
        return ev.check(db, kind, df, mapping, dataset_id)
    n, row = pd.DataFrame(index=df.index), lambda i: int(i) + 2                 # spreadsheet row number
    keep = pd.Series(True, index=df.index)

    def refuse(mask, field, code, msg):
        nonlocal keep
        for i in df.index[mask & keep]:
            issues.append({"row": row(i), "field": field, "code": code, "message": msg, "value": str(df.at[i, mapping[field]])[:80] if field in mapping else None})
        keep &= ~mask
    for f, col in mapping.items():
        m, raw = fields[f], df[col]
        blank = raw.map(lambda v: ing.is_blank(v, m["type"] in (T, N))).astype(bool)
        if m["type"] == T:
            n[f] = ing.parse_dates(months(raw) if kind == "workforce" else raw)
            wrong = n[f].isna() & ~blank
            clean = n[f].dt.strftime("%Y-%m-%d")
        elif m["type"] == N:
            n[f], _ = ing.parse_numbers(raw, "hours" if f in ("hours", "overtime_hours") else m["unit"])
            n[f] = n[f].astype(float)
            wrong = n[f].isna() & ~blank
            clean = n[f].map(lambda v: f"{v:g}" if pd.notna(v) else None)
            for rx, factor, words in UNITS.get(m["unit"], []):
                if re.search(rx, str(col).lower()):
                    asks.append({"id": f"unit:{f}", "field": f, "what": f"Column '{col}': convert {words} (multiply by {factor:g}).", "factor": factor}); break
        else:
            n[f] = raw.map(lambda v: re.sub(r"\s+", " ", str(v)).strip() if v is not None and str(v).strip().lower() not in ing.MISSING_TOKENS else None)
            wrong, clean = pd.Series(False, index=df.index), n[f]
        if m["required"]:
            refuse(blank, f, "missing", f"{m['label']} is empty.")
        refuse(wrong, f, "unreadable", f"{m['label']} is not a valid {'date' if m['type'] == T else 'number'}.")
        for i in df.index[~blank & ~wrong]:
            a, b = str(raw[i]).strip() if m["type"] != X else str(raw[i]), str(clean[i])
            if m["type"] == N:
                same = re.fullmatch(r"-?\d+(\.\d+)?(e[+-]?\d+)?", a, re.I) is not None
            else:
                same = a == b or m["type"] == T and a[:10] == b
            if not same:
                fixes.append({"row": row(i), "field": f, "original": a[:200], "corrected": b, "rule": {T: "date format", N: "number format", X: "extra spaces"}[m["type"]]})
        if m["type"] == N:
            refuse(n[f] < 0, f, "negative", f"{m['label']} cannot be negative.")
    for a in asks:
        n[a["field"]] *= a["factor"]
    for part, whole in PARTS:
        if part in n and whole in n:
            refuse(n[part] > n[whole] * 1.0001, part, "impossible", f"{fields[part]['label']} is larger than {fields[whole]['label'].lower()}.")
    today = pd.Timestamp(au.today())
    first = "order_date" if kind == "purchases" else "date"
    refuse(n[first] > today, first, "future", "The date is in the future.")
    if "received_date" in n:
        refuse(n.received_date < n.order_date, "received_date", "impossible", "It was received before it was ordered.")
    if "plant" in mapping:
        look = ing._plant_lookup(db)
        n["plant_id"] = n["plant"].map(lambda v: look.get(ing._norm(v)) if v else None)
        refuse(n["plant_id"].isna() & n["plant"].notna(), "plant", "unknown_plant", "This plant is not in Plants and products. Add it there first.")
    if kind == "workforce":
        from . import manpower
        n["date"] = n["date"].dt.to_period("M").dt.to_timestamp()
        known = {ing._norm(d): d for d in manpower.departments(db, dataset_id)}
        n["department"] = n["department"].map(lambda v: known.get(ing._norm(v), v[:1].upper() + v[1:]) if v else None)
        n["category"] = n["category"].map(lambda v: next((w for rx, w in CATEGORY if re.search(rx, v, re.I)), v[:1].upper() + v[1:]) if v else None)
        if "state" in n:                       # the state comes from Plants and products; the file may only confirm it
            st = {p.id: p.state for p in db.scalars(select(Plant))}
            real = n["plant_id"].map(lambda p: st.get(int(p)) if pd.notna(p) else None)
            refuse(n["state"].notna() & real.notna() & (n["state"].map(lambda v: ing._norm(v or "")) != real.map(lambda v: ing._norm(v or ""))), "state", "state_conflict", "Plants and products has another state for this plant. Correct one of them.")
        money = [f for f in mapping if fields[f]["unit"] == "money"]
        refuse(n[money].isna().all(axis=1), money[0], "missing", "There is no amount in this row.")
        n["_group"] = n["department"].astype(str) + ", " + n["category"].astype(str) + ", plant " + n["plant_id"].astype(str)
        own = [f for f in mapping if f.startswith("x_")]
        n["extra"] = [{f: float(r[f]) for f in own if pd.notna(r[f])} or None for r in n[own].to_dict("records")] if own else None
    if kind in ("sales", "stock"):
        look, col = ing._product_lookup(db), "product" if kind == "sales" else "item"
        n["product_id"] = n[col].map(lambda v: look.get(ing._norm(v)) if v else None)
        if kind == "sales":
            refuse(n["product_id"].isna(), "product", "unknown_product", "This product is not in Plants and products. Add it there first.")
    # a value far from the others of its kind is probably a typing error, but only a person can know
    by = {"sales": "product_id", "stock": "item", "purchases": "material", "environment": "plant_id", "workforce": "_group"}[kind]
    for f in [f for f in mapping if fields[f]["type"] == N]:
        for _, g in n[keep].groupby(by):
            v = g[f].dropna(); v = v[v > 0]
            if len(v) >= 12:
                z = (np.log(v) - np.log(v).median()).abs()
                lim = max(np.log(5), 8 * float(z.median()))
                for i in v.index[z > lim]:
                    asks.append({"id": f"odd:{f}:{row(i)}", "field": f, "row": row(i), "what": f"Row {row(i)}: {fields[f]['label'].lower()} is {v[i]:,.6g}, but {v.median():,.6g} is usual for {g[by].iloc[0] if by in ('item', 'material') else 'this group' if by == '_group' else 'this ' + by.split('_')[0]}."})
    keys = [x for x in k["key"] if x in n]
    dup = n[keep].duplicated(keys)
    refuse(dup.reindex(df.index, fill_value=False), first, "duplicate", "The same record appears earlier in the file.")
    model = k["model"]
    have = {tuple(str(x) for x in r) for r in db.execute(select(*[getattr(model, x) for x in keys]).where(model.dataset_id == dataset_id))} if keep.any() else set()
    if have:
        def key(r):
            return tuple(str(r[x].date()) if isinstance(r[x], pd.Timestamp) else str(int(r[x])) if x.endswith("_id") and pd.notna(r[x]) else "None" if r[x] is None or pd.isna(r[x]) else str(r[x]) for x in keys)
        refuse(n[keep].apply(lambda r: key(r) in have, axis=1).reindex(df.index, fill_value=False), first, "already_there", "This record is already in the dataset.")
    good = n[keep]
    return {"kind": kind, "rows": len(df), "good": len(good), "refused": int((~keep).sum()), "issues": issues, "corrections": fixes, "approvals": asks, "clean": good,
            "from": str(good[first].min().date()) if len(good) else None, "to": str(good[first].max().date()) if len(good) else None}


def public(v: dict) -> dict:
    by: dict[str, int] = {}
    for i in v["issues"]:
        by[i["code"]] = by.get(i["code"], 0) + 1
    return {**{k: v[k] for k in ("kind", "rows", "good", "refused", "from", "to")}, "issues": v["issues"][:200], "issues_by_code": by, "corrections": [*v.get("by_hand", []), *v["corrections"]][:100], "correction_count": len(v["corrections"]) + len(v.get("by_hand", [])), "approvals": v["approvals"][:100], "can_import": v["good"] > 0,
            "notes": v.get("notes", []), "warnings": v.get("warnings", [])[:200], "warning_count": len(v.get("warnings", [])), "reasons": v.get("reasons"), "new_machines": len(v.get("new_machines", []))}


def report(v: dict, names: dict) -> pd.DataFrame:
    """Every problem of a file: row, field, what is wrong, what to do."""
    fix = {"unknown_plant": "Add the plant in Plants and products, or correct its name.", "unknown_product": "Add the product in Plants and products, or correct its name.", "duplicate": "Nothing to do: the first one is used.", "already_there": "Nothing to do, or undo the old version first.", "future": "Check the date.", "missing": "Fill in the value.", "negative": "Check the sign.", "unreadable": "Correct the value."}
    rows = [[i["row"], "Refused" if t == "issues" else "Warning, imported", i.get("label") or names.get(i["field"], i["field"]), i["message"], i["value"], i.get("fix") or fix.get(i["code"], "Check the source.")] for t in ("issues", "warnings") for i in v.get(t, [])]
    return pd.DataFrame(sorted(rows, key=lambda x: (x[0], x[1])), columns=["Row", "Result", "Field", "Problem", "Value in the file", "What to do"])


# ---------------- which kind of file is it, and which columns were chosen last time ----------------
def signature(columns) -> str:
    return hashlib.sha256("|".join(sorted(re.sub(r"\s+", " ", str(c)).strip().lower() for c in columns)).encode()).hexdigest()


def remembered(db: Session, kind: str, columns) -> dict | None:
    """Only for a file with exactly the same headings, and only columns that are really there."""
    m = db.scalar(select(ImportMapping).where(ImportMapping.kind == kind, ImportMapping.signature == signature(columns)))
    known = ing.FIELDS if kind == "production" else fields_of(db, kind)
    out = {f: c for f, c in (m.mapping if m else {}).items() if f in known and c in list(columns)}
    return {"mapping": out, "by": m.used_by, "at": m.used_at.isoformat()} if out else None


def remember(db: Session, kind: str, columns, mapping: dict, actor: str) -> None:
    s = signature(columns)
    m = db.scalar(select(ImportMapping).where(ImportMapping.kind == kind, ImportMapping.signature == s)) or ImportMapping(kind=kind, signature=s, mapping={})
    m.mapping, m.used_by, m.used_at = dict(mapping), actor, datetime.now(timezone.utc)
    db.add(m)


def detect(db: Session, df: pd.DataFrame) -> dict:
    """Which kind of data does a file look like? A suggestion only; the person decides."""
    if personal_columns(df) and not any(re.search(r"(event|order|downtime|inspection|batch)", str(c), re.I) for c in df.columns):
        return {"kind": None, "scores": {}}
    out, seen, few = {}, {}, df.head(60)
    for k in KINDS:
        f, s = fields_of(db, k), suggest(k, few, seen=seen)
        need = [x for x in f if f[x]["required"]]
        got = sum(s[x]["confidence"] for x in need if x in s) / max(1, len(need))
        out[k] = round(0.6 * got + 0.4 * sum(v["confidence"] for v in s.values()) / max(1, len(df.columns)), 3)
    best = sorted(out, key=lambda k: -out[k])
    sure = out[best[0]] >= 0.6 and out[best[0]] - out[best[1]] >= 0.05
    return {"kind": best[0] if sure else None, "scores": out}


# ---------------- templates ----------------
def template(db: Session, kind: str, fmt: str) -> tuple[bytes, str, str]:
    """An empty file with the right headings. The Excel version also explains every column, the allowed reasons and the rules."""
    import io

    from . import reasons as rs
    from .reports import XLSX_SAFE
    k, f = kind_or_404(kind), fields_of(db, kind)
    heads = [m["label"] for m in f.values()]
    if fmt == "csv":
        return (",".join(f'"{h}"' if "," in h else h for h in heads) + "\r\n").encode("utf-8-sig"), "text/csv", f"template_{kind}.csv"
    t = {T: ev.TYPES["date"], N: "Number", X: "Text", **ev.TYPES}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter", engine_kwargs=XLSX_SAFE) as w:
        pd.DataFrame(columns=heads).to_excel(w, sheet_name="Data", index=False)
        pd.DataFrame([[m["label"], "Required" if m["required"] else "Optional", t.get(m["type"], "Text"), m.get("help", ""), m.get("example", "")] for m in f.values()], columns=["Column", "Needed?", "Format", "What it means", "Example"]).to_excel(w, sheet_name="Columns", index=False)
        if kind in ev.KINDS:
            pd.DataFrame([[m["example"] for m in f.values()]], columns=heads).to_excel(w, sheet_name="Example", index=False)
            pd.DataFrame([[c.label, ", ".join(c.words or [])] for c in rs.codes(db, k["domain"]) if c.active] + [["(leave empty)", "The reason is not known. The app keeps it as unknown."]], columns=["Reason", "Also understood"]).to_excel(w, sheet_name="Reasons", index=False)
            pd.DataFrame(ev.RULES[kind] + ["Dates: 2026-09-14 or 14/09/2026 (day first). Times: 24 hours, local plant time.", "The example row is invented. Enter your records on the first sheet."], columns=["Rules"]).to_excel(w, sheet_name="Rules", index=False)
        for name, sh in w.sheets.items():
            sh.set_column(0, 40, 24 if name in ("Data", "Example") else 30); sh.freeze_panes(1, 0)
            if name in ("Columns", "Rules"):
                sh.set_column(3 if name == "Columns" else 0, 3 if name == "Columns" else 0, 100)
    return buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"template_{kind}.xlsx"


# ---------------- versions ----------------
def totals(db: Session, dataset_id: int, kind: str, without_upload: int | None = None) -> dict:
    m = MODELS[kind]
    day = m.order_date if kind == "purchases" else getattr(m, KINDS[kind]["first"]) if kind in ev.KINDS else m.date
    col = getattr(m, {"production": "produced_qty"}.get(kind) or KINDS[kind]["total"])
    extra = [func.sum(m.total_cost)] if kind == "production" else []
    r = db.execute(select(func.count(m.id), func.min(day), func.max(day), func.sum(col), *extra).where(m.dataset_id == dataset_id, *([or_(m.upload_id.is_(None), m.upload_id != without_upload)] if without_upload else []))).one()
    return {"rows": r[0], "from": str(r[1])[:10] if r[1] else None, "to": str(r[2])[:10] if r[2] else None, "total": float(r[3] or 0), **({"cost": float(r[4] or 0)} if extra else {})}


def add_version(db: Session, dataset_id: int, kind: str, action: str, upload_id: int | None, before: dict, actor: str | None, rows: int) -> DatasetVersion:
    n = (db.scalar(select(func.max(DatasetVersion.number)).where(DatasetVersion.dataset_id == dataset_id)) or 0) + 1
    v = DatasetVersion(dataset_id=dataset_id, number=n, kind=kind, action=action, upload_id=upload_id, actor=actor, summary={"rows": rows, "before": before, "after": totals(db, dataset_id, kind)})
    db.add(v); db.flush()
    return v


def import_rows(db: Session, up: UploadBatch, kind: str, df: pd.DataFrame, mapping: dict, dataset_id: int, approved: list[str], actor: str, edits: list[dict] | None = None) -> dict:
    from . import allocation as al
    ds = an.resolve_dataset(db, dataset_id)
    m, ds_id = KINDS[kind]["model"], ds.id
    rows_now = lambda: tuple(db.execute(select(func.count(m.id), func.max(m.id)).where(m.dataset_id == ds_id)).one())
    seen, v = rows_now(), check(db, kind, df, mapping, ds_id, edits, approved)
    al.reserve(db, ds_id)                    # read first, then one import at a time, and a second look if the data changed meanwhile
    if rows_now() != seen:
        v = check(db, kind, df, mapping, ds_id, edits, approved)
    if not v["good"]:
        raise ApiError(422, "nothing_to_import", "There are no usable rows in this file.")
    need = {a["id"] for a in v["approvals"] if not a.get("optional")} - set(approved)
    if need:
        raise ApiError(409, "approval_needed", "Some changes need your agreement first.", [a for a in v["approvals"] if a["id"] in need][:50])
    if db.execute(update(UploadBatch).where(UploadBatch.id == up.id, UploadBatch.status.not_in(("imported", "undone"))).values(status="imported")).rowcount != 1:
        raise ApiError(409, "already_imported", "This upload was already imported.")
    before, model = totals(db, ds.id, kind), KINDS[kind]["model"]
    machines = ev.add_machines(db, v) if kind in ev.KINDS else 0
    cols = [c for c in v["clean"].columns if c in model.__table__.columns]
    stamp = {c.name for c in model.__table__.columns if str(c.type) == "DATETIME"}
    clean = lambda x: None if x is None or x is pd.NA or (isinstance(x, float) and np.isnan(x)) or x is pd.NaT else x.date() if isinstance(x, pd.Timestamp) else int(x) if isinstance(x, (np.integer,)) else float(x) if isinstance(x, (np.floating,)) else x
    rows = [{**{c: (int(r[c]) if c.endswith("_id") and pd.notna(r[c]) else clean(r[c])) for c in cols}, "dataset_id": ds.id, "upload_id": up.id} for r in v["clean"][cols].to_dict("records")]
    for c in stamp & set(cols):                          # a time stays a time; everywhere else only the day counts
        for x, t in zip(rows, v["clean"][c]):
            x[c] = None if pd.isna(t) else t.to_pydatetime()
    db.bulk_insert_mappings(model, rows)
    keep_corrections(db, up.id, v["corrections"])
    for c in v["by_hand"]:
        db.add(DataCorrection(upload_id=up.id, **c, approved_by=actor))
    for a in [a for a in v["approvals"] if a["id"] in approved]:
        db.add(DataCorrection(upload_id=up.id, row=a.get("row"), field=a["field"], original=None, corrected=a["what"][:500], rule="unit conversion" if a["id"].startswith("unit:") else "new machines added" if a["id"] == "new_machines" else "accepted by a person" if a["id"].startswith(("names:", "fill:", "make_ids")) else "unusual value kept", approved_by=actor))
    up.dataset_id, up.imported_count, up.skipped_count, up.mapping = ds.id, len(rows), v["refused"], {**mapping, "_kind": kind}
    up.validation_summary = {"counts": {"total_rows": v["rows"], "valid": v["good"], "refused": v["refused"], "warnings": len(v.get("warnings", []))}, "issues_by_code": public(v)["issues_by_code"], "refused_rows": v["issues"][:500], "reasons": v.get("reasons")}
    remember(db, kind, df.columns, mapping, actor)
    db.flush()
    ver = add_version(db, ds.id, kind, "import", up.id, before, actor, len(rows))
    db.add(AuditLog(action="business_data_import", actor=actor, detail={"kind": kind, "upload_id": up.id, "dataset_id": ds.id, "rows": len(rows), "version": ver.number}))
    au.emit(db, KINDS[kind]["event"], f"{kind}:{up.id}", ds.id, {"upload_id": up.id}, actor)
    db.commit(); au.ENGINE.wake.set()
    return {"dataset_id": ds.id, "imported": len(rows), "refused": v["refused"], "corrections": len(v["corrections"]) + len(v["by_hand"]), "version": ver.number, "warnings": len(v.get("warnings", [])), "machines_added": machines, "reasons": v.get("reasons")}


def keep_corrections(db: Session, upload_id: int, fixes: list[dict]):
    db.bulk_insert_mappings(DataCorrection, [{"upload_id": upload_id, **{k: f[k] for k in ("row", "field", "original", "corrected", "rule")}} for f in fixes[:20000]])


def production_fixes(raw: pd.DataFrame, mapping: dict) -> list[dict]:
    """The safe formatting changes the production importer makes, written down with the original."""
    out = []
    for f, col in mapping.items():
        t = ing.FIELDS.get(f, {}).get("type")
        if t not in ("num", "date") or col not in raw:
            continue
        s = raw[col]
        a = s[s.notna()].astype(str).str.strip()
        odd = a[~a.str.fullmatch(r"-?\d+(\.\d+)?" if t == "num" else r"\d{4}-\d{2}-\d{2}( 00:00:00)?")]
        if not len(odd):
            continue
        new = ing.parse_numbers(odd)[0] if t == "num" else ing.parse_dates(odd)
        out += [{"row": int(i) + 2, "field": f, "original": odd[i][:200], "corrected": f"{new[i]:g}" if t == "num" else str(new[i].date()), "rule": "number format" if t == "num" else "date format"} for i in odd.index if pd.notna(new[i])]
    return out


def backfill(db: Session) -> None:
    """Imports made before versions existed get one, so every dataset has a history."""
    have = set(db.scalars(select(DatasetVersion.upload_id)))
    for u in db.scalars(select(UploadBatch).where(UploadBatch.status == "imported", UploadBatch.dataset_id.is_not(None)).order_by(UploadBatch.id)):
        if u.id not in have:
            n = (db.scalar(select(func.max(DatasetVersion.number)).where(DatasetVersion.dataset_id == u.dataset_id)) or 0) + 1
            db.add(DatasetVersion(dataset_id=u.dataset_id, number=n, kind="production", action="import", upload_id=u.id, actor=u.uploaded_by, created_at=u.uploaded_at, summary={"rows": u.imported_count})); db.flush()
    db.commit()


def undo_block(db: Session, v: DatasetVersion) -> str | None:
    """Why this version cannot be undone, or None."""
    if v.action != "import" or v.undone_at:
        return "It was already undone." if v.undone_at else "An undo cannot be undone. Import the file again instead."
    m = MODELS[v.kind]
    mine = db.scalar(select(func.count(m.id)).where(m.dataset_id == v.dataset_id, m.upload_id == v.upload_id)) or 0
    if not mine:
        return "Its records are no longer in the dataset."
    if v.kind == "production" and mine == db.scalar(select(func.count(m.id)).where(m.dataset_id == v.dataset_id)):
        return "It is the only production data in this dataset, so nothing would be left."
    return None


def undo(db: Session, version_id: int, reason: str, actor: str) -> dict:
    from . import allocation as al
    v = db.get(DatasetVersion, version_id)
    if not v:
        raise ApiError(404, "version_not_found", "That version does not exist.")
    al.reserve(db, v.dataset_id)
    v = db.get(DatasetVersion, version_id, populate_existing=True)
    no = undo_block(db, v)
    if no:
        raise ApiError(409, "cannot_undo", no)
    if not reason.strip():
        raise ApiError(422, "reason_required", "Say why, so the history is useful later.")
    m, before = MODELS[v.kind], totals(db, v.dataset_id, v.kind)
    if db.execute(update(DatasetVersion).where(DatasetVersion.id == v.id, DatasetVersion.undone_at.is_(None)).values(undone_at=datetime.now(timezone.utc), undone_by=actor)).rowcount != 1:
        raise ApiError(409, "cannot_undo", "It was already undone.")
    n = db.execute(delete(m).where(m.dataset_id == v.dataset_id, m.upload_id == v.upload_id)).rowcount
    db.execute(update(UploadBatch).where(UploadBatch.id == v.upload_id).values(status="undone"))
    db.flush(); db.expire_all()
    new = add_version(db, v.dataset_id, v.kind, "undo", v.upload_id, before, actor, -n)
    new.summary = {**new.summary, "undoes": v.number, "reason": reason.strip()[:500]}
    db.add(AuditLog(action="dataset_undo", actor=actor, detail={"version": v.number, "dataset_id": v.dataset_id, "rows": n, "reason": reason[:300], "new_version": new.number}))
    au.emit(db, "dataset.imported" if v.kind == "production" else KINDS[v.kind]["event"], f"undo:{v.id}", v.dataset_id, {"undone": v.id}, actor)
    db.commit(); au.ENGINE.wake.set()
    return {"removed": n, "version": new.number}


def versions(db: Session, dataset_id: int) -> list[dict]:
    files = dict(db.execute(select(UploadBatch.id, UploadBatch.file_name)).all())
    fixes = dict(db.execute(select(DataCorrection.upload_id, func.count(DataCorrection.id)).group_by(DataCorrection.upload_id)).all())
    return [{"id": v.id, "number": v.number, "kind": v.kind, "action": v.action, "file": files.get(v.upload_id), "upload_id": v.upload_id, "summary": v.summary, "actor": v.actor, "at": v.created_at.isoformat(), "undone": bool(v.undone_at), "corrections": fixes.get(v.upload_id, 0), "cannot_undo": undo_block(db, v)}
            for v in db.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id).order_by(DatasetVersion.id.desc()).limit(200))]


def available(db: Session, dataset_id: int) -> dict:
    return {k: {"label": v["label"], "what": v["what"], **totals(db, dataset_id, k)} for k, v in KINDS.items()}


def history(db: Session, dataset_id: int, kinds: tuple = ()) -> list[dict]:
    """Imports of a dataset with what was accepted, refused and left unknown."""
    out = []
    for u in db.scalars(select(UploadBatch).where(UploadBatch.dataset_id == dataset_id, UploadBatch.status.in_(("imported", "undone"))).order_by(UploadBatch.id.desc()).limit(200)):
        k = (u.mapping or {}).get("_kind", "production")
        if not kinds or k in kinds:
            s = u.validation_summary or {}
            out.append({"id": u.id, "kind": k, "label": KINDS[k]["label"] if k in KINDS else "Production", "file": u.file_name, "at": u.uploaded_at.isoformat(), "by": u.uploaded_by, "status": u.status, "rows": u.row_count, "imported": u.imported_count, "refused": u.skipped_count, "warnings": (s.get("counts") or {}).get("warnings", 0), "reasons": s.get("reasons"), "refused_rows": s.get("refused_rows", [])})
    return out
