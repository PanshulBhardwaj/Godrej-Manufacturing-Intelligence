"""Import of stoppages, order deliveries and quality inspections. Called by bizdata.check, so files, mapping, versions and undo work as for every other kind of data.

Nothing is made up: a missing reason stays missing and says why, a row that contradicts itself is refused with the row, the problem and what to do.
"""
from __future__ import annotations

import difflib
import re

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DowntimeEvent, Machine, OrderDelivery, Plant, Product, QualityInspection
from . import ingestion as ing
from . import reasons as rs
from .analytics import ApiError

T, D, N, X, B, R, P = "time", "date", "num", "text", "yesno", "reason", "severity"
TYPES = {T: "Date and time, for example 2026-09-14 08:30", D: "Date, for example 2026-09-14", N: "Number", X: "Text", B: "Yes or No", R: "One of the listed reasons", P: "Low, Medium, High or Critical", "num": "Number", "date": "Date, for example 2026-09-14", "text": "Text"}


def _f(label, type_, req, help_, example, *syn, unit=None):
    return dict(label=label, type=type_, required=req, syn=[label.lower(), *syn], unit=unit, help=help_, example=example)


_COMMON = {
    "production_order": _f("Production order", X, False, "The works order that was being made. This is what lets the app link a stoppage, a batch and a customer order for certain.", "PO-10432", "work order", "works order", "production order id", "process order", "po no"),
    "recorded_cost": _f("Recorded cost", N, False, "Money your company booked for this event, such as a repair bill or a penalty. Leave empty if none was booked.", "12500", "cost", "actual cost", "penalty", "repair cost", "cost inr", unit="money"),
    "recorded_by": _f("Recorded by", X, False, "Who entered the record. A role or initials are enough. Never used to compare people.", "Shift office", "entered by", "reported by"),
    "recorded_at": _f("Recorded at", T, False, "When the record was entered.", "2026-09-14 11:00", "recorded timestamp", "entry time", "created at", "recorded on"),
    "remarks": _f("Remarks", X, False, "Free text. Do not write names of people here.", "Gearbox bearing replaced", "remark", "comment", "comments", "notes"),
}
KINDS = {
    "downtime": dict(label="Machine downtime", what="Every stoppage with its machine, time and reason. Shows why machines stop.", model=DowntimeEvent, key=("ref",), event="downtime.imported", total="minutes", data="operations", domain="downtime", first="start_at", fields={
        "ref": _f("Downtime event ID", X, True, "A number that is different for every stoppage.", "DT-0001", "event id", "downtime id", "stoppage id", "breakdown no", "ticket no", "event no"),
        "plant": _f("Plant", X, True, "Name or code, as in Plants and products.", "Guwahati Plant", "plant id", "plant name", "site", "factory", "location"),
        "machine": _f("Machine ID", X, False, "Needed to find repeated failures of one machine.", "GHT-PK-02", "machine", "equipment", "equipment id", "asset", "asset id", "machine no"),
        "line": _f("Production line", X, False, "The line the machine belongs to.", "Packing line 2", "line", "line no"), "department": _f("Department", X, False, "Department where the machine stands.", "Packing", "dept", "section"),
        "product": _f("Product", X, False, "What was being made, if anything.", "Cinthol Original", "product id", "sku", "product name"),
        "start_at": _f("Start", T, True, "When the machine stopped, in local plant time.", "2026-09-14 08:30", "start time", "start timestamp", "from", "stop time", "stopped at", "downtime start"),
        "end_at": _f("End", T, False, "When it ran again. Needed unless a duration is given.", "2026-09-14 10:15", "end time", "end timestamp", "to", "restart time", "restarted at", "downtime end"),
        "minutes": _f("Duration (minutes)", N, False, "Used only when the end is missing. If both are given, the times count.", "105", "duration", "downtime minutes", "duration min", "total downtime", "downtime duration", unit="minutes"),
        "planned": _f("Planned", B, False, "Yes for a stop that was planned beforehand.", "No", "planned or unplanned", "planned unplanned", "type", "downtime type"),
        "reason": _f("Primary reason", R, False, "Why it stopped. If nobody knows, leave it empty: the app keeps it as unknown.", "Mechanical failure", "reason", "reason code", "primary reason code", "downtime reason", "cause"),
        "reason2": _f("Secondary reason", R, False, "A second reason, if there is one.", "Material shortage", "secondary reason code", "sub reason", "reason 2"),
        "maintenance": _f("Maintenance", B, False, "Yes if the time was used for maintenance or repair.", "Yes", "maintenance related", "maintenance indicator", "is maintenance"),
        "failure": _f("Failure category", X, False, "The part that failed.", "Gearbox", "equipment failure category", "failure type", "failure mode", "component"),
        "severity": _f("Severity", P, False, "How serious it was.", "High", "criticality", "impact level"),
        "units_lost": _f("Units not made", N, False, "Good units that could not be made because of this stop. Fill in only if your plant records it.", "4200", "production impact", "lost units", "production loss", "units lost", "loss of production", unit="count"), **_COMMON}),
    "deliveries": dict(label="Order deliveries", what="Customer orders with promised and actual dates, and why late ones were late.", model=OrderDelivery, key=("ref",), event="deliveries.imported", total="quantity", data="operations", domain="delay", first="created_on", fields={
        "ref": _f("Order ID", X, True, "The number of the customer order.", "SO-20415", "order no", "order number", "sales order", "so no", "order"),
        "plant": _f("Plant", X, True, "Plant that made or sent the order.", "Guwahati Plant", "plant id", "plant name", "site", "factory"), "product": _f("Product", X, True, "Name or code, as in Plants and products.", "Cinthol Original", "product id", "sku", "product name", "item"),
        "customer": _f("Customer or destination", X, False, "Seen only by people whose role includes logistics.", "Kolkata depot", "customer", "destination", "ship to", "customer name"),
        "quantity": _f("Order quantity", N, False, "Units ordered.", "12000", "quantity", "qty", "ordered qty", unit="count"),
        "created_on": _f("Order date", D, True, "When the order was received.", "2026-09-01", "order creation date", "creation date", "ordered on", "order created"),
        "promised_on": _f("Promised delivery date", D, True, "The date promised to the customer.", "2026-09-08", "promised date", "due date", "committed date", "requested delivery date"),
        "dispatched_on": _f("Actual dispatch date", D, False, "When the goods left the plant.", "2026-09-09", "dispatch date", "shipped on", "shipping date"),
        "delivered_on": _f("Actual delivery date", D, False, "When the customer got them. Without it, the dispatch date is used and the app says so.", "2026-09-11", "delivery date", "delivered on", "received on"),
        "planned_lead_days": _f("Planned lead time (days)", N, False, "Only if it differs from promised date minus order date.", "7", "planned lead time", "standard lead time"),
        "actual_lead_days": _f("Actual lead time (days)", N, False, "Only for checking. The app works it out from the dates.", "10", "actual lead time", "lead time"),
        "delay_days": _f("Delay (days)", N, False, "Only for checking. The app works it out from the dates.", "3", "delay duration", "days late", "delay"),
        "reason": _f("Primary delay reason", R, False, "Why it was late. Leave empty if nobody knows.", "Machine breakdown", "delay reason", "reason", "reason code", "primary reason"),
        "reason2": _f("Secondary delay reason", R, False, "A second reason, if there is one.", "Transportation/logistics", "secondary reason", "reason 2"),
        "department": _f("Department responsible", X, False, "Only if your records show it. The app never works out who is to blame.", "Dispatch", "responsible department", "dept", "department"),
        "supplier": _f("Supplier ID", X, False, "Only for a delay caused by a supplier.", "SUP-014", "supplier", "vendor", "vendor id"), **_COMMON}),
    "inspections": dict(label="Quality inspections", what="Inspected batches with rejected units, kind of defect, rework and scrap.", model=QualityInspection, key=("ref",), event="inspections.imported", total="rejected", data="quality", domain="defect", first="inspected_at", fields={
        "ref": _f("Quality event ID", X, True, "A number that is different for every line.", "QC-0001", "inspection id", "event id", "quality id", "qc no", "inspection no", "lot no"),
        "plant": _f("Plant", X, True, "Name or code, as in Plants and products.", "Guwahati Plant", "plant id", "plant name", "site", "factory"), "product": _f("Product", X, True, "Name or code, as in Plants and products.", "Cinthol Original", "product id", "sku", "product name", "item"),
        "batch": _f("Batch ID", X, False, "Needed to see whether one batch or many are affected.", "B-260914-1", "batch", "batch no", "batch number"),
        "machine": _f("Machine ID", X, False, "The machine that made the batch, if known.", "GHT-PK-02", "machine", "equipment", "equipment id"), "line": _f("Production line", X, False, "The line that made the batch.", "Packing line 2", "line", "line no"),
        "inspected_at": _f("Inspected at", T, True, "When it was inspected, in local plant time.", "2026-09-14 13:00", "inspection timestamp", "inspection date", "inspection time", "date"),
        "inspected": _f("Units inspected", N, False, "Without it, no rate can be worked out for this line.", "5000", "inspected", "inspected qty", "sample size", "inspected quantity", unit="count"),
        "accepted": _f("Units accepted", N, False, "Units that passed.", "4850", "accepted", "accepted qty", "passed", unit="count"), "rejected": _f("Units rejected", N, True, "Units that failed. 0 if all passed.", "150", "rejected", "rejected qty", "failed", "defective units", unit="count"),
        "reason": _f("Defect category", R, False, "What was wrong. Leave empty if it was not recorded.", "Packaging defect", "defect", "defect type", "defect code", "reason", "kind of defect"),
        "severity": _f("Defect severity", P, False, "How serious the defect is.", "Medium", "severity", "criticality"), "stage": _f("Inspection stage", X, False, "Such as Incoming, In process or Final. Write Re-inspection for a second check of the same units.", "Final", "stage", "inspection type"),
        "rework_required": _f("Rework required", B, False, "Yes if units can be repaired.", "Yes", "rework", "rework needed"),
        "reworked": _f("Rework quantity", N, False, "Rejected units that were or will be repaired. Part of the rejected units.", "90", "reworked", "rework qty", "reworked units", unit="count"),
        "scrapped": _f("Scrap quantity", N, False, "Rejected units thrown away for good. Part of the rejected units.", "60", "scrap", "scrapped", "scrap qty", unit="count"), **_COMMON}),
}
RULES = {
    "downtime": ["The end cannot be before the start, and a stop cannot last zero minutes.", "The start cannot be in the future.", "Every event ID may appear once.", "The plant must exist in Plants and products. New machines are added after you agree.", "If start, end and duration disagree, the times count and you get a warning.", "Two stops of the same machine at the same time are counted once."],
    "deliveries": ["Delivery and dispatch cannot be before the order date, and delivery cannot be before dispatch.", "The promised date cannot be before the order date.", "Every order ID may appear once.", "Plant and product must exist in Plants and products.", "An order without dispatch and delivery date is kept as open. It counts neither as late nor as on time."],
    "inspections": ["Accepted plus rejected units cannot be more than inspected units.", "Rework plus scrap cannot be more than rejected units.", "Every event ID may appear once.", "Plant and product must exist in Plants and products.", "Several defects of one inspection: give the same batch, stage and time on each line. The inspected units are then counted once.", "A second check of the same units: write Re-inspection as the stage. Its units are kept on record but not counted again."],
}
YES, NO = {"yes", "y", "true", "1", "planned", "scheduled"}, {"no", "n", "false", "0", "unplanned", "un-planned", "not planned", "unscheduled"}
SEV = {"low": "Low", "minor": "Low", "medium": "Medium", "moderate": "Medium", "major": "High", "high": "High", "critical": "Critical", "severe": "Critical"}
LONG_DAYS = 14
_ISO = r"\s*\d{4}-\d{1,2}-\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)?\s*"


def parse_times(s: pd.Series) -> pd.Series:
    """Local plant time. ISO text is read in one go, so a large file stays quick; a time with a zone is turned into India time first."""
    t = s.map(lambda v: "" if v is None or (isinstance(v, float) and np.isnan(v)) else v.isoformat(sep=" ") if isinstance(v, pd.Timestamp) else str(v).strip())
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    iso = t.str.fullmatch(_ISO).fillna(False).astype(bool)
    if iso.any():
        out[iso] = pd.to_datetime(t[iso].str.replace("T", " "), format="mixed", errors="coerce").astype("datetime64[ns]")
    zoned = ~iso & t.str.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}.*(Z|[+-]\d{2}:?\d{2})").fillna(False).astype(bool)
    if zoned.any():
        out[zoned] = pd.to_datetime(t[zoned], utc=True, errors="coerce").dt.tz_convert("Asia/Kolkata").dt.tz_localize(None).astype("datetime64[ns]")
    rest = ~iso & ~zoned & (t != "")
    if rest.any():
        out[rest] = ing.parse_dates(s[rest]).astype("datetime64[ns]")
    return out.where((out >= "1990-01-01") & (out <= "2100-12-31"))


def _blank(v) -> bool:
    return v is None or str(v).strip().lower() in ing.MISSING_TOKENS or str(v).strip().lower() == "nat"


def check(db: Session, kind: str, df: pd.DataFrame, mapping: dict, dataset_id: int) -> dict:
    """The same result as bizdata.check, plus warnings and a suggested correction for every problem."""
    from . import automation as au
    k, issues, warns, fixes, asks = KINDS[kind], [], [], [], []
    fields, model = k["fields"], k["model"]
    if kind == "downtime" and not {"end_at", "minutes"} & set(mapping):
        raise ApiError(422, "bad_mapping", "Choose a column for the end of the stop, or for its duration.")
    from .bizdata import UNITS
    n, row = pd.DataFrame(index=df.index), lambda i: int(i) + 2
    keep = pd.Series(True, index=df.index)
    val = lambda i, f: str(df.at[i, mapping[f]])[:80] if f in mapping else None

    def refuse(mask, f, code, msg, fix):
        nonlocal keep
        mask = mask.reindex(df.index, fill_value=False).fillna(False).astype(bool)
        for i in df.index[mask]:
            issues.append({"row": row(i), "field": f, "label": fields[f]["label"], "code": code, "message": msg, "value": val(i, f), "fix": fix(i) if callable(fix) else fix})
        keep &= ~mask

    def warn(mask, f, code, msg, fix=None):
        mask = mask.reindex(df.index, fill_value=False).fillna(False).astype(bool) & keep
        for i in df.index[mask]:
            warns.append({"row": row(i), "field": f, "label": fields[f]["label"], "code": code, "message": msg(i) if callable(msg) else msg, "value": val(i, f), "fix": fix(i) if callable(fix) else fix})

    for f, m in fields.items():
        if f not in mapping:
            continue
        raw = df[mapping[f]]
        blank = raw.map(lambda v: ing.is_blank(v, True) or str(v).strip().lower() == "nat").astype(bool) if m["type"] in (T, D, N) else raw.map(_blank)
        if m["required"]:
            refuse(blank, f, "missing", f"{m['label']} is empty.", f"Fill in {m['label'].lower()}, or leave this row out.")
        if m["type"] in (T, D):
            t = parse_times(raw)
            refuse(t.isna() & ~blank, f, "unreadable", f"{m['label']} is not a valid date{' and time' if m['type'] == T else ''}.", "Write it as " + ("2026-09-14 08:30." if m["type"] == T else "2026-09-14."))
            n[f] = t.dt.normalize() if m["type"] == D else t
            shown = t.dt.strftime("%Y-%m-%d" if m["type"] == D else "%Y-%m-%d %H:%M")
            for i in df.index[t.notna()]:
                a = str(raw[i]).strip().replace("T", " ")
                if not a.startswith(shown[i]) and a[:10] != shown[i][:10]:
                    fixes.append({"row": row(i), "field": f, "original": a[:200], "corrected": shown[i], "rule": "date format"})
        elif m["type"] == N:
            v = ing.parse_numbers(raw, "minutes" if m["unit"] == "minutes" else "days" if f.endswith("_days") else None)[0].astype(float)
            refuse(v.isna() & ~blank, f, "unreadable", f"{m['label']} is not a number.", "Write digits only, for example " + m["example"] + ".")
            refuse(v < 0, f, "negative", f"{m['label']} cannot be negative.", "Check the sign or the source.")
            n[f] = v
            for i in df.index[v.notna() & keep]:
                a = str(raw[i]).strip()
                if not re.fullmatch(r"-?\d+(\.\d+)?(e[+-]?\d+)?", a, re.I):
                    fixes.append({"row": row(i), "field": f, "original": a[:200], "corrected": f"{v[i]:g}", "rule": "number format"})
            for rx, factor, words in ([(r"\bhours?\b|\bhrs?\b", 60, "hours to minutes")] if m["unit"] == "minutes" else UNITS.get(m["unit"], [])):
                if re.search(rx, str(mapping[f]).lower()):
                    asks.append({"id": f"unit:{f}", "field": f, "what": f"Column '{mapping[f]}': convert {words} (multiply by {factor:g}).", "factor": factor}); n[f] *= factor
                    break
            if m["unit"] == "count":
                warn(n[f].notna() & (n[f] % 1 != 0), f, "fraction", f"{m['label']} is not a whole number. Is the unit right?", "Check whether the file counts pieces, boxes or tonnes.")
        elif m["type"] == B:
            low = raw.map(lambda v: "" if _blank(v) else str(v).strip().lower())
            n[f] = low.map(lambda v: True if v in YES else False if v in NO else None).astype(object)
            warn((low != "") & n[f].isna(), f, "not_understood", f"{m['label']} is neither yes nor no. It is kept as not stated.", "Write Yes or No.")
        elif m["type"] == P:
            low = raw.map(lambda v: "" if _blank(v) else str(v).strip().lower())
            n[f] = low.map(lambda v: SEV.get(v))
            warn((low != "") & n[f].isna(), f, "not_understood", f"{m['label']} is not one of the four levels. It is kept as not stated.", "Write Low, Medium, High or Critical.")
        elif m["type"] == X:
            n[f] = raw.map(lambda v: None if _blank(v) else re.sub(r"\s+", " ", re.sub(r"\.0$", "", str(v)) if isinstance(v, float) else str(v)).strip()[:80 if f not in ("remarks", "customer", "supplier", "failure", "recorded_by") else 1000 if f == "remarks" else 110])
    # reasons: matched by exact words, never by resemblance
    match = rs.matcher(db, k["domain"])
    for f, col in (("reason", "reason_id"), ("reason2", "reason2_id")):
        if f not in mapping:
            if f == "reason":
                n["reason_id"], n["reason_state"], n["reason_text"] = None, "not_supplied", None
            continue
        known: dict = {}
        res = df[mapping[f]].map(lambda v: known.setdefault(str(v), match(v)))
        n[col] = pd.array([r[0] for r in res], dtype="Int64")
        if f == "reason":
            n["reason_state"] = res.map(lambda r: r[1])
            n["reason_text"] = [str(v).strip()[:200] if r[1] == "invalid" else None for v, r in zip(df[mapping[f]], res)]
        warn(res.map(lambda r: r[1] == "invalid"), f, "unknown_reason", "This reason is not on the list, so it counts as unknown. The text is kept.", lambda i, res=res: f"Did you mean {res[i][2]}?" if res[i][2] else "Choose a reason from the template, or ask an administrator to add this one.")
    # master data
    look = ing._plant_lookup(db)
    names = [x for (x,) in db.execute(select(Plant.name))]
    near = lambda v, xs: (lambda h: f"Did you mean {h[0]}? Otherwise add it in Plants and products first." if h else "Add it in Plants and products first.")(difflib.get_close_matches(str(v), xs, 1, 0.55))
    n["plant_id"] = n["plant"].map(lambda v: look.get(ing._norm(v)) if v else None)
    refuse(n.plant_id.isna() & n["plant"].notna(), "plant", "unknown_plant", "This plant is not in Plants and products.", lambda i: near(n.at[i, "plant"], names))
    if "product" in n:
        pl, pn = ing._product_lookup(db), [x for (x,) in db.execute(select(Product.name))]
        n["product_id"] = n["product"].map(lambda v: pl.get(ing._norm(v)) if v else None)
        refuse(n.product_id.isna() & n["product"].notna(), "product", "unknown_product", "This product is not in Plants and products.", lambda i: near(n.at[i, "product"], pn))
    today = pd.Timestamp(au.today())
    limit = today + pd.Timedelta(days=1)
    if kind == "downtime":
        end = n["end_at"] if "end_at" in n else pd.Series(pd.NaT, index=n.index)
        mins = n["minutes"] if "minutes" in n else pd.Series(np.nan, index=n.index)
        refuse(n.start_at >= limit, "start_at", "future", "The start is in the future.", "Check the date.")
        refuse(end < n.start_at, "end_at", "impossible", "The end is before the start.", "Swap or correct the times. A stop over midnight needs the next day's date.")
        refuse(end.notna() & (end == n.start_at), "end_at", "impossible", "The stop has no length: start and end are the same.", "Correct the end time.")
        refuse(end.isna() & mins.isna(), "end_at" if "end_at" in mapping else "minutes", "missing", "There is neither an end nor a duration.", "Fill in one of the two.")
        refuse(end.isna() & (mins == 0), "minutes", "impossible", "The duration is zero.", "Correct the duration.")
        got = (end - n.start_at).dt.total_seconds() / 60
        warn(got.notna() & mins.notna() & ((got - mins).abs() > np.maximum(2, 0.02 * got)), "minutes", "mismatch", lambda i: f"The duration says {mins[i]:g} minutes, but the times give {got[i]:g}. The times are used.", "Check which one is right.")
        n["minutes"] = got.where(got.notna(), mins)
        n["end_at"] = end.where(end.notna(), n.start_at + pd.to_timedelta(mins.fillna(0).clip(upper=1e7), unit="m"))
        refuse(n.end_at >= limit, "end_at" if "end_at" in mapping else "minutes", "future", "The end is in the future.", "Check the date.")
        for i in n.index[keep & (n.minutes > LONG_DAYS * 1440)]:
            asks.append({"id": f"odd:minutes:{row(i)}", "field": "minutes", "row": row(i), "what": f"Row {row(i)}: the stop lasts {n.minutes[i] / 1440:,.0f} days. Is that right?"})
        warn(n["machine"].isna() if "machine" in n else pd.Series(False, index=n.index), "machine" if "machine" in mapping else "ref", "no_machine", "No machine is given. The time counts for the plant, not for a machine.")
        if "machine" in n:
            x = n[keep & n.machine.notna()].sort_values(["plant_id", "machine", "start_at"])
            prev = x.groupby(["plant_id", x.machine.astype(str).str.lower()]).end_at.transform(lambda s: s.cummax().shift()) if len(x) else x.end_at
            if len(x):
                warn(x.start_at < prev, "start_at", "overlap", "This stop overlaps another stop of the same machine. The shared time is counted once.", "Check the times of both stops.")
    elif kind == "deliveries":
        for f in ("dispatched_on", "delivered_on"):
            if f not in n:
                n[f] = pd.NaT
        refuse(n.created_on >= limit, "created_on", "future", "The order date is in the future.", "Check the date.")
        refuse(n.promised_on < n.created_on, "promised_on", "impossible", "The promised date is before the order date.", "Correct one of the two dates.")
        refuse(n.dispatched_on < n.created_on, "dispatched_on", "impossible", "It was dispatched before it was ordered.", "Correct one of the two dates.")
        refuse(n.delivered_on < n.created_on, "delivered_on", "impossible", "It was delivered before it was ordered.", "Correct one of the two dates.")
        refuse(n.delivered_on < n.dispatched_on, "delivered_on", "impossible", "It was delivered before it was dispatched.", "Correct one of the two dates.")
        for f in ("dispatched_on", "delivered_on"):
            refuse(n[f] >= limit, f if f in mapping else "ref", "future", "This date is in the future.", "Leave it empty until it has happened.")
        if "quantity" in n:
            refuse(n.quantity == 0, "quantity", "impossible", "The order quantity is zero.", "Correct the quantity.")
        done = n.delivered_on.where(n.delivered_on.notna(), n.dispatched_on)
        delay = (done - n.promised_on).dt.days
        if "delay_days" in n:
            warn(done.notna() & n.delay_days.notna() & ((delay.clip(lower=0) - n.delay_days).abs() > 0.5), "delay_days", "mismatch", lambda i: f"The file says {n.delay_days[i]:g} days late, the dates give {max(0, delay[i]):g}. The dates are used.", "Check the dates.")
        if "actual_lead_days" in n:
            lead = (done - n.created_on).dt.days
            warn(done.notna() & n.actual_lead_days.notna() & ((lead - n.actual_lead_days).abs() > 0.5), "actual_lead_days", "mismatch", lambda i: f"The file says {n.actual_lead_days[i]:g} days, the dates give {lead[i]:g}. The dates are used.", "Check the dates.")
        warn((n.reason_state == "recorded") & (delay <= 0), "reason" if "reason" in mapping else "ref", "reason_not_late", "A delay reason is given, but the order was not late. The reason does not count.", "Check the dates.")
    else:
        refuse(n.inspected_at >= limit, "inspected_at", "future", "The inspection is in the future.", "Check the date.")
        g = lambda f: n[f] if f in n else pd.Series(np.nan, index=n.index)
        refuse(g("rejected") > g("inspected"), "rejected", "impossible", "More units were rejected than inspected.", "Correct one of the two numbers.")
        refuse(g("accepted").fillna(0) + g("rejected") > g("inspected") + 1e-6, "accepted" if "accepted" in mapping else "rejected", "impossible", "Accepted plus rejected units are more than inspected units.", "Correct the numbers. A unit is either accepted or rejected.")
        refuse(g("reworked").fillna(0) + g("scrapped").fillna(0) > g("rejected") + 1e-6, "reworked" if "reworked" in mapping else "scrapped" if "scrapped" in mapping else "rejected", "impossible", "Rework plus scrap is more than the rejected units.", "Rework and scrap are both part of the rejected units.")
        key = [c for c in ("plant_id", "product_id", "batch", "stage", "inspected_at") if c in n]        # several defects of one inspection share these
        if "accepted" in n and "inspected" in n:
            all_ = n.groupby(key, dropna=False).rejected.transform("sum") if "batch" in n else n.rejected
            open_ = n.inspected - n.accepted - all_.where(n["batch"].notna(), n.rejected) if "batch" in n else n.inspected - n.accepted - n.rejected
            warn(open_ > 0.5, "inspected", "undecided", lambda i: f"{open_[i]:,.0f} units are neither accepted nor rejected. They are kept as undecided.", "Check whether the inspection is finished.")
        warn(g("inspected").isna(), "inspected" if "inspected" in mapping else "rejected", "no_base", "Units inspected is missing, so this line counts in totals but not in rates.") if "inspected" in mapping else None
        if keep.any() and "batch" in n and "inspected" in n:
            x = n[keep & n["batch"].notna()]
            tot = x.groupby(key, dropna=False).rejected.transform("sum")
            many = x.groupby(key, dropna=False).rejected.transform("size") > 1
            top = x.groupby(key, dropna=False).inspected.transform("max")
            refuse(many & (tot > top + 1e-6), "rejected", "impossible", "The defects of this inspection add up to more than the units inspected.", "Count each rejected unit under one defect only.")
    # the same ID twice: a plain repeat is dropped, two versions of the truth are both refused
    ids = n["ref"].map(lambda v: str(v).lower() if v else None)
    cols = [c for c in n.columns if c not in ("recorded_at", "recorded_by", "remarks")]
    x = n[keep & ids.notna()]
    first = ids[x.index]
    rep = first.duplicated(keep=False)
    if rep.any():
        same = x.loc[rep, cols].astype(object).where(x.loc[rep, cols].notna(), "").astype(str).assign(_i=first[rep]).groupby("_i")[cols].transform("nunique").eq(1).all(axis=1)
        refuse(~same, "ref", "conflict", "This ID appears more than once with different values. The app cannot know which is right.", "Correct the file so that each ID has one row.")
        later = first.duplicated() & same.reindex(first.index, fill_value=False)
        refuse(later, "ref", "duplicate", "The same record appears earlier in the file.", "Nothing to do: the first one is used.")
    if keep.any():
        have = {str(r).lower() for r in db.scalars(select(model.ref).where(model.dataset_id == dataset_id))}
        refuse(keep & ids.isin(have), "ref", "already_there", "This ID is already in the dataset.", "Nothing to do if it is the same record. To replace it, undo the old version under Versions first.")
    # machines: known ones are linked, new ones need a yes
    new_machines: list[dict] = []
    if "machine" in n:
        know = {(m.plant_id, m.code.lower()): m.id for m in db.scalars(select(Machine))}
        g = n[keep & n.machine.notna() & n.plant_id.notna()]
        n["_mkey"] = pd.Series([(int(p), str(m).lower()) for p, m in zip(g.plant_id, g.machine)], index=g.index, dtype=object)
        n["machine_id"] = n["_mkey"].map(lambda v: know.get(v) if isinstance(v, tuple) else None)
        fresh = g[np.array([t not in know for t in n["_mkey"][g.index]], dtype=bool)]
        for (p, _), y in fresh.groupby([fresh.plant_id, fresh.machine.str.lower()]):
            top = lambda c: y[c].dropna().mode().iloc[0] if c in y and y[c].notna().any() else None
            new_machines.append({"plant_id": int(p), "code": str(y.machine.iloc[0])[:60], "line": top("line"), "department": top("department"), "rows": len(y)})
        if new_machines:
            pn = {p.id: p.name for p in db.scalars(select(Plant))}
            show = ", ".join(f"{m['code']} ({pn[m['plant_id']]})" for m in new_machines[:8]) + (f" and {len(new_machines) - 8} more" if len(new_machines) > 8 else "")
            asks.insert(0, {"id": "new_machines", "field": "machine", "what": f"{len(new_machines)} {'machine is' if len(new_machines) == 1 else 'machines are'} not known yet and will be added: {show}.", "why": "A spelling mistake would create a machine that does not exist, so please look at the names."})
    # a number far from the others is probably a typing error, but only a person can know
    num = {"downtime": ("minutes", ["plant_id"]), "deliveries": ("quantity", ["product_id"]), "inspections": ("inspected", ["product_id"])}[kind]
    if num[0] in n and kind != "downtime":
        for _, g in n[keep].groupby(num[1]):
            v = g[num[0]].dropna(); v = v[v > 0]
            if len(v) >= 12:
                z = (np.log(v) - np.log(v).median()).abs()
                for i in v.index[z > max(np.log(20), 8 * float(z.median()))][:20]:
                    asks.append({"id": f"odd:{num[0]}:{row(i)}", "field": num[0], "row": row(i), "what": f"Row {row(i)}: {fields[num[0]]['label'].lower()} is {v[i]:,.6g}, but {v.median():,.6g} is usual for this product."})
    good = n[keep].copy()
    good["source_row"] = [row(i) for i in good.index]
    day = good[k["first"]]
    known = int((good.reason_state == "recorded").sum())
    need = good if kind == "downtime" else good[good.rejected > 0] if kind == "inspections" else good[(good.delivered_on.where(good.delivered_on.notna(), good.dispatched_on) > good.promised_on)]
    return {"kind": kind, "rows": len(df), "good": len(good), "refused": int((~keep).sum()), "issues": sorted(issues, key=lambda i: i["row"]), "warnings": sorted(warns, key=lambda i: i["row"]), "corrections": fixes, "approvals": asks, "clean": good, "new_machines": new_machines,
            "reasons": {"needed": len(need), "recorded": int((need.reason_state == "recorded").sum()), "states": {rs.STATES[s]: int(c) for s, c in need.reason_state.value_counts().items()}, "all": known},
            "from": str(day.min().date()) if len(good) else None, "to": str(day.max().date()) if len(good) else None}


def add_machines(db: Session, v: dict) -> int:
    """Called inside the import, after the person agreed. Links the rows to the machines."""
    if not v.get("new_machines"):
        return 0
    have = {(m.plant_id, m.code.lower()): m.id for m in db.scalars(select(Machine))}
    for m in v["new_machines"]:
        if (m["plant_id"], m["code"].lower()) not in have:
            x = Machine(**{k: m[k] for k in ("plant_id", "code", "line", "department")}); db.add(x); db.flush()
            have[(m["plant_id"], m["code"].lower())] = x.id
    v["clean"]["machine_id"] = v["clean"]["_mkey"].map(lambda t: have.get(t) if isinstance(t, tuple) else None)
    return len(v["new_machines"])
