"""Production records in memory. A page needs them for many figures at once, so they are read once and shared until one of their own tables changes.

Everybody gets a copy that is only copied when it is written to (pandas does that), after the filters and the person's limits were applied.
What is worked out from the records alone can be kept next to them with `keep`. With several server processes nothing outlives one request,
because one process cannot see the other's changes."""
from __future__ import annotations

import io
import threading
from collections import OrderedDict

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Plant, Product, ProductCategory, ProductionRecord
from . import quick
from . import scoring as sc

MADE_OF = frozenset({"production_records", "plants", "products", "product_categories"})
MAX_BYTES = 600_000_000           # of records; the newest dataset stays in any case
RESULTS = 300                     # figures worked out from them
RAW = ["id", "plant_id", "product_id", "upload_id", *sc.NUM_COLS]


class _Records:
    def __init__(self, df, upload, version):
        self.df, self.upload, self.version = df, upload, version
        self.bytes = int(df.memory_usage().sum()) + upload.nbytes


class Store:
    def __init__(self):
        self.lock, self.busy, self.kept, self.results = threading.Lock(), {}, OrderedDict(), OrderedDict()

    def clear(self):
        with self.lock:
            self.kept.clear(); self.results.clear()

    def get(self, db: Session, ds: int) -> _Records:
        quick.note(MADE_OF)
        con = db.connection()
        if quick.unsaved(con) & MADE_OF:            # its own changes are visible to this session only
            return _read(con, ds, -1)               # older than everything: nothing made of it is ever kept
        with self.lock:
            mine = self.busy.setdefault(ds, threading.Lock())
        with mine:                                  # people who ask together wait for one read
            with self.lock:
                x = self.kept.get(ds)
                if x and quick.M.unchanged(MADE_OF, x.version):
                    self.kept.move_to_end(ds)
                    return x
                self.kept.pop(ds, None)
            x = _read(con, ds, quick.M.version)
            with self.lock:
                self.kept[ds] = x
                while len(self.kept) > 1 and sum(k.bytes for k in self.kept.values()) > MAX_BYTES:
                    self.kept.popitem(last=False)
            return x


SHARED = Store()


def _store(db: Session) -> Store:
    return SHARED if quick.M.on() else db.info.setdefault("records", Store())


def _read(con, ds: int, version: int) -> _Records:
    R = ProductionRecord.__table__
    if con.dialect.name == "postgresql":            # COPY needs a third of the time of a normal answer, and every figure arrives with all its digits
        s = io.BytesIO()
        with con.connection.cursor() as cur:
            cur.copy_expert(f"COPY (SELECT {', '.join(RAW)}, date - DATE '1970-01-01' AS day FROM {R.name} WHERE dataset_id = {int(ds)}) TO STDOUT WITH (FORMAT csv)", s)
        s.seek(0)
        a = pd.read_csv(s, header=None, dtype=float, float_precision="round_trip").to_numpy() if s.getbuffer().nbytes else np.empty((0, len(RAW) + 1))
        day = a[:, -1].astype("int64").astype("datetime64[D]")
    else:
        rows, parts, days = con.execute(select(*[R.c[c] for c in RAW], R.c.date).where(R.c.dataset_id == ds)), [], []
        while part := rows.fetchmany(20_000):
            parts.append(np.array([tuple(r)[:-1] for r in part], dtype=float)); days.append(np.array([r[-1] for r in part], dtype="datetime64[D]"))
        a, day = (np.concatenate(parts), np.concatenate(days)) if parts else (np.empty((0, len(RAW))), np.empty(0, dtype="datetime64[D]"))
    if len(a) and (np.diff(a[:, 0]) < 0).any():     # in the order they were stored, so that sums are the same every time
        o = np.argsort(a[:, 0], kind="stable"); a, day = a[o], day[o]
    c = {n: a[:, i] for i, n in enumerate(RAW)}
    plants = dict(con.execute(select(Plant.id, Plant.name)).all())
    goods = {i: (n, k, kn) for i, n, k, kn in con.execute(select(Product.id, Product.name, ProductCategory.id, ProductCategory.name).outerjoin(ProductCategory, ProductCategory.id == Product.category_id))}
    pid, at = np.unique(c["product_id"], return_inverse=True)
    part = lambda n, kind: np.array([goods.get(i, (None,) * 3)[n] for i in pid.tolist()], dtype=kind)[at] if len(pid) else np.empty(0, dtype=kind)
    pl, where = np.unique(c["plant_id"], return_inverse=True)
    df = pd.DataFrame({"date": day.astype("datetime64[s]"), "plant_id": c["plant_id"].astype("int64"), "plant": np.array([plants[int(i)] for i in pl], dtype=object)[where] if len(pl) else np.empty(0, dtype=object),
                       "product_id": c["product_id"], "product": part(0, object), "category": part(2, object), "category_id": part(1, float), **{n: c[n] for n in sc.NUM_COLS}})
    return _Records(df, c["upload_id"], version)


def records(db: Session, ds: int, f) -> pd.DataFrame:
    """The records of a dataset with every filter of `f` except the dates."""
    x = _store(db).get(db, ds)
    db.info["read_at"] = min(x.version, db.info.get("read_at", x.version))
    d, m = x.df, None
    for on, hit in ((f.plant_ids, lambda: d.plant_id.isin(f.plant_ids)), (f.product_id, lambda: d.product_id == f.product_id), (f.category_id, lambda: d.category_id == f.category_id),
                    (f.upload_id, lambda: x.upload == f.upload_id), (f.scope is not None, lambda: d.plant_id.isin(f.scope))):
        if on:
            m = np.asarray(hit()) if m is None else m & np.asarray(hit())
    d = d.copy(deep=False) if m is None else d[m].reset_index(drop=True)
    for c in f.hide:                                # removed here, so nothing calculated later can contain them
        if c in d:
            d[c] = np.nan
    return d


def keep(db: Session, ds: int, f, what: str, work):
    """The result of work(), which may use nothing but the tables above under this filter. Whoever gets it must not change it."""
    quick.note(MADE_OF)
    if quick.unsaved(db.connection()) & MADE_OF:
        return work()
    s = _store(db)
    k = (ds, what, f.date_from, f.date_to, tuple(f.plant_ids), f.product_id, f.category_id, f.upload_id, f.scope, tuple(f.hide), (own := db.info.get("datasets")) and tuple(own))
    with s.lock:
        mine = s.busy.setdefault(k, threading.Lock())
    try:
        with mine:                                  # the requests of one page come together and need the same figures
            with s.lock:
                x = s.results.get(k)
                if x and quick.M.unchanged(MADE_OF, x[0]):
                    s.results.move_to_end(k)
                    return x[1]
            v = min(quick.M.version, db.info.get("read_at", quick.M.version))      # work() may use records this session read before somebody else's change
            out = work()
            with s.lock:
                s.results[k] = (v, out)
                while len(s.results) > RESULTS:
                    s.results.popitem(last=False)
            return out
    finally:
        with s.lock:
            s.busy.pop(k, None)
