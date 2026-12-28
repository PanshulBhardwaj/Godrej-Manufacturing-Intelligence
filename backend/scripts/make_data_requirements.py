"""Writes docs/DATA_REQUIREMENTS.md from the same table of fields that the forms and imports check with, so the two cannot disagree."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import resources as rs, units  # noqa: E402

USE = {"lines": "Hour-by-hour plans", "line-products": "Which line may make a product, and how long it takes", "shifts": "Hours that can be worked, and hours left today", "calendar": "Closed and extra days", "stops": "Maintenance in the plan", "changeovers": "Time and cost between products",
       "materials": "Everything about materials", "stock-rules": "Free stock, and when to order again", "stock": "Is there enough material?", "deliveries": "Material that arrives in time", "recipes": "How much material a product needs", "recipe-items": "How much material a product needs", "people": "Is there a crew for the line?", "crews": "How many people a line needs", "past-orders": "Replay of past decisions"}
KIND = {"text": "text, up to 160 characters", "int": "whole number", "number": "number", "percent": "0 to 100", "date": "2027-01-31 or 31/01/2027", "datetime": "2027-01-31 08:00", "time": "06:00", "bool": "yes or no", "days": "Mon Tue Wed", "breaks": "10:00-10:30; 12:00-12:15", "plant": "plant code or name on file", "product": "product code or name on file",
        "line": "plant code / line code on file", "shift": "plant code / shift name on file", "material": "material code or name on file", "recipe": "code / version on file", "city": "city on file"}
OTHER = """## What the app also needs, entered or imported elsewhere

| What | Where | Unit and format | Required | Used for |
|---|---|---|---|---|
| Plants: code, name, total units a day | Plants and products | units a day | yes | Everything. Without the daily total, the load of other products is not checked |
| Products: code, name, lowest accepted share | Plants and products | % | yes | Everything |
| Which plant may make which product, and its limit a day | Plants and products | units a day | yes | A pair that is not listed is never used |
| Production records by day, plant and product: planned, made, rejected, total cost, scheduled hours, downtime | Import and validate data | units, ₹, hours. At least 30 days, better 90 | yes | Cost, rejects, speed, plant scores |
| Freight per truck, distance and days, per plant and city | Pricing and freight | ₹ a truck, km, days | for contracted prices | Delivered cost. Without it, published or estimated prices are used and marked |
| Units per truck, selling price | Pricing and freight | units, ₹ a unit | units per truck: yes | Trucks, contribution |
| All open orders are in the app: yes or no | Orders | yes or no | recommended | With no, the load is estimated from recent plans |
| Company holidays | Settings | dates | recommended | No holiday is assumed |
| Manpower, sales, stock, purchases, energy, downtime, deliveries | Import and validate data | templates on that page | optional | The pages of the same name |

Never enter names, pay or other personal details of employees. The app needs only numbers per group.
"""


def text() -> str:
    out = ["# Data requirements\n", "Made by `backend/scripts/make_data_requirements.py` from the rules that the app checks with. Every list has an Excel and a CSV template under Set-up. A file is checked first, and nothing is saved while it has a mistake.\n", f"Units: {', '.join(units.ALL)}. A quantity is converted only between units of the same kind.\n", OTHER, "## Set-up lists\n"]
    for k, K in rs.KINDS.items():
        out += [f"### {K.title}\n", f"{K.text} **Used for:** {USE[k]}.\n", "| Field | Meaning | Format | Required | Checks | Example |", "|---|---|---|---|---|---|"]
        for f in K.fields:
            fmt = "one of: " + ", ".join(f.options) if f.options else "a unit from the list above" if f.type == "unit" else KIND[f.type]
            chk = "; ".join(x for x in (f"at least {f.low:g}" if f.low is not None else "", f"at most {f.high:g}" if f.high is not None else "", f"empty means {f.default}" if f.default not in (None, "") and not f.required else "") if x)
            out.append(f"| {f.label} | {f.help or '–'} | {fmt} | {'yes' if f.required else 'no'} | {chk or '–'} | {f.example or '–'} |")
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    p = Path(__file__).resolve().parents[2] / "docs" / "DATA_REQUIREMENTS.md"
    p.write_text(text(), encoding="utf-8"); print(p)
