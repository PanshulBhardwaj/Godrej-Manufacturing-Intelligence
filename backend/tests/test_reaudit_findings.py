"""One test for each defect found by the second, independent audit of 31 December 2026. Expected figures are worked out by hand from tests/small.py:
two plants that each make 2,000 units a day of each product, at 10 and 12 rupees a unit; 50 days of records; Monday 3 January 2028."""
from datetime import date

import pytest
from sqlalchemy import delete, func, select, update

from app import models as m
from app.database import SessionLocal
from app.services import access, bizdata
from app.services import allocation as al
from app.services import analytics as an
from app.services import decisions as dc
from app.services import demand as dm
from app.services import disrupt, impact
from app.services import ingestion as ing
from app.services import invest as iv
from app.services import maximise as mx
from app.services import optimize as op
from app.services import profit as pf
from app.services import roi, savings, scenarios
from app.services import recommend as rc
from app.services import strategy as st
from tests.small import MON, D, Small, freeze


@pytest.fixture
def w(client, monkeypatch):
    freeze(monkeypatch)
    s = Small()
    yield s
    s.remove()


def records(w, plant=None, **v):
    with SessionLocal() as db:
        q = update(m.ProductionRecord).where(m.ProductionRecord.dataset_id == w.ds)
        db.execute((q.where(m.ProductionRecord.plant_id == plant) if plant else q).values(**v)); db.commit()


def limit(w, n):
    with SessionLocal() as db:
        db.execute(update(m.Plant).where(m.Plant.id.in_((w.a, w.b))).values(registered_capacity_units_per_day=n)); db.commit()


def ask(w, qty, days=11, **k):
    return {"dataset_id": w.ds, "product_id": w.p1, "quantity": qty, "start_date": MON, "deadline": MON + D(days), "objective": "cost", **k}


def decision(db, w, title="Cut labour cost on Small Soap at Small Works B", expected=500_000, status="approved", dataset=None, category="labour"):
    d = m.Decision(title=title, category=category, dataset_id=dataset or w.ds, data_class="actual", status=status, expected_saving=expected, evidence={"period": "2027-01-01 to 2027-12-31"}, history=[])
    db.add(d); db.commit()
    return d


# ---------------- savings ----------------
def test_the_figure_of_finance_replaces_the_reported_one(client, w):
    with SessionLocal() as db:
        d = decision(db, w)
        dc.move(db, d, "completed", "ann", None, actual_saving=500_000)
        s = savings.stages(db, an.Filters(dataset_id=w.ds))["stages"][3]
        assert s["value"] == 500_000 and "not verified" in s["text"]
        roi.verify(db, d, "finance", baseline_cost=1_000_000, actual_cost=900_000, implementation_cost=150_000, period_from=date(2027, 1, 1), period_to=date(2027, 12, 31), evidence="Ledger December 2027")
        s = savings.stages(db, an.Filters(dataset_id=w.ds))["stages"][3]
        assert s["value"] == 100_000 and "verified by finance" in s["text"]
        t = dc.overview(db, dataset_id=w.ds)["stats"]
        assert t["realised"] == 100_000 and t["success_rate"] == 0             # a fifth of what was expected


def test_approved_savings_on_the_same_product_are_not_counted_twice(client, w):
    """B makes 2,000 a day at 12 instead of 10 rupees. Moving all of it saves 200,000 in 50 days, 1,460,000 a year. After that, cheaper labour for it at B saves nothing."""
    records(w, capacity_available=4000); records(w, w.a, labor_cost=4000); records(w, w.b, labor_cost=8000); limit(w, 10_000)
    q = f"dataset_id={w.ds}&product_id={w.p1}"
    for x in client.get(f"/api/profit/opportunities?{q}").json()["items"]:
        d = client.post(f"/api/decisions?{q}", json={"opportunity_id": x["id"], "title": x["title"]}).json()
        assert client.post(f"/api/decisions/{d['id']}/move", json={"status": "approved"}).status_code == 200
    with SessionLocal() as db:
        s = savings.stages(db, an.Filters(dataset_id=w.ds))["stages"][2]
        assert s["count"] == 2 and s["value"] == pytest.approx(1_460_000)
        assert dc.overview(db, dataset_id=w.ds)["stats"]["expected_open"] == pytest.approx(1_460_000)


def test_the_decisions_page_adds_money_of_one_dataset_only(client, w):
    with SessionLocal() as db:
        other = db.scalar(select(m.Dataset.id).where(m.Dataset.id != w.ds))
        decision(db, w); x = decision(db, w, dataset=other, expected=9_000_000)
        try:
            assert client.get(f"/api/decisions?dataset_id={w.ds}").json()["stats"]["expected_open"] == pytest.approx(500_000)
        finally:
            db.delete(x); db.commit()


# ---------------- stock ----------------
@pytest.mark.parametrize("coming, status, ends", [([], "urgent", 10), ([(5, 10)], "urgent", 11), ([(5, 150), (20, 200)], "ok or order", 45), ([(5, 10), (20, 5000)], "urgent", 11)])
def test_a_delivery_helps_only_for_as_long_as_it_lasts(client, w, coming, status, ends):
    """100 units, 10 used a day, 30 days to restock."""
    last = MON - D(1)
    with SessionLocal() as db:
        for day, units in ((last - D(30), 400), (last, 100)):
            db.add(m.StockRecord(dataset_id=w.ds, date=day, item="Powder", units=units, unit_value=5))
        db.add(m.PurchaseRecord(dataset_id=w.ds, order_date=last - D(90), promised_date=last - D(60), received_date=last - D(60), supplier="S", material="Powder", quantity=300, unit_price=5))
        for due, units in coming:
            db.add(m.PurchaseRecord(dataset_id=w.ds, order_date=last - D(5), promised_date=last + D(due), supplier="S", material="Powder", quantity=units, unit_price=5))
        db.commit()
        i = dm.stock(db, w.ds)["items"][0]
        assert i["status"] in status and i["runs_out"] == str(last + D(ends))
        db.execute(delete(m.StockRecord).where(m.StockRecord.dataset_id == w.ds)); db.execute(delete(m.PurchaseRecord).where(m.PurchaseRecord.dataset_id == w.ds)); db.commit()


# ---------------- recommendations ----------------
def test_the_fastest_split_starts_after_the_booked_work(client, w):
    """A is busy for 5 days with 10,000 units. B makes 8,000 in 4 days."""
    w.approve(client, 10_000)
    with SessionLocal() as db:
        r = op.optimize(db, ask(w, 8000, objective="time"), persist=False)
        assert {a["plant_id"]: a["quantity"] for a in r["allocation"] if a["quantity"]} == {w.b: 8000} and r["plan"]["working_days"] == 4
        r = op.optimize(db, ask(w, 6000, objective="time", outages=[{"plant_id": w.b, "start_date": MON, "end_date": MON + D(5), "remaining_output_pct": 0}]), persist=False)
        assert r["plan"]["working_days"] == 7                                 # by day 7: 4,000 at A (days 6 and 7) and 2,000 at B (day 7)


def test_the_comparison_says_what_it_does_not_count(client, w):
    """At A a fifth is rejected, so a good unit costs 12.50 there and 12 at B, although each unit made costs 10."""
    records(w, w.a, rejected_qty=400)
    with SessionLocal() as db:
        r = rc.recommend(db, ask(w, 1000), persist=False)
        rows = {x["plant_id"]: x for x in r["ranking"]}
        assert rows[w.a]["est_good_unit_cost"] == pytest.approx(12.5) and rows[w.b]["est_good_unit_cost"] == pytest.approx(12)
        assert not any("Lowest cost" in t for t in rows[w.a]["advantages"]) and any("Lowest cost" in t for t in rows[w.b]["advantages"])
        assert any("rejects" in t and "freight" in t for t in r["notices"])
        if r["recommended"]["plant_id"] == w.a:
            assert any("Small Works B" in t and "12.00" in t for t in r["notices"])


def test_a_plan_says_what_only_orders_counts_when_lines_are_set_up(client, w):
    with SessionLocal() as db:
        k = ask(w, 4000, days=6)
        assert not any("lines" in t for t in rc.recommend(db, k, persist=False)["notices"])
    w.lines(client)
    with SessionLocal() as db:
        assert any("lines" in t and "Orders" in t for t in rc.recommend(db, k, persist=False)["notices"])
        assert any("lines" in t and "Orders" in t for t in op.optimize(db, k, persist=False)["notices"])


def test_a_stopped_plant_leaves_its_approved_work_behind(client, w):
    w.approve(client, 10_000)
    out = [{"plant_id": w.a, "start_date": MON, "end_date": MON + D(5), "remaining_output_pct": 0}]
    with SessionLocal() as db:
        r = scenarios.outage_scenario(db, ask(w, 1000, outages=out))
        assert r["displaced"] == {"orders": 1, "units": 10_000} and r["tone"] == "warn" and "10,000" in r["verdict"]
        r = scenarios.outage_scenario(db, ask(w, 1000, outages=[{**out[0], "plant_id": w.b}]))
        assert r["displaced"] == {"orders": 0, "units": 0}


# ---------------- the whole network ----------------
def test_more_sales_are_not_credited_to_the_better_split(client, w):
    """Moving B's 2,000 a day of both products to A saves 2 x 2,000 x 2 rupees a day: 2,920,000 a year. Selling a quarter more earns extra, but that is not the plan."""
    records(w, capacity_available=4000); limit(w, 10_000)
    with SessionLocal() as db:
        f = an.Filters(dataset_id=w.ds)
        r = mx.run(db, f)
        assert r["gain"] == pytest.approx(2_920_000) == r["gain_split"] and r["gain_volume"] == pytest.approx(0, abs=1)
        r = mx.run(db, f, growth=.25)
        assert r["gain_split"] == pytest.approx(2_920_000) and r["gain_volume"] == pytest.approx(r["gain"] - 2_920_000) and r["gain_volume"] > 1e6


def test_spare_units_fit_the_whole_plant(client, w):
    """Each plant makes 4,000 of its 4,500 a day, so 500 a day are free there: 1,000 for the two together, 365,000 a year, not 1,460,000."""
    records(w, capacity_available=4000); limit(w, 4500)
    with SessionLocal() as db:
        assert [r["spare_units"] for r in st.growth(db, an.Filters(dataset_id=w.ds))["rows"]] == pytest.approx([365_000, 365_000])


# ---------------- investments, downtime, more demand ----------------
def test_the_budget_pays_for_the_working_capital_too():
    o = {"name": "A", "type": "other", "capex": 100.0, "saving": 100.0, "working_capital": 50.0}
    terms = {"years": 3, "rate": .1, "tax": 0.0}
    assert iv.evaluate([o], {**terms, "budget": 120.0})["portfolio"]["names"] == []
    p = iv.evaluate([o], {**terms, "budget": 160.0})["portfolio"]
    assert p["names"] == ["A"] and p["spent"] == 150 and p["left"] == 10


def test_capacity_used_counts_the_limit_of_the_whole_plant(client, w):
    """4,000 made of 4,500 a day is 89%, although each line is only half full."""
    records(w, capacity_available=4000); limit(w, 4500)
    with SessionLocal() as db:
        x = iv.starting_points(db, an.Filters(dataset_id=w.ds))
        assert [p["used"] for p in x["plants"]] == pytest.approx([4000 / 4500] * 2) and all(p["capacity"] == pytest.approx(4500 * 365) for p in x["plants"])
        assert [p["used"] for p in x["products"]] == pytest.approx([4000 / 5000] * 2)          # 4,000 made at the two plants, and room for 500 more at each


def test_lost_output_would_have_had_rejects_too(client, w):
    """A fifth of what A makes is rejected: 0.8 x 50 - 10 = 30 rupees for each unit made, not 40."""
    records(w, w.a, rejected_qty=400)
    with SessionLocal() as db:
        t = impact.unit_table(db, pf._load(db, an.Filters(dataset_id=w.ds))[2])
        assert t[t.plant_id == w.a].margin.tolist() == pytest.approx([30, 30]) and t[t.plant_id == w.b].margin.tolist() == pytest.approx([38, 38])


def test_more_demand_is_not_called_a_problem_that_costs_money(client, w):
    """5,000 more units: 50,000 to make and 5 more trucks at 1,000. They sell for 250,000."""
    w.approve(client, 10_000)
    with SessionLocal() as db:
        s = disrupt.compare(db, w.ds, [{"name": "x", "cases": [{"type": "demand", "percent": 50}], "allow_overtime": False, "extra_days": 0}], "me", False)["scenarios"][0]
        assert s["cost_change"] == pytest.approx(55_000) and s["sales_change"] == pytest.approx(250_000)
        assert "problem costs" not in s["text"] and "55,000" in s["text"] and ("2.50 lakh" in s["text"] or "2,50,000" in s["text"] or "250,000" in s["text"])


# ---------------- dates of the split tool ----------------
def book(w, plant, units, end):
    with SessionLocal() as db:
        o = m.CustomerOrder(dataset_id=w.ds, product_id=w.p1, destination_id=w.city, quantity=units, start_date=MON, status="approved")
        db.add(o); db.flush(); db.add(m.OrderAllocation(order_id=o.id, plant_id=plant, units=units, production_end=end)); db.commit()


def test_a_booking_and_an_outage_together_do_not_lose_a_day_twice(client, w):
    """A: 5 days x 2,000, less 1,000 booked, less half of Monday, is exactly 8,000 by Friday 7 January."""
    book(w, w.a, 1000, MON)
    with SessionLocal() as db:
        r = op.optimize(db, ask(w, 8000, days=4, outages=[{"plant_id": w.a, "start_date": MON, "end_date": MON, "remaining_output_pct": 50}]), persist=False)
    assert r["status"] == "optimal" and {a["plant_id"]: a["quantity"] for a in r["allocation"] if a["quantity"]} == {w.a: 8000} and r["plan"]["completion"] == "2028-01-07"


def test_the_earliest_date_is_one_that_works(client, w):
    """A has 5,000 booked for Monday 10 January, so it has 7 x 2,000 - 5,000 = 9,000 free by Friday; with 10,000 at B that is 19,000. On Saturday B has 12,000."""
    book(w, w.a, 5000, MON + D(7))
    with SessionLocal() as db:
        r = op.optimize(db, ask(w, 19_500, days=4), persist=False)
        assert r["status"] == "infeasible" and r["shortfall"] == pytest.approx(500) and r["earliest_completion"] == "2028-01-08"
        assert op.optimize(db, ask(w, 19_500, days=5), persist=False)["plan"]["completion"] == "2028-01-08"


def test_no_plan_of_the_split_tool_ends_after_its_deadline(client, w):
    import random
    rnd, n = random.Random(5), 0
    for case in range(60):
        w.clear(); limit(w, rnd.choice([1500, 2500, 5000]))
        for _ in range(rnd.randint(1, 3)):
            book(w, rnd.choice([w.a, w.b]), rnd.randint(300, 5000), MON + D(rnd.choice([0, 1, 4, 7, 11])))
        out = [{"plant_id": rnd.choice([w.a, w.b]), "start_date": MON + D(s := rnd.randint(0, 5)), "end_date": MON + D(s + rnd.randint(0, 2)), "remaining_output_pct": rnd.choice([0, 30, 50])}]
        days = rnd.choice([4, 5, 9, 11])
        with SessionLocal() as db:
            for goal in ("cost", "time"):
                r = op.optimize(db, ask(w, rnd.randint(500, 15_000), days=days, outages=out, objective=goal, _skip_alternatives=True), persist=False)
                if r["plan"] if r["status"] == "optimal" else None:
                    n += 1; assert r["plan"]["completion"] <= str(MON + D(days)), (case, goal)
                elif r.get("earliest_completion"):
                    assert r["earliest_completion"] > str(MON + D(days)), (case, goal)
    assert n > 40


# ---------------- imports ----------------
MAP = {"plant": "Plant", "date": "Date", "product": "Product", "produced_qty": "Production"}


def new_file(client, first, n=3):
    t = "Plant,Date,Product,Production\n" + "".join(f"Small Works A,{first + D(i)},Small Soap,500\n" for i in range(n))
    return client.post("/api/uploads", files={"file": ("x.csv", t.encode())}).json()["upload_id"]


def put_in(client, w, uid):
    return client.post(f"/api/uploads/{uid}/import", json={"mapping": MAP, "dataset_name": "", "append_to_dataset_id": w.ds, "data_type": "simulated"})


def test_a_file_is_read_before_others_have_to_wait_and_read_again_if_the_data_changed(client, w, monkeypatch):
    first, real, calls = MON - D(300), ing.validate, []
    uid = new_file(client, first)

    def slow(*a, **k):
        v = real(*a, **k)
        calls.append(1)
        if len(calls) == 1:                      # while the file is being read, someone else approves an order and adds the first day
            with SessionLocal() as other:
                al.reserve(other, w.ds)
                other.add(m.ProductionRecord(dataset_id=w.ds, plant_id=w.a, product_id=w.p1, date=first, produced_qty=500)); other.commit()
        return v
    monkeypatch.setattr(ing, "validate", slow)
    r = put_in(client, w, uid)
    assert r.status_code == 200 and r.json()["imported"] == 2 and len(calls) == 2


def test_an_import_is_stored_completely_or_not_at_all(client, w, monkeypatch):
    first, real = MON - D(300), bizdata.add_version
    uid = new_file(client, first)
    R, V = m.ProductionRecord, m.DatasetVersion
    count = lambda db: db.scalar(select(func.count(R.id)).where(R.dataset_id == w.ds, R.date < MON - D(200)))

    def broken(*a, **k):
        raise RuntimeError("power cut")
    monkeypatch.setattr(bizdata, "add_version", broken)
    with pytest.raises(RuntimeError):
        put_in(client, w, uid)
    with SessionLocal() as db:
        assert count(db) == 0 and db.get(m.UploadBatch, uid).status != "imported"
    monkeypatch.setattr(bizdata, "add_version", real)
    assert put_in(client, w, uid).status_code == 200                  # and the same file can be tried again
    with SessionLocal() as db:
        assert count(db) == 3 and db.scalar(select(func.count(V.id)).where(V.dataset_id == w.ds)) == 1


# ---------------- approvals, orders and decisions ----------------
def test_the_two_person_rule_holds_for_orders_from_the_inbox(client, w, monkeypatch):
    oid = w.propose(client, 1000)["id"]
    with SessionLocal() as db:
        o = db.get(m.CustomerOrder, oid); o.request = {k: v for k, v in o.request.items() if k != "made_by"}
        db.add(m.OrderInbox(source="form", dedupe_key=f"two-{oid}", dataset_id=w.ds, raw={}, status="recommended", order_id=oid, created_by="Meera")); db.commit()
    real = access.get_policy
    monkeypatch.setattr(access, "get_policy", lambda db: {**real(db), "enabled": True, "two_person": True})
    with SessionLocal() as db:
        try:
            with pytest.raises(an.ApiError) as e:
                al.approve_order(db, db.get(m.CustomerOrder, oid), "Meera")
            assert e.value.code == "second_person"
            assert al.approve_order(db, db.get(m.CustomerOrder, oid), "Ravi")["plan"]
        finally:
            db.rollback(); db.execute(delete(m.OrderInbox).where(m.OrderInbox.order_id == oid)); db.commit()


def test_a_cancelled_order_keeps_no_saving_and_a_finished_one_keeps_its_decision(client, w):
    def make():
        oid = w.approve(client, 1000)["id"]
        with SessionLocal() as db:
            return oid, db.scalar(select(m.Decision.id).where(m.Decision.order_id == oid))
    end = lambda oid, s: client.post(f"/api/orders/{oid}/status", json={"status": s, "reason": "test"})
    oid, did = make()
    assert client.post(f"/api/decisions/{did}/move", json={"status": "completed", "actual_saving": 5}).status_code == 200
    assert end(oid, "cancelled").status_code == 200
    with SessionLocal() as db:
        assert db.get(m.Decision, did).status == "cancelled" and savings.stages(db, an.Filters(dataset_id=w.ds))["stages"][3]["value"] is None
    oid, did = make()
    assert end(oid, "completed").status_code == 200
    r = client.post(f"/api/decisions/{did}/move", json={"status": "cancelled", "reason": "x"})
    assert r.status_code == 409 and "finished" in r.json()["error"]["message"]
    oid, did = make()
    assert client.post(f"/api/decisions/{did}/move", json={"status": "completed", "actual_saving": 5}).status_code == 200
    with SessionLocal() as db:
        roi.verify(db, db.get(m.Decision, did), "finance", baseline_cost=100, actual_cost=90, period_from=date(2027, 12, 1), period_to=date(2027, 12, 31), evidence="Ledger December 2027")
    assert end(oid, "cancelled").status_code == 409                    # finance has seen the money, so the work was done


def test_a_report_is_not_mailed_again_after_a_crash(client, w, monkeypatch):
    from app.services import assistant as A, automation, integrations, workflows_ops as W
    sent = []
    monkeypatch.setattr(integrations, "mail_settings", lambda db: {"enabled": True, "ready": True, "to": ["a@example.com"]})
    monkeypatch.setattr(integrations, "send", lambda db, s, b: sent.append(s) or 1)
    rep = {"headline": "h", "numbers": [], "findings": [], "dataset": "d", "data_type": "actual"}
    with SessionLocal() as db:
        c = automation.Ctx(db=db, run_id=987_654, dataset_id=w.ds, config={}, input={}, out={"report": {"report": rep}, "collect": {"name": "Daily"}})
        W.ex_mail(c)
        with pytest.raises(A.NotNeeded):       # the step starts again, because the computer stopped before its result was saved
            W.ex_mail(c)
        assert len(sent) == 1
        db.execute(delete(m.AuditLog).where(m.AuditLog.action == "report_mail")); db.commit()


# ---------------- automations ----------------
def runs(db, key, n, **k):
    out = []
    for i in range(n):
        r = m.AutomationRun(automation=key, trigger="manual", dedupe_key=f"re-{key}-{i}-{id(out)}", status="queued", **k); db.add(r); db.flush(); out.append(r.id)
    db.commit()
    return out


def test_two_servers_never_run_one_automation_together(client):
    import threading
    from app.services import automation as au
    a, b, both = au.Engine(), au.Engine(), 0
    with SessionLocal() as db:
        db.execute(update(m.AutomationRun).where(m.AutomationRun.status.in_(("queued", "running"))).values(status="failed")); db.commit()
    for _ in range(25):
        with SessionLocal() as db:
            ids = runs(db, "stock_watch", 2)
        gate, got = threading.Barrier(2), []

        def go(e):
            gate.wait(); got.append(e._claim(au.now_utc()))
        ts = [threading.Thread(target=go, args=(e,)) for e in (a, b)]
        [t.start() for t in ts]; [t.join() for t in ts]
        both += None not in got
        assert any(x in ids for x in got)
        with SessionLocal() as db:
            db.execute(delete(m.AutomationRun).where(m.AutomationRun.id.in_(ids))); db.commit()
    assert both == 0


def test_orders_that_wait_do_not_hold_up_other_events(client, w):
    from app.services import automation as au
    E = m.AutomationEvent
    with SessionLocal() as db:
        a = db.get(m.Automation, "order_processing"); was = a.enabled; a.enabled = False
        db.add_all([E(type="order.received", dedupe_key=f"re-wait-{i}", dataset_id=w.ds, payload={"inbox_id": -1}) for i in range(501)]); db.flush()
        x = E(type="stock.imported", dedupe_key="re-late", dataset_id=w.ds, payload={}); db.add(x); db.commit(); xid = x.id
        try:
            au.Engine()._events(db)
            db.expire_all()
            assert db.get(E, xid).processed_at is not None
            assert db.scalar(select(func.count(E.id)).where(E.dedupe_key.like("re-wait-%"), E.processed_at.is_(None))) == 501       # and no order is lost
        finally:
            db.execute(delete(m.AutomationStep).where(m.AutomationStep.run_id.in_(select(m.AutomationRun.id).where(m.AutomationRun.dataset_id == w.ds))))
            db.execute(delete(E).where(E.dedupe_key.like("re-%"))); db.execute(delete(m.AutomationRun).where(m.AutomationRun.dataset_id == w.ds))
            db.get(m.Automation, "order_processing").enabled = was; db.commit()


def test_an_order_is_not_submitted_after_its_run_was_given_up(client, w):
    from app.services import automation as au, workflows as W
    with SessionLocal() as db:
        rid = runs(db, "order_processing", 1, dataset_id=w.ds)[0]
        db.execute(update(m.AutomationRun).where(m.AutomationRun.id == rid).values(status="failed"))
        o = m.OrderInbox(source="form", dedupe_key=f"late-{rid}", dataset_id=w.ds, raw={}); db.add(o); db.commit(); oid = o.id
        try:
            with pytest.raises(an.ApiError):
                W.submit(au.Ctx(db=db, run_id=rid, dataset_id=w.ds, config={}, input={}, out={"read": {"inbox_id": oid, "questions": ["When?"]}}))
            db.rollback(); assert db.get(m.OrderInbox, oid).status == "received"
        finally:
            db.execute(delete(m.OrderInbox).where(m.OrderInbox.id == oid)); db.execute(delete(m.AutomationRun).where(m.AutomationRun.id == rid)); db.commit()


# ---------------- small holes ----------------
def test_a_plant_needs_a_name_and_a_status_and_a_planned_one_is_checked(client):
    p = client.post("/api/master/plants", json={"code": "PL-1", "name": "Planned Works", "status": "Planned"}).json()
    try:
        patch = lambda **b: client.patch(f"/api/master/plants/{p['id']}", json=b).status_code
        assert patch(status=None) == 422 and patch(name=None) == 422 and patch(status="Operational") == 422 and patch(location=None) == 200
    finally:
        with SessionLocal() as db:
            db.execute(delete(m.Plant).where(m.Plant.id == p["id"])); db.commit()


def test_only_a_price_makes_a_price_real(client, w):
    with SessionLocal() as db:
        db.execute(update(m.ProductEconomics).where(m.ProductEconomics.product_id == w.p1).values(net_selling_price=None, data_class="simulated")); db.commit()
    label = lambda **b: (client.put(f"/api/products/{w.p1}/economics", json=b).status_code, SessionLocal().get(m.ProductEconomics, w.p1).data_class)
    assert label(units_per_truck=900) == (200, "simulated") and label(net_selling_price=50) == (200, "actual")


def test_an_order_file_with_macros_is_refused_like_any_other(client, w):
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/workbook.xml", "<x/>"); z.writestr("xl/vbaProject.bin", "x")
    send = lambda url: client.post(url, files={"file": ("o.xlsx", b.getvalue())})
    one, two = send("/api/uploads"), send(f"/api/order-inbox/upload?dataset_id={w.ds}")
    assert one.status_code == two.status_code and one.json()["error"]["code"] == two.json()["error"]["code"]
