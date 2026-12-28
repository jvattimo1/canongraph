"""Seed the canongraph with a synthetic PE portfolio for demos/testing.

All data is fake. Clears the event log and its projections, then ingests sectors,
companies, deals, advisors, multi-period metrics, and one CIM-like document per
company (for `search`). Run from the repo root:

    PYTHONPATH=. ./.venv/bin/python scripts/seed_demo.py
"""
import random
import canongraph.server as S

SECTORS = {
    "Cybersecurity SaaS": ["Sentinel Grid", "Aegis Cloud", "Ironclad Sec"],
    "Healthcare SaaS":    ["Curely", "MedLoop", "VitalsIQ"],
    "EdTech":             ["LearnSpring", "TutorNest", "EduForge"],
    "Fintech SaaS":       ["PayCrest", "LedgerWise", "Finch Pay"],
    "Vertical ERP SaaS":  ["BuildERP", "AgriCore", "FleetOps"],
    "DevTools SaaS":      ["ShipFast", "TraceLab", "DeployHub"],
}
ADVISORS = ["Harbor Lane Advisors", "Ridgepoint Capital", "Crestline Partners",
            "Northgate Securities", "Vantage Co"]
GM_BAND = {"Cybersecurity SaaS": (70, 88), "Healthcare SaaS": (55, 75), "EdTech": (60, 82),
           "Fintech SaaS": (50, 72), "Vertical ERP SaaS": (48, 68), "DevTools SaaS": (72, 90)}
CODENAMES = ["Falcon", "Aurora", "Titan", "Cobalt", "Nimbus", "Quartz", "Vertex", "Lyra",
             "Onyx", "Helix", "Zephyr", "Comet", "Pulsar", "Maple", "Drift", "Ember",
             "Slate", "Beacon"]


def build_events(rng):
    events, ci = [], 0
    for sector, companies in SECTORS.items():
        events.append({"kind": "entity", "entity_type": "sector", "entity_key": sector,
                       "payload": {"properties": {"name": sector}}})
        for co in companies:
            code = CODENAMES[ci]; ci += 1
            events.append({"kind": "entity", "entity_type": "company", "entity_key": co,
                           "payload": {"properties": {"name": co,
                                                      "hq": rng.choice(["Austin", "Boston", "Denver", "NYC", "SF"])}}})
            events.append({"kind": "relationship", "payload": {"rel_key": "in_sector",
                           "from_type": "company", "from_key": co, "to_type": "sector",
                           "to_key": sector, "properties": {}}})
            events.append({"kind": "entity", "entity_type": "deal", "entity_key": code,
                           "payload": {"properties": {"codename": code, "date": "2023"}}})
            events.append({"kind": "relationship", "payload": {"rel_key": "targets",
                           "from_type": "deal", "from_key": code, "to_type": "company",
                           "to_key": co, "properties": {}}})
            adv = rng.choice(ADVISORS)
            events.append({"kind": "entity", "entity_type": "advisor", "entity_key": adv,
                           "payload": {"properties": {"name": adv}}})
            events.append({"kind": "relationship", "payload": {"rel_key": "advised_by",
                           "from_type": "deal", "from_key": code, "to_type": "advisor",
                           "to_key": adv, "properties": {}}})
            lo, hi = GM_BAND[sector]
            rev = round(rng.uniform(20, 400), 1)
            for period in ["2022", "2023"]:
                panel = [("gross_margin", round(rng.uniform(lo, hi), 1), "%"),
                         ("revenue", round(rev * (1.3 if period == "2023" else 1.0), 1), "USD_M"),
                         ("ebitda_margin", round(rng.uniform(-15, 32), 1), "%"),
                         ("revenue_growth", round(rng.uniform(5, 55), 1), "%")]
                for mname, val, unit in panel:
                    mk = f"{co}-{mname}-{period}"
                    events.append({"kind": "entity", "entity_type": "metric", "entity_key": mk,
                                   "payload": {"properties": {"company": co, "name": mname,
                                               "value": val, "unit": unit, "period": period,
                                               "source": f"cim:{code} p.{rng.randint(30, 90)}"}}})
                    events.append({"kind": "relationship", "payload": {"rel_key": "has_metric",
                                   "from_type": "deal", "from_key": code, "to_type": "metric",
                                   "to_key": {"company": co, "name": mname, "period": period},
                                   "properties": {}}})
            driver = rng.choice(["expanding into the enterprise segment", "a usage-based pricing motion",
                                 "strong net revenue retention and upsell", "channel partnerships",
                                 "international expansion"])
            edge = rng.choice(["a viral product-led funnel", "a new AI feature suite",
                               "consolidation of a fragmented market"])
            risk = rng.choice(["customer concentration", "elongating sales cycles",
                               "rising cloud COGS", "competitive pricing pressure"])
            events.append({"kind": "document", "payload": {
                "doc_id": f"cim-{co}", "source": f"cim:{code}.pdf",
                "text": f"{co} is a {sector} business. Growth is driven by {driver} and {edge}. "
                        f"Key risks include {risk}.",
                "links": [{"entity_type": "company", "entity_key": co}]}})
    return events


def main():
    rng = random.Random(42)
    S._store().reset(destroy_log=True)
    S._neo().run("MATCH (n) DETACH DELETE n")
    events = build_events(rng)
    print(f"built {len(events)} synthetic events; ingesting...")
    try:
        print("ingest result:", S.ingest(events))
    finally:
        # Close the pooled connections cleanly so the pool isn't torn down during
        # interpreter shutdown (which logs a noisy, harmless warning).
        S._store().close()
        S._neo().close()


if __name__ == "__main__":
    main()
