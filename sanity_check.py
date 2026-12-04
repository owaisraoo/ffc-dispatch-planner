"""Sanity check: run the daily dispatch model on the Jul-Sep 2026 shipments
(grouped by day) and compare the quarterly cost with the report.

    python sanity_check.py
"""
import pandas as pd

from data import ADHOC, load_data
from model import (allocation_cost, baseline_allocation, choose_routes, contractor_capacity,
                   current_practice, optimise_allocation, trucks_needed)

REPORT_BENCHMARK = 583.2e6
REPORT_OPTIMISED = 541.1e6


def actual_cost(s, rates, kmpl, diesel):
    freight = (s["con"].map(rates) * s["dist"]).sum()
    fuel = (2 * s["dist"] / kmpl).sum() * diesel
    return freight + fuel, freight, fuel


def run_quarter(data, days, diesel, tpd, trucks_from="tonnes"):
    routes, _ = choose_routes(data.routes, set(), data.destinations)
    dist = {d: float(routes[d]["Distance (km)"]) for d in routes}
    cap = contractor_capacity(data.fleet, tpd)
    practice = current_practice(data.shipments)
    opt = {"total": 0, "freight": 0, "fuel": 0, "trucks": 0, "adhoc": 0}
    base = dict(opt)
    for _, g in days:
        if trucks_from == "tonnes":
            t = g.groupby("dest")["load"].sum()
            trucks = {d: trucks_needed(t.get(d, 0), data.truck_capacity) for d in routes}
        else:   # actual number of trips logged that day
            n = g["dest"].value_counts()
            trucks = {d: int(n.get(d, 0)) for d in routes}
        a = allocation_cost(optimise_allocation(trucks, dist, data.rates, cap, data.km_per_litre, diesel),
                            dist, data.rates, data.km_per_litre, diesel)
        b = allocation_cost(baseline_allocation(trucks, practice, cap), dist, data.rates,
                            data.km_per_litre, diesel)
        for k in opt:
            opt[k] += a[k]
            base[k] += b[k]
    return opt, base


def m(x):
    return f"Rs {x / 1e6:8.1f}M"


def main():
    data = load_data()
    s = data.shipments[(data.shipments.dt >= "2026-07-01") & (data.shipments.dt < "2026-10-01")]
    days = list(s.groupby("date"))
    report_diesel = float(data.plant["Average diesel price (Jul-Sep 2026)"])
    print(f"Jul-Sep 2026: {len(s):,} trips, {s['load'].sum():,.0f} t, {len(days)} days, "
          f"{(s.con == ADHOC).sum()} ad-hoc trips, {(~s.main).sum()} non-main-route trips")
    print(f"Rates Rs/km: {data.rates}   km/L: {data.km_per_litre}   fleet: {data.fleet}")
    if data.notes:
        print("Data notes:", *data.notes, sep="\n  ")

    for diesel, label in [(report_diesel, "report basis: Jul-Sep average diesel"),
                          (data.latest_diesel, f"app default: latest diesel {data.latest_diesel_month}")]:
        print(f"\n=== Diesel Rs {diesel}/L ({label}) ===")
        tot, fr, fu = actual_cost(s, data.rates, data.km_per_litre, diesel)
        print(f"A. Actual Jul-Sep dispatches (as logged)   {m(tot)}  (freight {m(fr)}, fuel {m(fu)})")
        main_km = dict(zip(data.routes.loc[data.routes["Main Route?"] == "Yes", "Destination"],
                           data.routes.loc[data.routes["Main Route?"] == "Yes", "Distance (km)"]))
        r_tot = actual_cost(s.assign(dist=s["dest"].map(main_km)), data.rates, data.km_per_litre, diesel)[0]
        print(f"   A'. Same carriers, every trip on the main route  {m(r_tot)}  "
              f"(routing alone saves {m(tot - r_tot)})")
        for tpd in [1.0, 0.5, 0.33]:
            for src in ["tonnes", "trips"]:
                o, b = run_quarter(data, days, diesel, tpd, src)
                lab = "ceil(t/40)" if src == "tonnes" else "logged trips"
                print(f"   trips/truck/day={tpd:<4} trucks={lab:12s} "
                      f"B. current-method baseline {m(b['total'])} ({b['trucks']:.0f} trucks, {b['adhoc']:.0f} ad-hoc) | "
                      f"C. optimised {m(o['total'])} ({o['adhoc']:.0f} ad-hoc) | "
                      f"saving vs A {(1 - o['total'] / tot) * 100:4.1f}%  vs B {(1 - o['total'] / b['total']) * 100:4.1f}%")
    print(f"\nReport: benchmark {m(REPORT_BENCHMARK)}, optimised {m(REPORT_OPTIMISED)} "
          f"({(1 - REPORT_OPTIMISED / REPORT_BENCHMARK) * 100:.1f}% saving)")


if __name__ == "__main__":
    main()
