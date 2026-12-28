"""Ask one question from the terminal and print every step that really ran.

    .venv\\Scripts\\python scripts\\demo_ceo.py                     (Windows, from the backend folder)
    .venv\\Scripts\\python scripts\\demo_ceo.py --rules             fixed rules only, no AI
    .venv\\Scripts\\python scripts\\demo_ceo.py "Your question"

Uses backend/.env, so it calls the AI provider you set there. It reads the five-plant demo dataset and saves one entry in the run history.
"""
import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import logging

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Dataset
from app.services import assistant, llm

Q = "How can we increase the overall profitability of our manufacturing network over the next 12 months?"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?", default=Q)
    ap.add_argument("--rules", action="store_true", help="fixed rules only")
    ap.add_argument("--dataset", type=int, help="dataset id (default: the five-plant demo)")
    a = ap.parse_args()
    logging.disable(logging.INFO)
    with SessionLocal() as db:
        ds = db.get(Dataset, a.dataset) if a.dataset else db.scalar(select(Dataset).where(Dataset.name.like("%Five-plant%")))
        if not ds:
            print("Dataset not found. Start the app once so it can create the demo data."); return 1
        ds_id, name, kind = ds.id, ds.name, ds.data_type
    s = llm.status(kind)
    print(f"Question: {a.question}\nDataset:  {name} ({kind})\nAI:       " + ("off, --rules was used" if a.rules else f"{s['provider']} / {s['model']}" if s["available"] else f"not used. {s['reason']}") + "\n")
    t0, label, ans = time.time(), {}, None
    for ev in assistant.ask(a.question, ds_id, ai=not a.rules):
        if ev["type"] in ("plan", "plan_add"):
            label.update({x["task"]: x["label"] for x in ev["steps"]})
        elif ev["type"] == "step":
            print(f"  {time.time() - t0:6.1f}s  {ev['status']:<8} {label.get(ev['task'], ev['task'])}" + (f"  [{ev['error']}]" if ev.get("error") else ""))
        else:
            ans = ev["answer"]
    e = ans["engine"]
    print("\nWHO DID WHAT")
    for x in e["decisions"]:
        print(f"  {'Orchestration':<13} {x}")
    for t in ans["trace"]:
        extra = f" {t['settings']}" if t.get("settings") else ""
        print(f"  {t['layer']:<13} {t['agent']:<32} {t['status']:<8} {t['duration_ms']:>6} ms  {t['model'] or ''}{extra}")
    print(f"\nAI calls: {e['llm_calls']}. Models that answered: {', '.join(e['models']) or 'none'}.\n\nANSWER\n{ans['headline']}")
    for p in ans["points"]:
        print(f"  - {p}")
    for o in ans.get("options", []):
        print(f"  [{o['verdict']}] {o['name']}: {o['gain']}. {o['reason']} Risk: {o['risk']}")
    if ans["table"]:
        rows = [ans["table"]["columns"], *ans["table"]["rows"]]
        w = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
        print()
        for r in rows:
            print("  " + "  ".join(str(c).ljust(w[i]) for i, c in enumerate(r)))
    for title, key in (("Next steps", "next_steps"), ("Also found", "findings"), ("What would change this", "change_mind"), ("Assumptions", "assumptions"), ("Left out or missing", "missing"), ("Checks passed", "checks")):
        if ans.get(key):
            print(f"\n{title}:"); [print(f"  - {x}") for x in ans[key]]
    if ans.get("confidence"):
        print(f"\nConfidence: {ans['confidence']['level']}. {ans['confidence']['reason'] or ''}")
    print(f"\nSaved as run {ans['run_id']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
