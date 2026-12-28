"""Passwords, sessions, dataset limits, headers, backups and the rules of a deployed copy."""
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.main import app
from app.models import AppSession, Dataset, Setting
from app.services import access as ac
from app.services import backup
from app.services import governance as G

PW = "correct horse 7 battery"
X = {"X-Requested-With": "gmi"}


@pytest.fixture(scope="module")
def people(client):
    a = client.post("/api/access/users", json={"name": "Root", "role": "Administrator", "password": PW}).json()
    b = client.post("/api/access/users", json={"name": "Meera", "role": "CEO / Executive", "password": PW}).json()
    assert client.put("/api/access/policy", json={"enabled": True}).status_code == 200
    G.LIMITER.seen.clear()
    yield a, b
    with SessionLocal() as db:
        db.delete(db.get(Setting, "governance")); db.commit()


@pytest.fixture
def web(people):
    G.LIMITER.seen.clear()
    return TestClient(app)              # a browser of its own; the shared client keeps no cookie


def login(c, name="Meera", pw=PW):
    return c.post("/api/auth/login", json={"name": name, "password": pw})


def test_sign_in_and_out(web):
    assert web.get("/api/overview").status_code == 401
    r = login(web); ck = r.headers["set-cookie"]
    assert r.status_code == 200 and "HttpOnly" in ck and "SameSite=strict" in ck and web.get("/api/me").json()["name"] == "Meera"
    tok = web.cookies["gmi_session"]
    with SessionLocal() as db:
        assert tok not in [s.token_hash for s in db.scalars(select(AppSession))]                 # only a hash is stored
    web.post("/api/auth/logout")
    assert web.get("/api/me", cookies={"gmi_session": tok}).status_code == 401                    # the old cookie is dead, not only forgotten


def test_other_websites_cannot_act(web):
    login(web)
    assert web.post("/api/access/users", json={"name": "x1", "role": "Administrator"}).status_code == 403
    r = web.post("/api/me/password", json={"current": PW, "new": "another pass 99"}); assert r.status_code == 403 and r.json()["error"]["code"] == "cross_site"
    assert web.post("/api/assistant/ask", json={"question": "reject rate?"}, headers=X).status_code == 200


def test_wrong_passwords_lock_and_do_not_tell_who_exists(web, people):
    a, b = login(web, "Nobody", "x" * 12), login(web, "Root", "x" * 12)
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    for _ in range(4):
        login(web, "Root", "x" * 12)
    r = login(web, "Root"); assert r.status_code == 429                                            # even the right password waits
    with SessionLocal() as db:
        c = db.get(ac.UserCredential, people[0]["id"]); c.locked_until = datetime.now(timezone.utc) - timedelta(minutes=1); db.commit()
    assert login(web, "Root").status_code == 200


@pytest.mark.parametrize("bad", ["short1", "onlyletterslong", "1234567890123", "meera is great 1"])
def test_weak_passwords(web, bad):
    login(web)
    G.LIMITER.seen.clear()
    assert web.post("/api/me/password", json={"current": PW, "new": bad}, headers=X).status_code == 422


def test_sessions_expire_and_a_new_password_ends_them(web, people):
    login(web); other = TestClient(app); login(other)
    with SessionLocal() as db:
        s = db.scalars(select(AppSession).order_by(AppSession.id.desc())).first(); s.last_seen = datetime.now(timezone.utc) - timedelta(hours=3); db.commit()
    assert other.get("/api/me").status_code == 401
    assert web.post("/api/me/password", json={"current": "wrong", "new": "brand new pass 5"}, headers=X).status_code == 403
    assert web.post("/api/me/password", json={"current": PW, "new": "brand new pass 5"}, headers=X).status_code == 200 and web.get("/api/me").status_code == 401
    with SessionLocal() as db:
        ac.set_password(db, db.get(ac.AppUser, people[1]["id"]), PW, "test")


def test_a_person_limited_to_a_dataset_sees_no_other(web, people):
    adm = {"X-Access-Key": people[0]["access_key"]}
    with SessionLocal() as db:
        ids = [d.id for d in db.scalars(select(Dataset).order_by(Dataset.id))]; names = {d.id: d.name for d in db.scalars(select(Dataset))}
    mine, others = ids[2], [i for i in ids if i != ids[2] and len(names[i]) > 15]        # short test names also occur in ordinary words
    assert web.patch(f"/api/access/users/{people[1]['id']}", json={"datasets": [mine]}, headers=adm).status_code == 200
    try:
        login(web)
        assert [d["id"] for d in web.get("/api/datasets").json()] == [mine] and web.get(f"/api/overview?dataset_id={others[0]}").status_code == 404
        for path, ops in app.openapi()["paths"].items():
            if "get" in ops:
                for i in (1, 2, others[0]):
                    r = web.get(re.sub(r"\{\w+\}", str(i), path), params={"dataset_id": others[0]})
                    seen = [(names[o], r.text[max(0, r.text.find(names[o]) - 200):][:260]) for o in others if names[o] not in names[mine] and names[o] in r.text]
                    assert not seen, (path, seen[0])
        a = web.post("/api/assistant/ask", json={"question": "What is the reject rate?", "dataset_id": others[0]}, headers=X); assert a.status_code == 404
        a = web.post("/api/assistant/ask", json={"question": "What is the reject rate?"}, headers=X); assert names[mine] in a.text
    finally:
        web.patch(f"/api/access/users/{people[1]['id']}", json={"all_datasets": True}, headers=adm)


def test_headers(client):
    h = TestClient(app).get("/api/health").headers
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY" and "script" not in h["content-security-policy"].replace("default-src", "") and "strict-transport-security" not in h


def test_backup_is_a_working_copy(tmp_path, monkeypatch):
    src = tmp_path / "a.db"
    with sqlite3.connect(src) as c:
        c.execute("create table t(x)"); c.execute("insert into t values (7)")
    s = get_settings()
    for k, v in dict(database_url=f"sqlite:///{src}", backup_dir=str(tmp_path / "b"), backup_keep=2).items():
        monkeypatch.setattr(s, k, v)
    for d in ("2026-01-01", "2026-01-02", "2026-01-03"):
        p = backup.make(d)
    assert sqlite3.connect(p).execute("select x from t").fetchone() == (7,) and [c["file"] for c in backup.copies()] == ["godrej_mi-2026-01-03.db", "godrej_mi-2026-01-02.db"]


def _start(tmp_path, **env):
    code = "from fastapi.testclient import TestClient\nfrom app.main import app\nwith TestClient(app) as c:\n    print('S', c.get('/api/overview').status_code, c.get('/docs').status_code, c.get('/openapi.json').status_code, c.get('/api/health/ready').status_code, c.get('/api/health').headers.get('strict-transport-security'))\n    r = c.post('/api/auth/login', json={'name': 'Owner', 'password': 'a very long one 1'}); print('L', r.status_code, 'Secure' in r.headers.get('set-cookie', ''))\n"
    import os
    e = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path}/p.db", "UPLOAD_DIR": f"{tmp_path}/u", "BACKUP_DIR": f"{tmp_path}/b", "ENVIRONMENT": "production", "AUTOMATION_WORKER": "true", "ADMIN_TOKEN": "", **env}
    return subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env=e, capture_output=True, text=True, timeout=180)


def test_a_deployed_copy_is_closed_from_the_first_second(tmp_path):
    r = _start(tmp_path); assert r.returncode != 0 and "FIRST_ADMIN_NAME" in r.stderr
    r = _start(tmp_path, FIRST_ADMIN_NAME="Owner", FIRST_ADMIN_PASSWORD="a very long one 1")
    assert "S 401 404 404 200 max-age" in r.stdout and "L 200 True" in r.stdout, r.stdout + r.stderr[-800:]


@pytest.mark.parametrize("given, used", [("postgres://a:b@h/d", "postgresql+psycopg2://a:b@h/d"), ("postgresql://a:b@h/d?sslmode=require", "postgresql+psycopg2://a:b@h/d?sslmode=require"), ("sqlite:///./x.db", "sqlite:///./x.db")])
def test_every_form_of_database_address(given, used):
    from app.config import Settings
    assert Settings(database_url=given).database_url == used
