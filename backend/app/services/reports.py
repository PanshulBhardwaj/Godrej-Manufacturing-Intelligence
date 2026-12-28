"""CSV / Excel report builders. Every report carries period, dataset, simulated/actual flag, KPI
definitions, ranking methodology and assumptions."""
from __future__ import annotations

import io
from datetime import datetime, timezone

import pandas as pd

from . import scoring as sc

XLSX_SAFE = {"options": {"strings_to_formulas": False, "strings_to_urls": False}}


def safe_cells(t: pd.DataFrame) -> pd.DataFrame:
    """Uploaded text such as '=HYPERLINK(...)' must open as text, never as a live spreadsheet formula."""
    return t.map(lambda v: "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t") else v)


SIM_LABEL = "DEMO ENVIRONMENT - SIMULATED MANUFACTURING DATA. Not actual Godrej performance."


def _info(title: str, payload: dict) -> list[tuple[str, str]]:
    ds = payload.get("dataset") or {}
    period = payload.get("period") or {}
    f = payload.get("filters") or {}
    rows = [("Report", title), ("Generated (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")),
            ("Reporting period", f"{period.get('date_from') or f.get('date_from') or 'start'} to {period.get('date_to') or f.get('date_to') or 'end'}"),
            ("Dataset", ds.get("name", "")), ("Dataset source", ds.get("source") or ""), ("Data designation", (ds.get("data_type") or "").upper())]
    if ds.get("data_type") == "simulated":
        rows.append(("Notice", SIM_LABEL))
    rows.append(("Filters", "; ".join(f"{k}={v}" for k, v in f.items() if v not in (None, [], "")) or "none"))
    rows.append(("Assumptions", "Scores use absolute scoring bands, re-normalised over available metrics; missing data is never treated as zero. "
                                "Historical performance does not guarantee future performance."))
    return rows


def _methodology(weights: dict) -> pd.DataFrame:
    rows = []
    for cat, mets in sc.METRICS.items():
        for key, (label, unit, w, xp, fp, req) in mets.items():
            rows.append({"Category": sc.CATEGORY_LABELS[cat], "Category weight %": weights.get(cat, 0), "Metric": label,
                         "Weight in category": w, "Scoring band (value -> score)": "; ".join(f"{x}->{y}" for x, y in zip(xp, fp)),
                         "Definition": sc.KPI_DEFINITIONS.get(key, "")})
    return pd.DataFrame(rows)


def _definitions() -> pd.DataFrame:
    return pd.DataFrame([{"KPI": k, "Definition": v} for k, v in sc.KPI_DEFINITIONS.items()])


def ranking_table(plants: list[dict]) -> pd.DataFrame:
    rows = []
    for p in plants:
        k = p["kpis"]
        row = {"Rank": p.get("rank"), "Plant": p["plant"], "Overall score (0-100)": _r(p["overall_score"]), "Score coverage %": _r(p["coverage"] * 100 if p["coverage"] is not None else None),
               "Status": sc.LOW if p["status"] == "low_coverage" else p["status"].replace("_", " ").capitalize(), "Missing data": "; ".join(sorted({m["metric"] for m in p["reliability"]["missing"]})) if p.get("reliability") else None, "Score change vs previous period": _r(p.get("score_change"))}
        for c, v in p["categories"].items():
            row[f"{v['label']} score"] = _r(v["score"])
        row.update({"Total production (units)": _r(k.get("total_production"), 0), "Cost index": _r(k.get("cost_index"), 3),
                    "Cost per unit (raw)": _r(k.get("cost_per_unit"), 3), "Rejection rate %": _r(k["rejection_rate"] * 100, 2) if k.get("rejection_rate") is not None else None,
                    "Capacity utilization %": _r(k["capacity_utilization"] * 100, 1) if k.get("capacity_utilization") is not None else None,
                    "Machine availability %": _r(k["machine_availability"] * 100, 1) if k.get("machine_availability") is not None else None,
                    "On-time delivery %": _r(k["on_time_delivery"] * 100, 1) if k.get("on_time_delivery") is not None else None,
                    "Strengths": " | ".join(p.get("strengths", [])), "Weaknesses": " | ".join(p.get("weaknesses", []))})
        rows.append(row)
    return pd.DataFrame(rows)


def _r(v, n=1):
    return None if v is None else round(float(v), n)


def to_csv(title: str, payload: dict, table: pd.DataFrame, weights: dict | None = None) -> bytes:
    buf = io.StringIO()
    for k, v in _info(title, payload):
        buf.write(f"# {k}: {v}\n")
    if weights:
        buf.write("# Category weights %: " + ", ".join(f"{sc.CATEGORY_LABELS[c]}={w:g}" for c, w in weights.items()) + "\n")
    buf.write("# KPI definitions and methodology are included in the Excel version of this report.\n")
    safe_cells(table).to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(title: str, payload: dict, sheets: dict[str, pd.DataFrame], weights: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="xlsxwriter", engine_kwargs=XLSX_SAFE) as w:
        info = pd.DataFrame(_info(title, payload), columns=["Item", "Value"])
        info.to_excel(w, sheet_name="Report info", index=False)
        w.sheets["Report info"].set_column(0, 0, 22); w.sheets["Report info"].set_column(1, 1, 110)
        for name, t in sheets.items():
            t.to_excel(w, sheet_name=name[:31], index=False)
            for i, c in enumerate(t.columns):
                w.sheets[name[:31]].set_column(i, i, min(max(len(str(c)) + 2, 12), 60))
        _definitions().to_excel(w, sheet_name="KPI definitions", index=False)
        w.sheets["KPI definitions"].set_column(0, 0, 26); w.sheets["KPI definitions"].set_column(1, 1, 120)
        _methodology(weights or sc.DEFAULT_WEIGHTS).to_excel(w, sheet_name="Methodology", index=False)
        w.sheets["Methodology"].set_column(0, 5, 32)
    return buf.getvalue()


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
