"""The first tour of the app is remembered for each account, on the server."""
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AppUser, AuditLog, Setting
from app.services import governance as G

PW, X = "correct horse 7 battery", {"X-Requested-With": "gmi"}


@pytest.fixture
def two(client):
    """Two people of one company, and access control switched on."""
    ids = {n: client.post("/api/access/users", json={"name": n, "role": r, "password": PW, "plant_ids": p}).json()["id"] for n, r, p in (("Tour Root", "Administrator", []), ("Tour Asha", "Plant Manager", [1]))}
    assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
    G.LIMITER.seen.clear()
    yield ids
    with SessionLocal() as db:
        db.delete(db.get(Setting, "governance"))
        for i in ids.values():
            row = db.get(Setting, f"tour:user:{i}")
            if row:
                db.delete(row)
            db.get(AppUser, i).name = f"gone {i}"; db.get(AppUser, i).active = False
        db.commit()


def enter(name):
    c = TestClient(app); assert c.post("/api/auth/login", json={"name": name, "password": PW}).status_code == 200; return c


def put(c, status): return c.put("/api/me/tour", json={"status": status}, headers=X)
def state(c): return c.get("/api/me").json()["onboarding"]["status"]


def test_each_person_has_their_own_state_even_in_one_browser(two):
    c = enter("Tour Root"); assert state(c) == "not_started"
    assert put(c, "skipped").json()["skipped_at"] and state(c) == "skipped"
    c.post("/api/auth/logout", headers=X); assert c.post("/api/auth/login", json={"name": "Tour Asha", "password": PW}).status_code == 200      # the same browser, another person
    assert state(c) == "not_started"; put(c, "completed"); assert state(c) == "completed"
    assert state(enter("Tour Root")) == "skipped"                # a new session of the first person: nothing was carried over


def test_a_second_tour_never_takes_back_what_was_finished(two):
    c = enter("Tour Asha"); done = put(c, "completed").json(); assert done["completed_at"] and done["version"] == 1
    for s in ("in_progress", "skipped"):
        assert put(c, s).json() == done
    r = enter("Tour Root"); put(r, "in_progress"); assert state(r) == "in_progress"; put(r, "skipped"); put(r, "in_progress"); assert state(r) == "skipped"
    assert put(r, "completed").json()["status"] == "completed"


def test_it_needs_a_login_and_takes_only_known_words(two):
    assert put(TestClient(app), "completed").status_code == 401
    c = enter("Tour Asha"); assert put(c, "not_started").status_code == 422 and put(c, "x").status_code == 422
    assert c.put("/api/me/tour", json={"status": "completed"}).status_code == 403              # another site cannot do it


def test_it_changes_nothing_else(two):
    c = enter("Tour Asha")
    with SessionLocal() as db:
        before = db.query(AuditLog).count(), {s.key: s.value for s in db.query(Setting)}
    put(c, "completed")
    with SessionLocal() as db:
        after = {s.key: s.value for s in db.query(Setting)}; mine = after.pop(f"tour:user:{two['Tour Asha']}")
        assert mine["status"] == "completed" and (db.query(AuditLog).count(), after) == before


def test_without_access_control_the_local_person_has_a_state_too(client):
    with SessionLocal() as db:
        row = db.get(Setting, "tour:local"); row and db.delete(row); db.commit()
    assert state(client) == "not_started"; assert put(client, "skipped").status_code == 200 and state(client) == "skipped"
    with SessionLocal() as db:
        db.delete(db.get(Setting, "tour:local")); db.commit()
