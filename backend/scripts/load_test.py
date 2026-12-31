"""Many people at once on a server that is already running on this computer. It starts and stops nothing.

  python scripts/load_test.py --base http://127.0.0.1:8000 --db-url postgresql+psycopg2://user@127.0.0.1:5432/scale_1m --users 1,5,10,25,50,100 --seconds 60 --mode mixed --out result

--mode read    looking and calculating. Recommendation, what-if and company plan are calculations too, but the app keeps each result, so those three add a row.
--mode mixed   the same, with a share of real changes (--writes, default 5%): an order made, approved and cancelled, an automation started, a file uploaded and checked.
--db-url       the database of that server. Only read: connections, waiting locks, and the checks of the stored data before and after.
--check-only   only the checks of the stored data, without any load.

A refusal by a business rule (the plan has changed, capacity is gone: HTTP 409 and 422) is counted apart and is not an error.
It stops early when less than 1 GB of memory is free or when more than half of the requests fail. Use it only with made-up data."""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from random import Random
from urllib.parse import urlsplit

import httpx
from sqlalchemy import create_engine, text

GB, MIN_FREE, MAX_ERRORS = 1024 ** 3, 1024 ** 3, .5


# ---------------- what the computer says ----------------
class _Mem(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(k, ctypes.c_ulonglong) for k in ("total", "free", "ptotal", "pfree", "vtotal", "vfree", "xfree")]


class _Pmc(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [(k, ctypes.c_size_t) for k in ("peak", "now", "qpp", "qp", "qpnp", "qnp", "pagefile", "ppagefile")]


def free_memory() -> int:
    if os.name != "nt":
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    x = _Mem(); x.length = ctypes.sizeof(x)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(x))
    return x.free


def process(pid: int) -> tuple[float, int] | None:
    """(processor seconds used so far, memory in use now). None when the process is gone."""
    if os.name != "nt":                      # Linux
        try:
            f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            return None
        return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK"), int(f[21]) * os.sysconf("SC_PAGE_SIZE")
    k = ctypes.WinDLL("kernel32"); k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    h, t, m = ctypes.c_void_p(h), [ctypes.c_ulonglong() for _ in range(4)], _Pmc()
    m.cb = ctypes.sizeof(m)
    ok = k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)) and k.K32GetProcessMemoryInfo(h, ctypes.byref(m), m.cb)
    k.CloseHandle(h)
    return ((t[2].value + t[3].value) / 1e7, m.now) if ok else None


def listening(port: int) -> list[int]:
    """The process behind the port. On Windows the python.exe of a venv is only a starter, so its own number would be the wrong one."""
    if os.name != "nt":
        return []
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout.split("\n")
    return sorted({int(x[4]) for x in (y.split() for y in out) if len(x) == 5 and x[1].endswith(f":{port}") and x[2].endswith(":0") and x[4].isdigit()})


# ---------------- the stored data ----------------
def integrity(engine, now: datetime | None = None) -> dict:
    """Rules that must hold whatever happened. Each entry is a list of what breaks the rule; all empty = good."""
    now = now or datetime.now(); today, out = now.date(), {}
    with engine.connect() as c:
        rows = lambda q, **k: [tuple(x) for x in c.execute(text(q), k)]
        out["order approved more than once"] = rows("SELECT order_id, count(*) FROM order_approvals GROUP BY order_id HAVING count(*) > 1")
        out["order with more than one decision"] = rows("SELECT order_id, count(*) FROM decisions WHERE category = 'order_allocation' AND order_id IS NOT NULL GROUP BY order_id HAVING count(*) > 1 LIMIT 20")
        out["plant booked twice for one order"] = rows("SELECT order_id, plant_id, count(*) FROM order_allocations GROUP BY order_id, plant_id HAVING count(*) > 1 LIMIT 20")
        out["booked units differ from the order"] = rows("SELECT o.id, o.quantity, sum(a.units) FROM customer_orders o LEFT JOIN order_allocations a ON a.order_id = o.id WHERE o.status IN ('approved', 'completed') GROUP BY o.id, o.quantity HAVING coalesce(sum(a.units), 0) <> o.quantity LIMIT 20")
        out["approved without an approval"] = rows("SELECT o.id FROM customer_orders o LEFT JOIN order_approvals a ON a.order_id = o.id WHERE o.status = 'approved' AND NOT o.is_demo AND a.order_id IS NULL LIMIT 20")
        out["approved without its decision"] = rows("SELECT o.id FROM customer_orders o LEFT JOIN decisions d ON d.order_id = o.id AND d.category = 'order_allocation' WHERE o.status = 'approved' AND NOT o.is_demo AND d.id IS NULL LIMIT 20")
        # an order that was finished early gives its remaining time back, so only its past time counts, as in the planner
        out["two orders on one line at once"] = rows("""SELECT line_id, order_id, starts_at FROM (SELECT s.line_id, s.order_id, s.starts_at, max(s.ends_at) OVER (PARTITION BY s.line_id, o.dataset_id ORDER BY s.starts_at, s.id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS before
            FROM schedule_slots s JOIN customer_orders o ON o.id = s.order_id WHERE o.status = 'approved' OR (o.status = 'completed' AND s.ends_at <= :now)) x WHERE starts_at < before LIMIT 20""", now=now)
        have, day = defaultdict(float), {}
        for ds, p, mt, on, st, q, until in rows("SELECT dataset_id, plant_id, material_id, counted_on, status, quantity, expires_on FROM material_lots WHERE active"):
            k = (ds, p, mt); day[k] = max(day.get(k, ""), str(on))
            if st == "released" and (until is None or str(until) > str(today)):
                have[k] += q
        for ds, p, mt, on, q in rows("SELECT dataset_id, plant_id, material_id, due_on, quantity FROM material_incoming WHERE active AND confirmed"):
            if str(on) > day.get((ds, p, mt), ""):
                have[ds, p, mt] += q
        need = defaultdict(float)
        for ds, p, mt, on, q in rows("SELECT o.dataset_id, r.plant_id, r.material_id, r.needed_on, sum(r.quantity) FROM material_reservations r JOIN customer_orders o ON o.id = r.order_id WHERE o.status IN ('approved', 'completed') GROUP BY 1, 2, 3, 4"):
            if str(on) >= day.get((ds, p, mt), ""):
                need[ds, p, mt] += q
        out["more material reserved than there is"] = [(*k, round(q, 2), round(have[k], 2)) for k, q in sorted(need.items()) if q > have[k] + .01][:20]
        done = Counter((x if isinstance(x, dict) else json.loads(x)).get("run_id") for x, in rows("SELECT detail FROM audit_log WHERE action = 'automation_finished'"))
        out["automation finished more than once"] = [k for k, n in done.items() if n > 1][:20]
        out["event started one automation twice"] = rows("SELECT dedupe_key, count(*) FROM automation_runs GROUP BY dedupe_key HAVING count(*) > 1 LIMIT 20")
        out["incoming orders share one order"] = rows("SELECT order_id, count(*) FROM order_inbox WHERE order_id IS NOT NULL GROUP BY order_id HAVING count(*) > 1 LIMIT 20")
        out["automation ran beside itself"] = rows("""SELECT automation, id, started_at FROM (SELECT automation, id, started_at, max(finished_at) OVER (PARTITION BY automation ORDER BY started_at, id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS before
            FROM automation_runs WHERE started_at IS NOT NULL AND finished_at IS NOT NULL) x WHERE started_at < before LIMIT 20""")
    return {"ok": not any(out.values()), "problems": {k: [[str(y) for y in x] if isinstance(x, tuple) else x for x in v] for k, v in out.items() if v}, "rules_checked": len(out)}


# ---------------- what people do ----------------
class World:
    """What the pages offer to choose from, read once from the server."""

    def __init__(self, c: httpx.Client, dataset: int | None):
        def get(p):
            r = c.get(p)
            if r.status_code != 200:
                raise SystemExit(f"The server answered {r.status_code} to {p}: {r.text[:300]}. Is it running, with sign-in switched off?")
            return r.json()
        D = get("/api/datasets")
        if not D:
            raise SystemExit("The server has no dataset.")
        self.ds = dataset or max(D, key=lambda x: x["id"])["id"]
        if self.ds not in [x["id"] for x in D]:
            raise SystemExit(f"Dataset {self.ds} does not exist on the server.")
        self.name = next(x["name"] for x in D if x["id"] == self.ds)
        ok = [x for x in get("/api/master/compatibility") if x["is_compatible"] and x["approval_status"] == "Approved"]
        self.plants, self.products = sorted({x["plant_id"] for x in ok}), sorted({x["product_id"] for x in ok})
        self.plant, self.product = ({x["id"]: x["name"] for x in get(f"/api/master/{k}")} for k in ("plants", "products"))
        self.pair = [(x["plant_id"], x["product_id"]) for x in ok]
        self.cities = [x["id"] for x in get("/api/allocation/options")["destinations"]]
        self.newest = next((x["id"] for x in get(f"/api/orders?dataset_id={self.ds}&limit=1")), None)
        self.today = date.fromisoformat(get("/api/what-if/options")["today"])


class Person:
    def __init__(self, c: httpx.Client, w: World, r: Random, note):
        self.c, self.w, self.r, self.note = c, w, r, note

    def ask(self, name: str, method: str, path: str, **k) -> httpx.Response | None:
        t, kind, a = time.perf_counter(), None, None
        try:
            a = self.c.request(method, path, **k)
            if a.status_code in (409, 422):
                kind = "refused: " + self.code(a)
            elif a.status_code >= 400:
                kind = f"HTTP {a.status_code} {self.code(a)}"
        except httpx.TimeoutException:
            kind = "timeout"
        except httpx.HTTPError as e:
            kind = type(e).__name__
        self.note(name, time.perf_counter() - t, kind)
        return a if kind is None else None

    @staticmethod
    def code(a) -> str:
        try:
            return a.json()["error"]["code"]
        except (ValueError, KeyError, TypeError):
            return ""

    def order(self) -> dict:
        r, w = self.r, self.w
        a = w.today + timedelta(r.randint(0, 3))
        return {"dataset_id": w.ds, "product_id": r.choice(w.products), "destination_id": r.choice(w.cities), "quantity": r.randrange(4_000, 40_000, 100), "start_date": str(a), "due_date": str(a + timedelta(r.randint(15, 35)))}

    def buy(self):
        """Make an order, look at it, approve it, cancel it. In every fourth case two people press Approve in the same moment: one must win."""
        o = self.ask("Order: create", "POST", "/api/orders", json={**self.order(), "separate": True, "note": "load test"})
        if o is None:
            return
        o = o.json(); url, key = f"/api/orders/{o['id']}", {"plan_key": o["result"].get("plan_key")}
        if self.r.random() < .25:
            got = []
            T = [threading.Thread(target=lambda: got.append(self.ask("Order: approve, two at once", "POST", url + "/approve", json=key))) for _ in range(2)]
            [t.start() for t in T]; [t.join() for t in T]
            ok = any(got)
            if all(got):
                self.note("Order: approve, two at once", 0, "BOTH APPROVALS WERE ACCEPTED")
        else:
            ok = self.ask("Order: approve", "POST", url + "/approve", json=key)
        self.ask("Order: cancel or reject", "POST", url + "/status", json={"status": "cancelled" if ok else "rejected", "reason": "load test"})

    def upload(self):
        """A file of 60 days is uploaded and checked. It is never imported."""
        w, (p, q) = self.w, self.r.choice(self.w.pair)
        rows = [f"{w.today - timedelta(k)},{w.plant[p]},{w.product[q]},{20000 + k},{19500 + k},{200 + self.r.randint(0, 50)},{400000 + k},15,1" for k in range(1, 61)]
        f = "date,plant,product,planned_qty,produced_qty,rejected_qty,total_cost,scheduled_hours,downtime_hours\n" + "\n".join(rows)
        a = self.ask("Import: upload file", "POST", "/api/uploads", files={"file": ("load_test.csv", f, "text/csv")})
        if a is not None:
            keys = f.split("\n")[0].split(",")
            self.ask("Import: check file", "POST", f"/api/uploads/{a.json()['upload_id']}/validate", json={"mapping": {k: k for k in keys}, "append_to_dataset_id": w.ds})

    def automation(self):
        self.ask("Automation: start", "POST", f"/api/automations/{self.r.choice(('promise_check', 'plant_performance', 'stock_watch', 'data_quality'))}/run", json={"dataset_id": self.w.ds})

    def look(self):
        w, r = self.w, self.r
        q, two = f"dataset_id={w.ds}", ",".join(map(str, r.sample(w.plants, min(3, len(w.plants)))))
        say = lambda name, path: self.ask(name, "GET", f"{path}{'&' if '?' in path else '?'}{q}")
        send = lambda name, path, body: self.ask(name, "POST", path, json=body)
        a = w.today + timedelta(r.randint(0, 5))
        T = [(10, lambda: say("Home", "/api/simple/home")), (6, lambda: say("First page", "/api/simple")), (8, lambda: say("Plant overview", "/api/overview")), (6, lambda: say("Plant comparison", f"/api/compare?plant_ids={two}")), (6, lambda: say("Rankings", "/api/rankings")),
             (6, lambda: say("Root cause", "/api/root-cause")), (8, lambda: say("Schedule", f"/api/schedule?days={r.choice((7, 14))}")), (6, lambda: say("Materials", "/api/materials")), (8, lambda: say("Order list", "/api/orders")), (4, lambda: say("Approvals", "/api/approvals")), (3, lambda: say("Decisions", "/api/decisions")),
             (4, lambda: say("Savings", "/api/savings")), (4, lambda: say("Profit opportunities", "/api/profit/opportunities")), (3, lambda: say("Report: rankings (Excel)", "/api/export/rankings?format=xlsx")),
             (8, lambda: send("Order plan (evaluate)", "/api/allocation/evaluate", self.order())),
             (5, lambda: send("Best plant (recommendation)", "/api/recommendations", {"dataset_id": w.ds, "product_id": r.choice(w.products), "quantity": r.randrange(5_000, 80_000, 500), "start_date": str(a), "deadline": str(a + timedelta(30))})),
             (3, lambda: send("What-if", "/api/what-if", {"dataset_id": w.ds, "scenarios": [{"name": "A plant stops", "cases": [{"type": "plant", "plant_id": r.choice(w.plants), "date_from": str(a), "date_to": str(a + timedelta(r.randint(1, 7)))}]}]})),
             (2, lambda: send("Company plan (maximise)", f"/api/maximise?{q}", {"growth": r.choice((0, .05, .1))}))]
        r.choices([f for _, f in T], [n for n, _ in T])[0]()

    def change(self):
        self.r.choices((self.buy, self.upload, self.automation), (6, 2, 2))[0]()


# ---------------- one level of load ----------------
def pct(xs: list[float], p: float) -> float:
    return xs[max(0, math.ceil(len(xs) * p) - 1)]


def watch(stop: threading.Event, state: dict, pids: list[int], engine, tally) -> None:
    """Every second: memory, processor, database. It ends the test when it is no longer safe or useful."""
    pg = engine is not None and engine.dialect.name == "postgresql"
    con = engine.connect().execution_options(isolation_level="AUTOCOMMIT") if pg else None
    first = {p: x for p in pids if (x := process(p))}
    t0, last = time.perf_counter(), dict(first)
    try:
        while True:
            over = stop.wait(1)
            now = {p: x for p in pids if (x := process(p))}; last |= now
            state["peak_memory_mb"] = max(state.get("peak_memory_mb", 0), round(sum(m for _, m in now.values()) / 1e6))
            free = free_memory(); state["least_free_memory_mb"] = min(state.get("least_free_memory_mb", 1 << 40), round(free / 1e6))
            if pg:
                try:
                    a, b, w = con.execute(text("SELECT count(*), count(*) FILTER (WHERE state = 'active'), count(*) FILTER (WHERE wait_event_type = 'Lock') FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")).one()
                    locks = con.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
                    for k, v in (("db_connections_peak", a), ("db_active_peak", b), ("db_waiting_for_lock_peak", w), ("db_locks_not_granted_peak", locks)):
                        state[k] = max(state.get(k, 0), v)
                    state["db_samples"], state["db_samples_with_lock_wait"] = state.get("db_samples", 0) + 1, state.get("db_samples_with_lock_wait", 0) + bool(w)
                except Exception as e:  # noqa: BLE001 - too many connections is a finding, not a reason to stop measuring
                    state["db_sample_error"] = str(e).split("\n")[0][:200]
            if over:
                return
            n, bad = tally()
            why = "less than 1 GB of memory is free" if free < MIN_FREE else "more than half of the requests fail" if n >= 20 and bad / n > MAX_ERRORS else None
            if why:
                state["stopped_early"] = why; stop.set()
    finally:
        used = time.perf_counter() - t0
        if first:
            state["server_cpu_seconds"] = round(sum(last[p][0] - first[p][0] for p in first), 1); state["server_cores_used"] = round(state["server_cpu_seconds"] / used, 2)
        if con is not None:
            con.close()


def level(base: str, users: int, seconds: float, writes: float, w: World, pids: list[int], engine, seed: int, timeout: float, think: float) -> dict:
    took, bad, refused, lock, stop, state = defaultdict(list), defaultdict(Counter), defaultdict(Counter), threading.Lock(), threading.Event(), {}

    def note(name, dt, kind):
        with lock:
            took[name].append(dt)
            if kind:
                (refused if kind.startswith("refused") else bad)[name][kind] += 1

    def tally():
        with lock:
            return sum(map(len, took.values())), sum(sum(x.values()) for x in bad.values())

    def person(i):
        r = Random(f"{seed}:{users}:{i}")
        with httpx.Client(base_url=base, timeout=timeout, trust_env=False) as c:
            p = Person(c, w, r, note)
            stop.wait(r.uniform(0, min(1.0, think)))
            while time.perf_counter() < end and not stop.is_set():
                try:
                    p.change() if r.random() < writes else p.look()
                except Exception as e:  # noqa: BLE001 - an answer of an unexpected shape is a finding
                    note("Unexpected answer", 0, f"{type(e).__name__}: {e}"[:120])
                if think:
                    stop.wait(r.uniform(.5, 1.5) * think)
    guard = threading.Thread(target=watch, args=(stop, state, pids, engine, tally)); guard.start()
    began = time.perf_counter(); end = began + seconds
    T = [threading.Thread(target=person, args=(i,)) for i in range(users)]
    [t.start() for t in T]; [t.join() for t in T]
    used = time.perf_counter() - began
    stop.set(); guard.join()

    def line(xs, b, f):
        xs = sorted(xs); e = dict(b)
        return {"count": len(xs), "median_s": round(statistics.median(xs), 3), "p95_s": round(pct(xs, .95), 3), "p99_s": round(pct(xs, .99), 3), "max_s": round(xs[-1], 3), "per_second": round(len(xs) / used, 2), "errors": sum(n for k, n in e.items() if k != "timeout"), "timeouts": e.get("timeout", 0), "refused": sum(f.values()), "kinds": {**e, **f}}
    every = [x for xs in took.values() for x in xs]
    return {"users": users, "seconds": round(used, 1), **state, "all": line(every, sum(bad.values(), Counter()), sum(refused.values(), Counter())) if every else None, "workflows": {k: line(took[k], bad[k], refused[k]) for k in sorted(took)}}


def table(x: dict) -> str:
    out = [f"# Load test: {x['dataset']}", "", f"{x['when']}. Mode {x['mode']}" + (f", {x['writes']:.0%} changes" if x["writes"] else "") + f". Each person waits about {x['think_s']} s between requests. Server at {x['base']}, processes {x['pids'] or 'not found'}. {x['computer']}.", "",
           "| Users | Requests | A second | Median | p95 | p99 | Errors | Timeouts | Refused by a rule | Cores used | Peak memory MB | DB connections | Waiting for a lock | Stopped early |", "|" + "---|" * 14]
    for v in x["levels"]:
        a = v["all"]
        out.append(f"| {v['users']} | {a['count']} | {a['per_second']} | {a['median_s']} s | {a['p95_s']} s | {a['p99_s']} s | {a['errors']} | {a['timeouts']} | {a['refused']} | {v.get('server_cores_used', '-')} | {v.get('peak_memory_mb') or '-'} | {v.get('db_connections_peak', '-')} | {v.get('db_waiting_for_lock_peak', '-')} | {v.get('stopped_early', 'no')} |" if a else f"| {v['users']} | 0 |" + " - |" * 11 + f" {v.get('stopped_early', 'no')} |")
    for v in x["levels"]:
        out += ["", f"## {v['users']} users, {v['seconds']} s", "", "| Workflow | Count | Median | p95 | p99 | Slowest | A second | Errors | Timeouts | Refused | Kinds |", "|" + "---|" * 11]
        out += [f"| {k} | {a['count']} | {a['median_s']} s | {a['p95_s']} s | {a['p99_s']} s | {a['max_s']} s | {a['per_second']} | {a['errors']} | {a['timeouts']} | {a['refused']} | {', '.join(f'{n} {e}' for e, n in a['kinds'].items())} |" for k, a in v["workflows"].items()]
    for k in ("before", "after"):
        if i := x["integrity"].get(k):
            out += ["", f"Stored data {k} the test: " + (f"all {i['rules_checked']} rules hold." if i["ok"] else "; ".join(f"**{a}**: {b}" for a, b in i["problems"].items()))]
    return "\n".join(out) + "\n"


def local(url: str) -> str:
    u = urlsplit(url)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("Refused: this test only runs against a server on this computer (http://127.0.0.1:port).")
    return url.rstrip("/")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base", default="http://127.0.0.1:8000"); p.add_argument("--db-url"); p.add_argument("--dataset", type=int, help="default: the newest")
    p.add_argument("--users", default="1,5,10"); p.add_argument("--seconds", type=float, default=30); p.add_argument("--mode", choices=("read", "mixed"), default="read"); p.add_argument("--writes", type=float, default=.05)
    p.add_argument("--think", type=float, default=1, help="average pause of a person in seconds; 0 = as fast as possible"); p.add_argument("--timeout", type=float, default=60); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--pid", help="server processes, comma separated (default: the one behind the port). Name them all with --workers"); p.add_argument("--out", type=Path, help="writes <out>.json and <out>.md"); p.add_argument("--check-only", action="store_true")
    a = p.parse_args()
    engine = create_engine(a.db_url) if a.db_url else None
    india = lambda: datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(tzinfo=None)       # the plant times in the database are local times
    if a.check_only:
        if engine is None:
            p.error("--check-only needs --db-url")
        x = integrity(engine, india()); print(json.dumps(x, indent=1)); return 0 if x["ok"] else 1
    base = local(a.base)
    if not 0 <= a.writes <= 1:
        p.error("--writes is a share from 0 to 1")
    writes = a.writes if a.mode == "mixed" else 0
    with httpx.Client(base_url=base, timeout=max(a.timeout, 120), trust_env=False) as c:
        w = World(c, a.dataset)
    if engine is not None:
        with engine.connect() as c:
            if c.scalar(text("SELECT name FROM datasets WHERE id = :i"), {"i": w.ds}) != w.name or c.scalar(text("SELECT max(id) FROM customer_orders WHERE dataset_id = :i AND NOT is_demo"), {"i": w.ds}) != w.newest:
                raise SystemExit("--db-url is not the database of this server.")
    pids = [int(x) for x in a.pid.split(",")] if a.pid else listening(urlsplit(base).port or 80)
    out = {"when": datetime.now().isoformat(timespec="seconds"), "base": base, "dataset": w.name, "mode": a.mode, "writes": writes, "think_s": a.think, "timeout_s": a.timeout, "seed": a.seed, "pids": pids, "computer": f"{platform.platform()}, {os.cpu_count()} threads, Python {platform.python_version()}, load made on the same computer", "integrity": {}, "levels": []}
    if engine is not None:
        out["integrity"]["before"] = integrity(engine, india())
    for n in (int(x) for x in a.users.split(",")):
        out["levels"].append(level(base, n, a.seconds, writes, w, pids, engine, a.seed, a.timeout, a.think))
        v = out["levels"][-1]
        print(f"{n} users: {v['all'] and v['all']['count']} requests in {v['seconds']} s", v.get("stopped_early") or "", file=sys.stderr, flush=True)
        if v.get("stopped_early"):
            break
    if engine is not None:
        out["integrity"]["after"] = integrity(engine, india())
    md = table(out)
    if a.out:
        a.out.with_suffix(".json").write_text(json.dumps(out, indent=1), encoding="utf-8"); a.out.with_suffix(".md").write_text(md, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8"); print(md)
    return 1 if any(v.get("stopped_early") for v in out["levels"]) or not out["integrity"].get("after", {"ok": True})["ok"] else 0


if __name__ == "__main__":
    sys.exit(main())
