"""Untidy files as plants really send them. Every test starts from the same clean table, so the right answer is always known."""
import io

import numpy as np
import pandas as pd
import pytest

from app.services import ingestion as ing
from app.services import quality as ql

H = ["Date", "Plant", "Product", "Produced Qty", "Planned Qty", "Rejected Qty", "Total Cost", "Target Unit Cost", "Capacity", "Scheduled Hours", "Downtime Hours", "RM Availability %"]


def base(days=45, start="2026-07-01"):
    r, out = np.random.default_rng(3), []
    for p, k in (("Malanpur Plant", 1.0), ("Chengalpattu Plant", 1.1), ("Baddi (Katha) Plant", 1.2)):
        for d in pd.date_range(start, periods=days):
            q = int(r.integers(9000, 11000))
            out.append([d, p, "Cinthol Original", q, 10000, int(r.integers(100, 200)), round(q * 9 * k, 2), 9.5, 12000, 22, round(float(r.uniform(.5, 3)), 2), round(float(r.uniform(88, 97)), 1)])
    return pd.DataFrame(out, columns=H)


def text(d, fmt="%Y-%m-%d"):
    d = d.copy()
    if fmt and str(d.Date.dtype).startswith("datetime"):
        d["Date"] = d.Date.dt.strftime(fmt)
    return d.astype(object)


def book(sheets, header=True):
    o = io.BytesIO()
    with pd.ExcelWriter(o, engine="openpyxl") as w:
        for n, d in sheets.items():
            d.to_excel(w, sheet_name=n, index=False, header=header)
    return o.getvalue()


def look(client, data, name="f.csv", answers=None, **more):
    if isinstance(data, pd.DataFrame):
        data = data.to_csv(index=False).encode()
    u = client.post("/api/uploads", files={"file": (name, data)})
    assert u.status_code == 201, u.text
    u = u.json()
    body = {"mapping": {k: v["column"] for k, v in u["suggestions"].items() if v["level"] != "low"}, "answers": answers or {}, **more}
    r = client.post(f"/api/uploads/{u['upload_id']}/validate", json=body)
    assert r.status_code == 200, r.text
    return u, body, r.json()


def load(client, u, body, name):
    return client.post(f"/api/uploads/{u['upload_id']}/import", json={**body, "dataset_name": name, "data_type": "simulated"})


def rows_of(u_or_id):
    from app.database import SessionLocal
    from app.models import ProductionRecord
    with SessionLocal() as s:
        return [(r.date, r.plant_id, r.produced_qty, r.rejected_qty, r.total_cost, r.downtime_hours, r.material_availability_pct) for r in s.query(ProductionRecord).filter_by(dataset_id=u_or_id)]


def total(client, data, i=2, answers=None, **k):
    """Import and add up one column: 2 production, 3 rejects, 4 cost, 5 downtime."""
    u, b, _ = look(client, data, answers=answers, **k)
    r = load(client, u, b, "messy")
    assert r.status_code == 200, r.text
    return sum(x[i] or 0 for x in rows_of(r.json()["dataset_id"]))


ids = lambda v: {q["id"] for q in v["questions"]}
B = base()
SUM = float(B["Produced Qty"].sum())


def test_a_clean_file_raises_no_question_and_keeps_its_score(client):
    _, _, v = look(client, text(B))
    assert not v["questions"] and not v["notes"] and v["counts"]["valid_rows"] == len(B) and v["quality"]["deductions"] == [] and v["quality"]["score"] == v["quality"]["score_before"]


# ---------------- layout ----------------
def test_title_lines_unit_row_totals_and_notes_are_skipped_and_row_numbers_stay_true(client):
    d = text(B); d.iloc[4, 3] = "abc"
    units = ["dd-mm-yyyy", "", "", "nos", "nos", "nos", "INR", "INR", "nos", "hrs", "hrs", "%"]
    end = [["Grand Total", None, None, SUM] + [None] * 8, ["Prepared by: shift office"] + [None] * 11]
    raw = pd.DataFrame([["Daily production report"] + [None] * 11, [None] * 12, H, units, *d.values.tolist(), *end])
    u, _, v = look(client, book({"S": raw}, header=False), "f.xlsx")
    assert v["counts"]["valid_rows"] == len(B) - 1 and v["quality"]["rows"] == len(B) - 1
    bad = next(i for i in v["issues"] if i["severity"] == "error")
    assert bad["row"] == 4 + 5 and bad["value"] == "abc"                      # the row a person sees in Excel
    n = " ".join(u["notes"])
    assert "headings were found in row 3" in n and "total line" in n and "units" in n and "only a note" in n


def test_repeated_headings_and_a_dated_total_are_not_counted(client):
    d = text(B); parts = []
    for p, g in d.groupby("Plant", sort=False):
        t = [None] * 12; t[0], t[1], t[3] = g.Date.iloc[-1], p, g["Produced Qty"].sum()
        parts += [pd.DataFrame([H], columns=H), g, pd.DataFrame([t], columns=H)]
    x = pd.concat(parts[1:])
    _, _, v = look(client, x)
    assert v["issues_by_code"]["total_row"] == 3 and v["counts"]["valid_rows"] == len(B)
    assert total(client, x) == SUM


def test_sheets_per_plant_are_read_together_and_one_can_be_chosen(client):
    d = text(B)
    f = book({p.split()[0]: g.drop(columns="Plant") for p, g in d.groupby("Plant", sort=False)})
    u, _, v = look(client, f, "f.xlsx")
    assert u["sheet"] == "All sheets together" and u["row_count"] == len(B) and v["counts"]["valid_rows"] == len(B)
    one = client.get(f"/api/uploads/{u['upload_id']}/preview?sheet=Malanpur").json()
    assert one["row_count"] == 45


def test_merged_cells_are_filled_only_after_a_yes(client):
    d = text(B); d.loc[d.Plant.eq(d.Plant.shift()), "Plant"] = None
    u, b, v = look(client, d)
    assert "fill:plant" in v["open_questions"] and load(client, u, b, "x").status_code == 409
    assert total(client, d, answers={"fill:plant": "yes"}) == SUM
    _, _, no = look(client, d, answers={"fill:plant": "no"})
    assert no["counts"]["valid_rows"] == 3


@pytest.mark.parametrize("name,raw", [("f.csv", text(B).to_csv(index=False, sep=";").encode()), ("f.txt", text(B).to_csv(index=False, sep="\t").encode("utf-16")), ("f.xls", text(B).to_html(index=False).encode())])
def test_other_file_formats(client, name, raw):
    _, _, v = look(client, raw, name)
    assert v["counts"]["valid_rows"] == len(B)


def test_one_column_per_day_becomes_one_row_per_day(client):
    w = B.pivot(index=["Plant", "Product"], columns="Date", values="Produced Qty"); w.columns = [c.strftime("%d-%b-%y") for c in w.columns]
    u, _, _ = look(client, book({"S": w.reset_index()}), "f.xlsx")
    assert u["row_count"] == len(B) and "Value" in u["columns"] and "one column per day" in " ".join(u["notes"])


def test_unquoted_commas_never_shift_values_into_other_columns(client):
    L = text(B).to_csv(index=False).splitlines(); c = L[3].split(","); c[3] = c[3][:-3] + "," + c[3][-3:]; L[3] = ",".join(c)
    u, _, v = look(client, "\n".join(L).encode())
    assert v["counts"]["valid_rows"] == len(B) - 1 and "row 4" in " ".join(u["notes"]) and v["intake"]["left_out"] == 1


def test_a_picture_or_program_is_refused(client):
    assert client.post("/api/uploads", files={"file": ("x.csv", bytes(range(256)) * 20)}).status_code == 422
    assert client.post("/api/uploads", files={"file": ("x.xls", b"\x00\x01\x02binary" * 50)}).status_code == 422


# ---------------- dates ----------------
@pytest.mark.parametrize("col", [B.Date.dt.strftime("%m/%d/%Y"), B.Date.dt.strftime("%d/%m/%Y"), B.Date.dt.strftime("%Y%m%d"), (B.Date - pd.Timestamp("1899-12-30")).dt.days, B.Date.dt.strftime("%d.%m.%y"), B.Date.dt.strftime("%d-%b-%y")])
def test_every_date_style_gives_the_same_days(client, col):
    _, _, v = look(client, text(B).assign(Date=col))
    assert v["date_range"] == ["2026-07-01", "2026-08-14"] and v["counts"]["valid_rows"] == len(B)


def test_dates_that_can_be_read_two_ways_are_asked():
    s = lambda *x: pd.Series(x, dtype=object)
    assert ing.date_order(s("07/05/2026", "07/14/2026")) == "month" and ing.date_order(s("05/07/2026", "14/07/2026")) == "day"
    assert ing.date_order(s("14/07/2026", "07/14/2026")) == "mixed" and ing.date_order(s("05/07/2026")) == "open"
    assert ing.parse_dates(s("07/05/2026", "07/14/2026")).dt.month.tolist() == [7, 7]
    assert ing.parse_dates(s(100, 250, 46208)).isna().all()                  # quantities are not dates


def test_days_and_months_swapped_by_excel(client):
    d = text(B, None); d["Date"] = [pd.Timestamp(year=x.year, month=x.day, day=x.month) if x.day <= 12 else x.strftime("%d/%m/%Y") for x in B.Date]
    _, _, v = look(client, book({"S": d}), "f.xlsx")
    assert "date_swapped" in ids(v) and v["date_range"] == ["2026-07-01", "2026-08-14"]


def test_future_and_far_away_dates(client):
    d = text(B); d.loc[3, "Date"], d.loc[9, "Date"] = "2062-07-04", "2025-07-10"
    _, _, v = look(client, d)
    assert v["issues_by_code"]["future_date"] == 1 and v["issues_by_code"]["left_out_by_answer"] == 1 and "lone_dates" in v["open_questions"]
    _, _, v = look(client, d, answers={"lone_dates": "yes"})
    assert v["date_range"][0] == "2025-07-10"


# ---------------- numbers ----------------
def test_number_parser():
    n = lambda *x, **k: ing.parse_numbers(pd.Series(x, dtype=object), **k)
    v, bad = n("1,02,443", "₹ 1,234.50", "(500)", "1200 pcs", "1.2 lakh", "85K", "#DIV/0!", "N.A.", "inf", "1e400", "abc", float("inf"))
    assert v.tolist()[:6] == [102443, 1234.5, -500, 1200, 120000, 85000] and v[6:].isna().all() and bad.tolist() == [False] * 8 + [True] * 4
    assert n("1.234,56", "12,5", "3.000")[0].tolist() == [1234.56, 12.5, 3000]
    assert n("1.234,56", "1,234.56")[1].tolist() == [True, False]             # both styles in one column: the odd one is not guessed
    assert n("2:30", "45 min", "1h 15m", "2 hrs", unit="hours")[0].tolist() == [2.5, .75, 1.25, 2] and n("2 hrs", "1:10", unit="minutes")[0].tolist() == [120, 70]
    assert n("12 MT")[1].all() and n("45 min")[1].all()                       # a unit the column does not have is not guessed


def test_units_in_the_heading_are_asked_and_a_no_is_respected(client):
    d = text(B); d["Total Cost"] = B["Total Cost"] / 1e5; d = d.rename(columns={"Total Cost": "Total Cost (Rs. Lakhs)"})
    want = float(B["Total Cost"].sum())
    assert total(client, d, 4, {"unit:total_cost": "yes"}) == pytest.approx(want)
    u, b, _ = look(client, d, answers={"unit:total_cost": "no"})
    r = load(client, u, b, "lakh kept"); did = r.json()["dataset_id"]
    q = client.get(f"/api/datasets/{did}/quality").json()                     # a wrong answer is still visible in the health score
    assert q["grade"] != "Good" and any("smaller than the target" in i["text"] for i in q["issues"])


def test_units_that_only_other_columns_reveal(client):
    d = text(B); d["Total Cost"] = B["Total Cost"] / 1e5; d["Downtime Hours"] = B["Downtime Hours"] * 60; d.loc[::3, "RM Availability %"] = B["RM Availability %"][::3] / 100
    _, _, v = look(client, d)
    assert {"scale:total_cost", "scale:downtime_hours", "scale:material_availability_pct"} <= set(v["open_questions"])
    e = text(B); e["Produced Qty"] = B["Produced Qty"] / 1000; e["Rejected Qty"] = B["Rejected Qty"] / 1000
    a = {"scale:produced_qty": "yes", "scale:rejected_qty": "yes"}
    assert total(client, e, 2, a) == pytest.approx(SUM) and total(client, e, 3, a) == pytest.approx(B["Rejected Qty"].sum())


def test_typing_errors_are_asked_not_corrected(client):
    d = text(B); d.loc[5, "Produced Qty"] = int(B["Produced Qty"][5]) * 10; d.loc[8, "Produced Qty"] = "1O1l0"; d.loc[20, "Total Cost"] = B["Total Cost"][20] / 10
    u, b, v = look(client, d)
    assert set(v["open_questions"]) == {"far:produced_qty", "letters:produced_qty", "far:total_cost"} and load(client, u, b, "x").status_code == 409
    _, _, v = look(client, d, answers={"far:produced_qty": "yes", "letters:produced_qty": "yes", "far:total_cost": "yes"})
    assert v["counts"]["valid_rows"] == len(B)


def test_a_bad_optional_cell_does_not_cost_the_day(client):
    d = text(B); d.loc[:9, "Downtime Hours"] = "broken"; d.loc[10:14, "Total Cost"] = "#REF!"
    _, _, v = look(client, d, answers={"unreadable": "yes"})
    assert v["counts"]["valid_rows"] == len(B) and v["issues_by_code"]["unreadable_cell"] == 10
    _, _, v = look(client, d, answers={"unreadable": "no"})
    assert v["counts"]["valid_rows"] == len(B) - 10 and v["intake"]["production_left_out"] > .05


# ---------------- names ----------------
def test_misspelt_plants_are_matched_after_a_yes_and_never_created_by_accident(client):
    d = text(B); d.loc[[1, 2, 3], "Plant"] = ["MALANPUR PLANT", "Malnpur Plant", "Mlanpur plnt"]
    before = len(client.get("/api/plants").json())
    u, b, v = look(client, d, create_missing_master=True)
    assert v["open_questions"] == ["names:plant"] and load(client, u, b, "x").status_code == 409
    assert total(client, d, answers={"names:plant": "yes"}, create_missing_master=True) == SUM
    assert len(client.get("/api/plants").json()) == before
    _, _, v = look(client, d)
    assert v["issues_by_code"].get("unknown_plant") is None or not v["can_import"] or v["open_questions"]


def test_numbers_in_names_must_be_equal():
    from app.services import cleaning as cl
    std = pd.DataFrame({"plant": ["Unit Works 2"], "_row": [2]})
    q = cl.Asks({})
    assert cl.names(std, "plant", pd.Series(["unit works 2"]), {"unit works 1": 1}, {1: "Unit Works 1"}, False, q).tolist() == ["unit works 2"] and not q.items


def test_columns_without_useful_headings_are_found_by_their_values(client):
    d = text(B); d.columns = [f"Column{i}" for i in range(12)]
    s = client.post("/api/uploads", files={"file": ("f.csv", d.to_csv(index=False).encode())}).json()["suggestions"]
    assert (s["date"]["column"], s["plant"]["column"], s["product"]["column"]) == ("Column0", "Column1", "Column2") and "produced_qty" not in s


# ---------------- repeated rows ----------------
def shifts():
    out = []
    for s, w in (("A", .5), ("B", .3), ("C", .2)):
        e = text(B); e.insert(1, "Shift", s)
        for c in ("Produced Qty", "Rejected Qty", "Total Cost", "Downtime Hours"):
            e[c] = (B[c] * w).round(4)
        e["Scheduled Hours"] = 8
        out.append(e)
    return pd.concat(out)


def test_shifts_are_added_up_and_daily_capacity_is_not(client):
    u, b, v = look(client, shifts())
    assert v["open_questions"] == ["same_day"] and "per shift" in v["questions"][0]["what"]
    r = load(client, u, {**b, "answers": {"same_day": "yes"}}, "shifts").json()
    x = rows_of(r["dataset_id"])
    assert len(x) == len(B) and sum(y[2] for y in x) == pytest.approx(SUM) and sum(y[5] for y in x) == pytest.approx(B["Downtime Hours"].sum(), rel=1e-3)
    from app.database import SessionLocal
    from app.models import ProductionRecord
    with SessionLocal() as s:
        one = s.query(ProductionRecord).filter_by(dataset_id=r["dataset_id"]).first()
        assert one.capacity_available == 12000 and one.scheduled_hours == 24
    _, _, v = look(client, shifts(), answers={"same_day": "no"})
    assert v["counts"]["valid_rows"] == len(B) and v["issues_by_code"]["duplicate_in_file"] == 2 * len(B)


def test_plain_copies_are_dropped_and_corrections_are_asked(client):
    d = text(B)
    _, _, v = look(client, pd.concat([d, d.iloc[:6]]))
    assert v["issues_by_code"]["duplicate_in_file"] == 6 and not v["questions"] and v["quality"]["deductions"] == []
    late = d.iloc[:6].copy(); late["Produced Qty"] = 9999
    x = pd.concat([d, late])
    assert total(client, x, answers={"sent_again": "yes"}) == SUM - B["Produced Qty"][:6].sum() + 6 * 9999 and total(client, x, answers={"sent_again": "no"}) == SUM


# ---------------- health score ----------------
def test_the_score_counts_what_was_left_out(client):
    d = text(B); d.loc[d.index[:27], "Produced Qty"] = -5
    u, b, v = look(client, d)
    assert v["quality"]["score"] < v["quality"]["score_before"] - 15 and any("could not be used" in x["text"] for x in v["quality"]["deductions"])
    did = load(client, u, b, "a fifth missing").json()["dataset_id"]
    q = client.get(f"/api/datasets/{did}/quality").json()                     # the same after the import, not only during it
    assert any("could not be used" in x["text"] for x in q["deductions"])


def test_the_score_sees_another_unit_and_a_stuck_meter():
    d = base(60).rename(columns=dict(zip(H, ["date", "plant", "product", "produced_qty", "planned_qty", "rejected_qty", "total_cost", "target_unit_cost", "capacity_available", "scheduled_hours", "downtime_hours", "material_availability_pct"])))
    ok = ql.quality_report(d)
    a = d.copy(); m = a.plant.str.startswith("Baddi"); a[["produced_qty", "rejected_qty"]] = a[["produced_qty", "rejected_qty"]].astype(float); a.loc[m, ["produced_qty", "rejected_qty"]] /= 12
    r = ql.quality_report(a)
    assert r["score"] <= ok["score"] - 30 and any("Baddi" in i["text"] and "another unit" in i["text"] for i in r["issues"]) and next(c for c in r["conclusions"] if c["feature"].startswith("Cost comparison"))["status"] == "not possible"
    s = d.copy(); s.loc[s.index[m][:40], "downtime_hours"] = 1.5
    assert any("meter" in i["text"] for i in ql.quality_report(s)["issues"]) and not ok["deductions"]


def test_a_plant_in_another_unit_is_asked(client):
    d = text(B); m = B.Plant.str.startswith("Baddi")
    d["Produced Qty"] = np.where(m, B["Produced Qty"] / 12, B["Produced Qty"]); d["Rejected Qty"] = np.where(m, B["Rejected Qty"] / 12, B["Rejected Qty"])
    _, _, v = look(client, d)
    assert [q for q in v["open_questions"] if q.startswith("plant_unit:")] and "Baddi" in " ".join(q["what"] for q in v["questions"])


def test_answers_are_written_down_with_the_person(client):
    u, b, _ = look(client, shifts(), answers={"same_day": "yes"})
    assert load(client, u, b, "logged").status_code == 200
    got = client.get(f"/api/uploads/{u['upload_id']}/corrections").json()
    assert any(c["rule"] == "answered by a person" and c["corrected"].startswith("Add them up") for c in got)


# ---------------- the other importers ----------------
def biz(client, kind, d, ds, approved=(), name="f.csv"):
    data = d if isinstance(d, bytes) else d.to_csv(index=False).encode()
    uid = client.post("/api/uploads", files={"file": (name, data)}).json()["upload_id"]
    s = client.get(f"/api/business-data/{kind}/{uid}").json()["suggestions"]
    b = {"mapping": {f: v["column"] for f, v in s.items() if v["level"] != "low"}, "dataset_id": ds, "approved": list(approved)}
    return uid, b, client.post(f"/api/business-data/{kind}/{uid}/check", json=b).json()


def stops():
    t = pd.date_range("2026-07-01 08:00", periods=30, freq="D")
    return pd.DataFrame({"Downtime event ID": [f"MX-{i}" for i in range(30)], "Plant": "Malanpur Plant", "Machine ID": "MLP-PK-01", "Start": t.strftime("%m/%d/%Y %H:%M"), "Duration (minutes)": ["45 min" if i % 2 else "1:15" for i in range(30)], "Primary reason": "Mechanical failure"})


def test_stoppages_with_american_dates_clock_times_and_title_lines(client):
    ds = client.get("/api/datasets").json()[0]["id"]
    d = stops(); raw = pd.DataFrame([["Breakdown register"] + [None] * 5, list(d.columns), *d.values.tolist()])
    _, _, v = biz(client, "downtime", book({"S": raw}, header=False), ds, name="f.xlsx")
    assert v["good"] == 30 and (v["from"], v["to"]) == ("2026-07-01", "2026-07-30") and any("month first" in n for n in v["notes"])


def test_a_logbook_without_numbers_and_with_misspelt_plants(client):
    ds = client.get("/api/datasets").json()[0]["id"]
    d = stops().drop(columns="Downtime event ID"); d.loc[[2, 3], "Plant"] = "Malnpur Plant"
    uid, b, v = biz(client, "downtime", d, ds)
    assert v["good"] == 0 and {a["id"] for a in v["approvals"]} == {"make_ids", "names:plant"}
    assert client.post(f"/api/business-data/downtime/{uid}/import", json=b).status_code in (409, 422)
    _, _, v = biz(client, "downtime", d, ds, ["make_ids"])
    assert v["good"] == 28                                                   # the misspelt ones stay out until someone agrees
    _, _, v = biz(client, "downtime", d, ds, ["make_ids", "names:plant"])
    assert v["good"] == 30
    twice = pd.concat([d, d.iloc[:4]])
    _, _, v = biz(client, "downtime", twice, ds, ["make_ids", "names:plant"])
    assert v["good"] == 30 and v["issues_by_code"]["duplicate"] == 4


def test_broken_optional_cells_in_inspections_are_empty_not_refused(client):
    ds = client.get("/api/datasets").json()[0]["id"]
    d = pd.DataFrame({"Quality event ID": [f"QX-{i}" for i in range(20)], "Plant": "Malanpur Plant", "Product": "Cinthol Original", "Inspected at": "2026-08-01 10:00", "Units inspected": 1000, "Units rejected": 10, "Rework quantity": ["#DIV/0!" if i % 2 else "N.A." for i in range(20)]})
    _, _, v = biz(client, "inspections", d, ds)
    assert v["good"] == 20
