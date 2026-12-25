"""Writes OFFER.md from the product entries in registry/products, so the offer and the entries cannot disagree.
It stops with an error when a claim has no evidence file."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOW = {"factory-contract-v1": "the Factory contract v1 front door of the Week 2 harness: `{order_tool}` places the order, `{status_tool}` follows it",
       "owner-by-hand": "the owner, by hand"}


def main() -> None:
    owner = json.loads((ROOT / "registry/owners/kidan.json").read_text("utf-8"))
    items = [json.loads(p.read_text("utf-8")) for p in sorted((ROOT / "registry/products").glob("*.json"))]
    items = sorted((p for p in items if p["status"] == "live"), key=lambda p: p["id"] != "delivery-harness")
    out = ["# The offer", "", f"{owner['name']} sells {len(items)} products in a **simulated market**. No real customer is contacted and no real money moves.",
           "This page is written from [registry/products](registry/products) by [reports/offer.py](reports/offer.py). The agents read the same entries, so a price has one home.", ""]
    for p in items:
        o = p["offer"]
        out += [f"## {p['name']}", "", f"**What you get:** {p['delivers']}", "", f"**For whom:** {p['for_whom']}", "",
                "**Price:**", "", *[f"- {x['amount']} {x['currency']} for one {x['unit']}" for x in o["prices"]],
                "- Discounts: " + (", ".join(f"{d}%" for d in o["approved_discounts_percent"]) if o["approved_discounts_percent"] else "none approved"), "",
                "**Terms:**", "", *[f"- {t}" for t in o["terms"]], f"- Capacity: {p['capacity']}.",
                f"- Delivered through {HOW[p['delivery_channel']['kind']].format(**p['delivery_channel'])}.", "",
                "**What we can show:**", "", "| Id | Claim | Evidence file | Measured |", "|---|---|---|---|"]
        for e in p["evidence"]:
            if not e["file"].startswith("https://github.com/"):
                raise SystemExit(f"{p['id']} {e['id']}: no evidence file")
            out.append(f"| {e['id']} | {e['claim']} | [{e['file'].split('/blob/main/')[1]}]({e['file']}) | {e['measured']} |")
        out += ["", "**What it does not do, or has not shown:**", "", *[f"- {x['text']}" for x in p["limits"]], "",
                f"Entry: [registry/products/{p['id']}.json](registry/products/{p['id']}.json), version {p['version']}.", ""]
    (ROOT / "OFFER.md").write_text("\n".join(out), "utf-8", newline="\n")
    print("OFFER.md written,", len(items), "products")


if __name__ == "__main__":
    main()
