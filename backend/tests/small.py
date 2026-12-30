"""A tiny company that is easy to work out by hand: two plants, two products, one city. The clock stands at Monday 3 January 2028, 05:00."""
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select

from app import models as m
from app.database import Base, SessionLocal
from app.services import allocation as al
from app.services import bizcal

MON, D = date(2028, 1, 3), timedelta
NOW = datetime(2028, 1, 3, 5, 0)


class Small:
    def __init__(self):
        with SessionLocal() as db:
            add = lambda x: (db.add(x), db.flush(), getattr(x, "id", None))[2]
            self.ds = add(m.Dataset(name="Small works", data_type="simulated", is_demo=False))
            self.a, self.b = add(m.Plant(code="SW-A", name="Small Works A", status="Operational", registered_capacity_units_per_day=5000)), add(m.Plant(code="SW-B", name="Small Works B", status="Operational", registered_capacity_units_per_day=5000))
            self.p1, self.p2 = add(m.Product(code="SP-1", name="Small Soap")), add(m.Product(code="SP-2", name="Small Gel"))
            self.city = add(m.Destination(name="Smallville", latitude=20.0, longitude=75.0))
            for pl, cost in ((self.a, 10), (self.b, 12)):
                add(m.LogisticsLane(plant_id=pl, destination_id=self.city, distance_km=100, freight_per_truck=1000, loading_per_truck=0, transit_days=1, mode="Road", data_class="actual", source="test"))
                for pr in (self.p1, self.p2):
                    add(m.PlantProduct(plant_id=pl, product_id=pr, is_compatible=True, approval_status="Approved", daily_capacity_units=2000))
                    for i in range(50):
                        db.add(m.ProductionRecord(dataset_id=self.ds, plant_id=pl, product_id=pr, date=MON - D(50 - i), planned_qty=2000, produced_qty=2000, rejected_qty=0, total_cost=2000 * cost, scheduled_hours=20, downtime_hours=0))
            for pr in (self.p1, self.p2):
                add(m.ProductEconomics(product_id=pr, units_per_truck=1000, net_selling_price=50))
            al.set_book_complete(db, self.ds, True)
            db.commit()

    def order(self, qty, due=MON + D(10), product=None, **k):
        return dict(dataset_id=self.ds, product_id=product or self.p1, destination_id=self.city, quantity=qty, start_date=MON, due_date=due, **k)

    def plan(self, qty, **k):
        with SessionLocal() as db:
            return al.allocate(db, self.order(qty, **k))

    def propose(self, client, qty, code=201, **k):
        o = self.order(qty, **k)
        r = client.post("/api/orders", json={**o, "start_date": str(o["start_date"]), "due_date": str(o["due_date"])})
        assert r.status_code == code, r.text
        return r.json()

    def approve(self, client, qty, **k):
        o = self.propose(client, qty, **k)
        r = client.post(f"/api/orders/{o['id']}/approve")
        assert r.status_code == 200, r.text
        return r.json()

    def add(self, client, kind, want=201, **x):
        r = client.post(f"/api/setup/{kind}?dataset_id={self.ds}", json=x)
        assert r.status_code == want, r.text
        return r.json()

    def lines(self, client, plants=None, second=False, people=False, material=None):
        """One line of 100 units an hour, one shift from 06:00 to 14:00: 800 units a day."""
        out = {}
        for pl, code in ((self.a, "SW-A"), (self.b, "SW-B")):
            if plants and pl not in plants:
                continue
            out[pl] = self.add(client, "lines", plant_id=pl, code="L1", name="Line 1")["id"]
            for pr in (self.p1, self.p2) if second else (self.p1,):
                self.add(client, "line-products", line_id=out[pl], product_id=pr, units_per_hour=100)
            self.add(client, "shifts", plant_id=pl, name="Day", start="06:00", end="14:00")
            if people:
                self.add(client, "people", plant_id=pl, skill="Operator", people=4)
        if people:
            self.add(client, "crews", product_id=self.p1, skill="Operator", people=4)
        if material is not None:
            self.mat = self.add(client, "materials", code="SM-1", name="Small powder", unit="kg", unit_cost=5)["id"]
            r = self.add(client, "recipes", product_id=self.p1, version="v1", output_quantity=1000)["id"]
            self.add(client, "recipe-items", recipe_id=r, material_id=self.mat, quantity=500, unit="kg")
            assert client.put(f"/api/setup/recipes/{r}", json={"status": "approved"}).status_code == 200
            self.recipe = r
            for pl in out:
                self.add(client, "stock", plant_id=pl, material_id=self.mat, quantity=material, counted_on=str(MON))
        return out

    def clear(self):
        """Orders and set-up go, the company stays."""
        with SessionLocal() as db:
            ids = list(db.scalars(select(m.CustomerOrder.id).where(m.CustomerOrder.dataset_id == self.ds)))
            runs = list(db.scalars(select(m.Decision.id).where(m.Decision.dataset_id == self.ds)))
            db.execute(delete(m.OrderInbox).where(m.OrderInbox.dataset_id == self.ds))
            for t, c, v in ((m.SavingCheck, "decision_id", runs), (m.DecisionOutcome, "decision_id", runs), (m.ScheduleSlot, "order_id", ids), (m.MaterialReservation, "order_id", ids), (m.Decision, "id", runs), (m.OrderApproval, "order_id", ids), (m.OrderAllocation, "order_id", ids), (m.CustomerOrder, "id", ids)):
                db.execute(delete(t).where(getattr(t, c).in_(v)))
            db.execute(delete(m.PastOrder).where(m.PastOrder.dataset_id == self.ds)); db.execute(delete(m.ReplayRun).where(m.ReplayRun.dataset_id == self.ds))
            for t in (m.LabourNeed, m.StaffGroup, m.RecipeItem, m.Recipe, m.MaterialIncoming, m.MaterialLot, m.MaterialPolicy, m.Material, m.Changeover, m.LineStop, m.CalendarDay, m.WorkShift, m.LineProduct, m.ProductionLine):
                db.execute(delete(t))
            for k in ("changeover_default", "approval_minimum"):
                if s := db.get(m.Setting, k):
                    db.delete(s)
            db.commit()

    def remove(self):
        self.clear()
        with SessionLocal() as db:
            P, Q, mine = (self.a, self.b), (self.p1, self.p2), select(m.AutomationRun.id).where(m.AutomationRun.dataset_id == self.ds)
            db.execute(delete(m.AutomationStep).where(m.AutomationStep.run_id.in_(mine)))
            db.execute(delete(m.ConversationTurn).where(m.ConversationTurn.conversation_id.in_(select(m.Conversation.id).where(m.Conversation.dataset_id == self.ds))))
            for t in reversed(Base.metadata.sorted_tables):
                if "dataset_id" in t.c:
                    db.execute(delete(t).where(t.c.dataset_id == self.ds))
            for t, c, v in ((m.PlantProduct, "plant_id", P), (m.LogisticsLane, "plant_id", P), (m.ProductEconomics, "product_id", Q), (m.Destination, "id", (self.city,)), (m.Plant, "id", P), (m.Product, "id", Q)):
                db.execute(delete(t).where(getattr(t, c).in_(v)))
            db.execute(delete(m.Dataset).where(m.Dataset.id == self.ds))
            db.commit()


def freeze(mp, at=NOW):
    mp.setattr(bizcal, "now", lambda: at.replace(tzinfo=bizcal.zone()))
