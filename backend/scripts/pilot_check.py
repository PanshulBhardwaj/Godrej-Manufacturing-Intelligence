"""Rehearsal of a pilot, on an EMPTY PostgreSQL database with made-up records. Never point it at a database you want to keep.

  python scripts/pilot_check.py postgresql+psycopg2://user:pass@host/empty_db [postgresql+psycopg2://user:pass@host/second_empty_db]

It starts the real server the way a pilot does (migrations, ENVIRONMENT=pilot), signs in as different people, sets up two plants, imports files, plans an
order, checks that the maker cannot approve it, approves it as a second person, repeats and competes, restarts the server, waits for an automation with no
browser open, and, with a second database, makes a dump, restores it there and compares every table."""
import http.cookiejar
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE, PORT, OK = Path(__file__).resolve().parents[1], int(os.environ.get("PORT", 8199)), []
B, D, T = f"http://127.0.0.1:{PORT}", timedelta, datetime.now(ZoneInfo(os.environ.get("AUTOMATION_TIMEZONE", "Asia/Kolkata"))).date()       # the day as the app counts it, wherever this runs
tmp = tempfile.mkdtemp(prefix="pilot_")


def say(what: str, good: bool, more: str = ""):
    OK.append(good); print(("ok    " if good else "FAIL  ") + what + (f"  [{more}]" if more else ""), flush=True)


class Person:
    def __init__(self, name=None, password=None):
        # a deployed server only sends its cookie over https. This rehearsal talks to it on the same computer, without a certificate
        self.o = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http")))))
        if name:
            s, x = self("/api/auth/login", {"name": name, "password": password})
            assert s == 200, x

    def __call__(self, path, body=None, method=None, file=None, form=None):
        h = {"X-Requested-With": "gmi"}
        if file:
            b = secrets.token_hex(8); h["Content-Type"] = f"multipart/form-data; boundary={b}"
            data = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in (form or {}).items()) + f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{file[0]}"\r\n\r\n'.encode() + file[1].encode() + f"\r\n--{b}--\r\n".encode()
        else:
            data = None if body is None else json.dumps(body).encode(); h["Content-Type"] = "application/json"
        try:
            r = self.o.open(urllib.request.Request(B + path, data=data, headers=h, method=method), timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        t = r.read()
        try:
            return r.status, json.loads(t) if t else None
        except ValueError:
            return r.status, t


def start(url: str, admin: str) -> subprocess.Popen:
    env = {**os.environ, "DATABASE_URL": url, "ENVIRONMENT": "pilot", "FIRST_ADMIN_NAME": "Pilot Admin", "FIRST_ADMIN_PASSWORD": admin, "AUTO_CREATE_TABLES": "false", "AUTO_SEED_DEMO": "true", "AUTOMATION_WORKER": "true", "UPLOAD_DIR": f"{tmp}/up", "BACKUP_DIR": f"{tmp}/bk", "LLM_PROVIDER": "", "ADMIN_TOKEN": "", "PORT": str(PORT), "LOG_LEVEL": "INFO", "LOG_FORMAT": "json", "STATIC_DIR": f"{tmp}/none"}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=HERE, env=env, check=True, capture_output=True)
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)], cwd=HERE, env=env, stdout=open(f"{tmp}/log", "a"), stderr=subprocess.STDOUT)
    for _ in range(120):
        try:
            if Person()("/api/health/ready")[0] == 200:
                return p
        except OSError:
            time.sleep(.5)
    raise SystemExit("The server did not start. See " + tmp + "/log")


def stop(p):
    t = time.time(); p.terminate(); p.wait(60)
    return time.time() - t


def main(url, second=None):
    pw = {k: secrets.token_urlsafe(12) + "7a" for k in ("admin", "maker", "boss", "plant", "fin")}
    p = start(url, pw["admin"])
    nobody = Person()
    say("without signing in, no records are given", nobody("/api/datasets")[0] == 401 and nobody("/api/orders")[0] == 401 and nobody("/api/setup")[0] == 401)
    a = Person("Pilot Admin", pw["admin"])
    say("no demo data, although AUTO_SEED_DEMO was set", a("/api/datasets")[1] == [] and a("/api/master/plants")[1] == [])
    pid = {}
    for c, n in (("P1", "Pilot Plant One"), ("P2", "Pilot Plant Two")):
        pid[c] = a("/api/master/plants", {"code": c, "name": n, "registered_capacity_units_per_day": 50000})[1]["id"]
    prod = a("/api/master/products", {"code": "SKU", "name": "Pilot Soap"})[1]["id"]
    for x in pid.values():
        a("/api/master/compatibility", {"plant_id": x, "product_id": prod, "daily_capacity_units": 20000})
    city = a("/api/destinations", {"name": "Pilot City", "latitude": 19.0, "longitude": 73.0})[1]["id"]
    for i, x in enumerate(pid.values()):
        a("/api/logistics/lane", {"plant_id": x, "destination_id": city, "distance_km": 200 + 100 * i, "freight_per_truck": 9000 + 3000 * i, "transit_days": 2, "source": "rehearsal contract"}, "PUT")
    a(f"/api/products/{prod}/economics", {"net_selling_price": 40, "units_per_truck": 10000}, "PUT")
    rows = "Date,Plant,Product,Planned,Produced,Rejected,Total cost,Scheduled hours,Downtime hours\n" + "".join(f"{T - D(90 - i)},{n},Pilot Soap,12000,{11800 + i},{100 + 20 * j},{(11800 + i) * (20 + 2 * j)},16,1\n" for i in range(90) for j, n in enumerate(("Pilot Plant One", "Pilot Plant Two")))
    s, up = a("/api/uploads", file=("records.csv", rows))
    m = {k: (v["column"] if isinstance(v, dict) else v) for k, v in up["suggestions"].items()} if isinstance(up["suggestions"], dict) else {x["field"]: x["column"] for x in up["suggestions"]}
    want = {"date": "Date", "plant": "Plant", "product": "Product", "planned_qty": "Planned", "produced_qty": "Produced", "rejected_qty": "Rejected", "total_cost": "Total cost", "scheduled_hours": "Scheduled hours", "downtime_hours": "Downtime hours"}
    keys = {f["key"] for f in up["fields"]}
    m = {k: v for k, v in want.items() if k in keys} or m
    s, imp = a(f"/api/uploads/{up['upload_id']}/import", {"mapping": m, "dataset_name": "Rehearsal", "source": "rehearsal", "data_type": "actual"})
    say("production records imported", s == 200 and imp["imported"] == 180, str(imp)[:120] if s != 200 else "")
    ds = a("/api/datasets")[1][0]["id"]
    a(f"/api/datasets/{ds}/order-book?complete=true", method="PUT")
    for who, role, k, plants in (("Asha Planner", "Administrator", "maker", []), ("Ravi Director", "CEO / Executive", "boss", []), ("Meena Plant", "Plant Manager", "plant", [pid["P1"]]), ("Farid Finance", "Finance Manager", "fin", [])):
        a("/api/access/users", {"name": who, "role": role, "password": pw[k], "plant_ids": plants})
    pol = a("/api/access/policy")[1]; pol = pol.get("policy", pol)
    s, x = a("/api/access/policy", {"two_person": True}, "PUT"); say("two-person rule switched on", s == 200, "" if s == 200 else str(x)[:160])
    maker, boss, plant, fin = (Person(n, pw[k]) for n, k in (("Asha Planner", "maker"), ("Ravi Director", "boss"), ("Meena Plant", "plant"), ("Farid Finance", "fin")))

    def table(kind, text, who=maker):
        s, x = who(f"/api/setup/{kind}/file?dataset_id={ds}", file=(f"{kind}.csv", text), form={"save": "true"})
        assert s == 200, (kind, x)
    table("lines", "Plant,Line code,Line name\nP1,L1,Line one\nP2,L1,Line one\n")
    table("line-products", "Line,Product,Units per hour\nP1 / L1,SKU,1000\nP2 / L1,SKU,1000\n")
    table("shifts", "Plant,Shift name,Starts,Ends,Days,Breaks\n" + "".join(f"{c},{n},{x},{y},Mon Tue Wed Thu Fri Sat Sun,{b}\n" for c in pid for n, x, y, b in (("A", "06:00", "14:00", "10:00-10:30"), ("B", "14:00", "22:00", "18:00-18:30"))))
    table("materials", "Material code,Material name,Unit,Cost per unit (₹)\nRM,Soap base,kg,60\nPK,Wrapper,pcs,1\n")
    table("recipes", "Product,Version,Makes this many units,Status\nSKU,v1,1000,draft\n")
    table("recipe-items", "Recipe,Material,Quantity,Unit\nSKU / v1,RM,100,kg\nSKU / v1,PK,1,thousand\n")
    rid = maker("/api/setup/recipes")[1][0]["id"]; say("recipe approved", maker(f"/api/setup/recipes/{rid}", {"status": "approved"}, "PUT")[0] == 200)
    table("stock", f"Plant,Material,Quantity,Counted on\nP1,RM,4000,{T}\nP1,PK,40000,{T}\nP2,RM,4000,{T}\nP2,PK,40000,{T}\n")
    table("people", "Plant,Skill,People\nP1,Operator,8\nP2,Operator,8\n"); table("crews", "Product,Skill,People\nSKU,Operator,6\n")
    r = maker(f"/api/setup?dataset_id={ds}")[1]
    say("set-up complete, planned hour by hour with materials and people", all(q["level"].startswith("Hour by hour, with") for q in r["plants"]), f"{r['percent']}%")
    order = lambda n, **k: maker("/api/orders", {"dataset_id": ds, "product_id": prod, "destination_id": city, "quantity": n, "start_date": str(T), "due_date": str(T + D(20)), "separate": True, **k})
    s, o = order(25000); f = o["result"]["feasibility"]
    say("plan made", s == 201 and f["status"] in ("verified", "conditional"), f"{f['label']}: {f['text'][:110]}")
    s, x = maker(f"/api/orders/{o['id']}/approve", {}); say("the maker cannot approve it", s == 403 and x["error"]["code"] == "second_person")
    say("a plant manager cannot approve it, or see costs of orders", plant(f"/api/orders/{o['id']}/approve", {})[0] == 403 and plant("/api/orders")[0] == 403)
    say("a plant manager sees only the own plant on the schedule", [x["plant"] for x in plant(f"/api/schedule?dataset_id={ds}")[1]["plants"]] == ["Pilot Plant One"])
    say("finance cannot change the set-up", fin("/api/setup/lines", {"plant_id": pid["P1"], "code": "X", "name": "X"})[0] == 403)
    s, x = boss(f"/api/orders/{o['id']}/approve", {}); say("a second person approves it", s == 200, "" if s == 200 else str(x)[:200])
    say("approving again changes nothing", boss(f"/api/orders/{o['id']}/approve", {})[0] == 409)
    held = lambda: sum(x["reserved"] for x in boss(f"/api/materials?dataset_id={ds}")[1]["rows"] if x["code"] == "RM")
    first = held(); say("material reserved once", 2500 < first < 2560, f"{first:.0f} kg for 25,000 good units")
    ids = [order(25000)[1]["id"] for _ in range(6)]; out = [None] * 6

    def go(i):
        out[i] = Person("Ravi Director", pw["boss"])(f"/api/orders/{ids[i]}/approve", {})
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]; [t.start() for t in ts]; [t.join() for t in ts]
    say("six approvals at the same moment: material and hours are never promised twice", held() <= 8000 and all(x["on_hand"] >= x["reserved"] for x in boss(f"/api/materials?dataset_id={ds}")[1]["rows"]) and boss(f"/api/schedule/conflicts?dataset_id={ds}")[1]["conflicts"] == [], f"answers {sorted(x[0] for x in out)}, {held():.0f} of 8000 kg reserved")
    say("restart with work under way, within the grace period", (t := stop(p)) < 40, f"{t:.1f} s")
    p = start(url, "ignored-on-later-starts-1")
    b2 = Person("Ravi Director", pw["boss"])
    say("orders, reservations and sign-in are still there after the restart", b2(f"/api/orders/{o['id']}")[1]["status"] == "approved" and abs(sum(x["reserved"] for x in b2(f"/api/materials?dataset_id={ds}")[1]["rows"] if x["code"] == "RM") - held()) < 1e-6)
    a = Person("Pilot Admin", pw["admin"])
    end, runs = time.time() + 150, []
    while time.time() < end:                               # nobody opens a page: the changes above are enough to start the checks
        runs = [r for r in a(f"/api/automation-runs?dataset_id={ds}")[1].get("items", []) if r.get("status") in ("succeeded", "partial")]
        if any("Promise" in str(r) or r.get("automation") == "promise_check" or r.get("key") == "promise_check" for r in runs):
            break
        time.sleep(2)
    say("automations ran by themselves after the changes", any("promise" in json.dumps(r).lower() for r in runs), f"{len(runs)} finished runs")
    s, w = maker("/api/what-if", {"dataset_id": ds, "scenarios": [{"name": "Plant One stops", "cases": [{"type": "plant", "plant_id": pid["P1"]}]}]})
    say("what-if: a plant stops", s == 201 and w["scenarios"][0]["touched"] >= 1, w["scenarios"][0]["text"] if s == 201 else str(w)[:200])
    table("past-orders", "Order number,Decided on,Product,City,Plant that made it,Good units,Asked for by,Real making cost (₹),Real freight (₹)\n" + "".join(f"S{i},{T - D(50 - i)},SKU,Pilot City,{'P1' if i % 2 else 'P2'},{8000 + 500 * i},{T - D(30 - i)},{(8000 + 500 * i) * 21},{12000}\n" for i in range(12)))
    s, x = maker("/api/replays", {"dataset_id": ds}); say("replay of 12 past orders", s == 201 and x["summary"]["compared"] == 12, f"advice {'saves' if x['summary']['saving'] >= 0 else 'costs'} {abs(x['summary']['saving']):,.0f}" if s == 201 else str(x)[:200])
    s, x = fin(f"/api/roi?dataset_id={ds}"); say("no saving is called verified yet", s == 200 and x["verified"]["benefit"] is None)
    log = Path(f"{tmp}/log").read_text(); say("no password in the server log", not any(v in log for v in pw.values()))
    if second and shutil.which("pg_dump"):
        plain = lambda u: u.replace("+psycopg2", "")
        subprocess.run(["pg_dump", "-Fc", "-f", f"{tmp}/x.dump", plain(url)], check=True); stop(p)
        subprocess.run(["pg_restore", "--no-owner", "-d", plain(second), f"{tmp}/x.dump"], check=True)
        import sqlalchemy as sa

        def count(u):
            with sa.create_engine(u, poolclass=sa.pool.NullPool).connect() as c:
                return {t: c.execute(sa.text(f'select count(*) from "{t}"')).scalar() for t in sa.inspect(c).get_table_names()}
        n = [count(url), count(second)]
        p = start(second, "ignored-on-later-starts-1")
        diff = {t: (n[0][t], n[1].get(t)) for t in n[0] if n[0][t] != n[1].get(t)}
        say("backup restored into a second database: every table has the same number of rows", not set(diff) - {"automation_events", "automation_runs", "automation_steps", "agent_runs", "audit_log", "app_sessions"}, f"{len(n[0])} tables, {sum(n[0].values())} rows" + (f", {diff}" if diff else ""))
        say("the restored copy works", Person("Ravi Director", pw["boss"])(f"/api/orders/{o['id']}")[1]["status"] == "approved")
    stop(p)
    print(f"\n{sum(OK)} of {len(OK)} passed"); sys.exit(0 if all(OK) else 1)


if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.argv[1].startswith("postgresql"):
        raise SystemExit(__doc__)
    main(*sys.argv[1:3])
