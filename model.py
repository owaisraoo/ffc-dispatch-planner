"""Routing and contractor-allocation model for the FFC Dispatch Planner.

Cost of one truck trip
    = freight (contractor rate Rs/km x one-way km)
    + fuel    (round-trip km / km-per-litre x diesel price)

Step 1  Route choice  - shortest OPEN route per destination.
Step 2  Trucks        - ceil(demand t / truck capacity); one destination per truck.
Step 3  Allocation    - integer transportation problem solved with PuLP/CBC:
                        min sum cost[c,d] * x[c,d]
                        s.t. sum_c x[c,d] = trucks[d]            (every destination covered)
                             sum_d x[c,d] <= fleet[c] * trips/day (contracted carriers)
                             x[c,d] >= 0, integer; ADHOC uncapped.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
import pulp

from data import ADHOC, CARRIERS, CONTRACTED, Dataset

ROUTE_STATUS_FILE = Path(__file__).parent / "route_status.json"


# ---------------------------------------------------------------- cost
def trip_cost(rate_per_km: float, km: float, km_per_litre: float, diesel: float) -> dict:
    """Cost of one truck trip (one-way km). Returns freight, fuel and total in Rs."""
    freight = rate_per_km * km
    fuel = 2 * km / km_per_litre * diesel
    return {"freight": freight, "fuel": fuel, "total": freight + fuel}


# ---------------------------------------------------------------- route status
def default_route_status(routes: pd.DataFrame) -> dict:
    return {r: {"open": True, "reason": "", "updated": ""} for r in routes["Route"]}


def load_route_status(routes: pd.DataFrame, path: Path = ROUTE_STATUS_FILE) -> dict:
    """Read route_status.json; routes missing from the file are treated as open."""
    status = default_route_status(routes)
    if Path(path).exists():
        try:
            saved = json.loads(Path(path).read_text())
        except json.JSONDecodeError:
            saved = {}
        for rid, v in saved.items():
            if rid in status and isinstance(v, dict):
                status[rid].update({k: v[k] for k in ("open", "reason", "updated") if k in v})
    return status


def save_route_status(status: dict, path: Path = ROUTE_STATUS_FILE) -> None:
    Path(path).write_text(json.dumps(status, indent=2))


def closed_routes(status: dict) -> set:
    return {r for r, v in status.items() if not v.get("open", True)}


# ---------------------------------------------------------------- step 1
def choose_routes(routes: pd.DataFrame, closed: set, destinations: list) -> tuple[dict, list]:
    """Shortest open route per destination.
    Returns ({destination: route row as dict}, [destinations with no open route])."""
    open_r = routes[~routes["Route"].isin(closed)]
    chosen, blocked = {}, []
    for d in destinations:
        cand = open_r[open_r["Destination"] == d]
        if cand.empty:
            blocked.append(d)
            continue
        best = cand.sort_values(["Distance (km)", "Route"]).iloc[0]
        chosen[d] = best.to_dict()
    return chosen, blocked


# ---------------------------------------------------------------- step 2
def trucks_needed(demand_t: float, capacity_t: float) -> int:
    if demand_t <= 0:
        return 0
    return math.ceil(round(demand_t / capacity_t, 9))   # guard against float noise


# ---------------------------------------------------------------- step 3
def contractor_capacity(fleet: dict, trips_per_truck: float) -> dict:
    """Max trucks per contracted carrier per day = floor(fleet x trips per truck per day)."""
    return {c: int(math.floor(fleet[c] * trips_per_truck + 1e-9)) for c in CONTRACTED}


def cost_matrix(dist: dict, rates: dict, km_per_litre: float, diesel: float) -> dict:
    return {(c, d): trip_cost(rates[c], dist[d], km_per_litre, diesel)["total"]
            for c in CARRIERS for d in dist}


_SOLVER = None


def _solve(prob: pulp.LpProblem) -> int:
    """Solve with CBC. PuLP's bundled CBC binary is used where it runs (Linux,
    Windows, Intel Mac); on Apple Silicon it is x86-only, so fall back to the
    native CBC shipped by the `cbcbox` package (COIN_CMD)."""
    global _SOLVER
    if _SOLVER is not None:
        return prob.solve(_SOLVER)
    def cbcbox_cmd():
        import cbcbox
        return pulp.COIN_CMD(path=cbcbox.cbc_bin_path(), msg=False)

    for make in (lambda: pulp.PULP_CBC_CMD(msg=False), cbcbox_cmd, lambda: pulp.COIN_CMD(msg=False)):
        try:
            solver = make()
            if not solver.available():
                continue
            status = prob.solve(solver)
            _SOLVER = solver
            return status
        except (ImportError, OSError, pulp.PulpSolverError):
            continue
    raise RuntimeError("No working CBC solver found. Install requirements.txt "
                       "(on Apple Silicon Macs this includes the 'cbcbox' package).")


def optimise_allocation(trucks: dict, dist: dict, rates: dict, capacity: dict,
                        km_per_litre: float, diesel: float) -> dict:
    """Integer transportation problem. Returns {(carrier, destination): trucks}."""
    dests = [d for d in trucks if trucks[d] > 0]
    if not dests:
        return {}
    cost = cost_matrix({d: dist[d] for d in dests}, rates, km_per_litre, diesel)
    prob = pulp.LpProblem("ffc_dispatch", pulp.LpMinimize)
    x = {(c, d): pulp.LpVariable(f"x_{c}_{d.replace(' ', '_')}", lowBound=0, cat="Integer")
         for c in CARRIERS for d in dests}
    prob += pulp.lpSum(cost[k] * x[k] for k in x)
    for d in dests:
        prob += pulp.lpSum(x[c, d] for c in CARRIERS) == trucks[d], f"demand_{d.replace(' ', '_')}"
    for c in CONTRACTED:
        prob += pulp.lpSum(x[c, d] for d in dests) <= capacity[c], f"fleet_{c}"
    status = _solve(prob)
    if pulp.LpStatus[status] != "Optimal":
        raise RuntimeError(f"Solver status: {pulp.LpStatus[status]}")
    return {k: int(round(v.value())) for k, v in x.items() if v.value() and round(v.value()) > 0}


@dataclass(frozen=True)
class CurrentPractice:
    """How FFC dispatches today, estimated from the Jul-Sep 2026 Shipments log
    (same method as the report's benchmark in analysis.py)."""
    mix: dict          # destination -> {contracted carrier: share of that destination's contracted trips}
    overall: dict      # contracted mix over all destinations (fallback)
    b0: float          # ad-hoc trips per day = b0 + b1 x total trips per day  (OLS)
    b1: float

    def adhoc_share(self, trucks_today: float) -> float:
        if trucks_today <= 0:
            return 0.0
        return min(1.0, max(0.0, (self.b0 + self.b1 * trucks_today) / trucks_today))


def current_practice(shipments: pd.DataFrame, start="2026-07-01", end="2026-09-30") -> CurrentPractice:
    s = shipments[(shipments["dt"] >= start) & (shipments["dt"] < pd.Timestamp(end) + pd.Timedelta(days=1))]
    con = s[s["con"] != ADHOC]
    mix = {d: g["con"].value_counts(normalize=True).to_dict() for d, g in con.groupby("dest")}
    overall = con["con"].value_counts(normalize=True).to_dict()
    daily = s.groupby("date").agg(trips=("con", "size"), adhoc=("con", lambda x: (x == ADHOC).sum()))
    x, y = daily["trips"].astype(float), daily["adhoc"].astype(float)
    b1 = float(((x - x.mean()) * (y - y.mean())).sum() / ((x - x.mean()) ** 2).sum())
    b0 = float(y.mean() - b1 * x.mean())
    return CurrentPractice(mix=mix, overall=overall, b0=b0, b1=b1)


def baseline_allocation(trucks: dict, practice: CurrentPractice, capacity: dict) -> dict:
    """'Current method' as expected (fractional) trucks, like the report's benchmark:
    1. ad-hoc share of today's trucks from the regression on daily volume;
    2. the remaining trucks to each destination split by that destination's
       historical contracted-carrier mix;
    3. trucks above a contracted carrier's capacity overflow to ad-hoc."""
    total = sum(n for n in trucks.values() if n > 0)
    ad = practice.adhoc_share(total)
    alloc: dict = {}
    for d, n in trucks.items():
        if n <= 0:
            continue
        mix = practice.mix.get(d) or practice.overall
        for c, sh in mix.items():
            alloc[c, d] = alloc.get((c, d), 0.0) + n * (1 - ad) * sh
        alloc[ADHOC, d] = alloc.get((ADHOC, d), 0.0) + n * ad
    for c in CONTRACTED:
        used = sum(v for (cc, _), v in alloc.items() if cc == c)
        if used > capacity[c]:
            keep = capacity[c] / used
            for (cc, d) in [k for k in alloc if k[0] == c]:
                moved = alloc[cc, d] * (1 - keep)
                alloc[cc, d] -= moved
                alloc[ADHOC, d] = alloc.get((ADHOC, d), 0.0) + moved
    return {k: v for k, v in alloc.items() if v > 1e-9}


def allocation_cost(alloc: dict, dist: dict, rates: dict, km_per_litre: float, diesel: float) -> dict:
    freight = sum(n * rates[c] * dist[d] for (c, d), n in alloc.items())
    fuel = sum(n * 2 * dist[d] / km_per_litre * diesel for (c, d), n in alloc.items())
    return {"freight": freight, "fuel": fuel, "total": freight + fuel,
            "trucks": sum(alloc.values()),
            "adhoc": sum(n for (c, _), n in alloc.items() if c == ADHOC)}


# ---------------------------------------------------------------- full plan
@dataclass
class Plan:
    demand: dict
    routes: dict                 # destination -> chosen route row
    blocked: list                # destinations skipped (no open route)
    trucks: dict                 # destination -> trucks needed
    capacity: dict               # carrier -> max trucks today
    allocation: dict             # (carrier, destination) -> trucks
    baseline: dict               # (carrier, destination) -> expected trucks (fractional)
    cost: dict
    baseline_cost: dict
    diesel: float
    km_per_litre: float
    truck_capacity: float
    rates: dict
    warnings: list = field(default_factory=list)

    @property
    def tonnes(self) -> float:
        return sum(self.demand[d] for d in self.trucks)

    @property
    def saving(self) -> float:
        return self.baseline_cost["total"] - self.cost["total"]

    @property
    def saving_pct(self) -> float:
        b = self.baseline_cost["total"]
        return self.saving / b if b else 0.0

    def matrix(self, which: str = "allocation") -> pd.DataFrame:
        alloc = getattr(self, which)
        dests = [d for d in self.trucks if self.trucks[d] > 0]
        fractional = which == "baseline"
        m = pd.DataFrame(0, index=CARRIERS, columns=dests, dtype=float if fractional else int)
        for (c, d), n in alloc.items():
            m.loc[c, d] = n
        m["Total"] = m.sum(axis=1)
        m.loc["Total"] = m.sum(axis=0)
        return m.round(2) if fractional else m

    def dispatch_sheet(self, names: dict | None = None) -> pd.DataFrame:
        """One row per truck. Full loads first; the last truck to a destination
        carries the remainder."""
        rows = []
        for d in self.trucks:
            if self.trucks[d] == 0:
                continue
            r = self.routes[d]
            km = float(r["Distance (km)"])
            remaining = self.demand[d]
            for c in CARRIERS:
                for _ in range(self.allocation.get((c, d), 0)):
                    load = min(self.truck_capacity, remaining)
                    remaining = round(remaining - load, 6)
                    tc = trip_cost(self.rates[c], km, self.km_per_litre, self.diesel)
                    rows.append({
                        "Contractor": c,
                        "Contractor name": (names or {}).get(c, c),
                        "Destination": d, "Route ID": r["Route"],
                        "Route description": r["Route Description"],
                        "Load (t)": round(load, 2), "Distance (km)": km,
                        "Freight (Rs)": round(tc["freight"]), "Fuel (Rs)": round(tc["fuel"]),
                        "Trip cost (Rs)": round(tc["total"])})
        df = pd.DataFrame(rows)
        if not df.empty:
            df.insert(0, "Truck #", range(1, len(df) + 1))
        return df


def plan_day(demand: dict, data: Dataset, closed: set, diesel: float,
             trips_per_truck: float = 1.0, practice: CurrentPractice | None = None) -> Plan:
    """Run steps 1-3 for one day's demand {destination: tonnes}."""
    warnings = []
    routes, blocked = choose_routes(data.routes, closed, data.destinations)
    blocked_with_demand = [d for d in blocked if demand.get(d, 0) > 0]
    for d in blocked_with_demand:
        warnings.append(f"{d}: every route is closed - {demand[d]:,.1f} t NOT planned today.")
    trucks = {d: trucks_needed(demand.get(d, 0), data.truck_capacity) for d in routes}
    dist = {d: float(routes[d]["Distance (km)"]) for d in routes}
    capacity = contractor_capacity(data.fleet, trips_per_truck)
    alloc = optimise_allocation(trucks, dist, data.rates, capacity, data.km_per_litre, diesel)
    practice = practice or current_practice(data.shipments)
    base = baseline_allocation(trucks, practice, capacity)
    return Plan(demand={d: float(demand.get(d, 0)) for d in data.destinations},
                routes=routes, blocked=blocked_with_demand, trucks=trucks, capacity=capacity,
                allocation=alloc, baseline=base,
                cost=allocation_cost(alloc, dist, data.rates, data.km_per_litre, diesel),
                baseline_cost=allocation_cost(base, dist, data.rates, data.km_per_litre, diesel),
                diesel=diesel, km_per_litre=data.km_per_litre, truck_capacity=data.truck_capacity,
                rates=data.rates, warnings=warnings)


def timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- Excel export
def plan_to_excel(plan: Plan, names: dict | None = None, plan_date: str = "") -> bytes:
    """Dispatch sheet + allocation matrix + summary as a formatted .xlsx (bytes)."""
    import io

    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheet = plan.dispatch_sheet(names)
    summary = pd.DataFrame([
        ("Plan date", plan_date or datetime.now().strftime("%Y-%m-%d")),
        ("Generated", timestamp()),
        ("Total tonnes", round(plan.tonnes, 2)),
        ("Trucks", plan.cost["trucks"]),
        ("Ad-hoc trucks", plan.cost["adhoc"]),
        ("Freight (Rs)", round(plan.cost["freight"])),
        ("Fuel (Rs)", round(plan.cost["fuel"])),
        ("Total cost (Rs)", round(plan.cost["total"])),
        ("Cost per tonne (Rs/t)", round(plan.cost["total"] / plan.tonnes, 2) if plan.tonnes else 0),
        ("Current-method cost (Rs)", round(plan.baseline_cost["total"])),
        ("Saving (Rs)", round(plan.saving)),
        ("Saving (%)", round(plan.saving_pct * 100, 2)),
        ("Diesel price (Rs/L)", plan.diesel),
        ("Fuel average (km/L, round trip)", plan.km_per_litre),
        ("Skipped (no open route)", ", ".join(plan.blocked) or "-"),
    ], columns=["Item", "Value"])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        sheet.to_excel(xw, sheet_name="Dispatch sheet", index=False)
        plan.matrix("allocation").to_excel(xw, sheet_name="Allocation (trucks)")
        plan.matrix("baseline").to_excel(xw, sheet_name="Current method (trucks)")
        summary.to_excel(xw, sheet_name="Summary", index=False)
        head = PatternFill("solid", fgColor="00703C")
        for ws in xw.book.worksheets:
            for cell in ws[1]:
                cell.fill, cell.font = head, Font(bold=True, color="FFFFFF")
                cell.alignment = Alignment(wrap_text=True, vertical="center")
            for i, col in enumerate(ws.columns, start=1):
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 48)
            ws.freeze_panes = "A2"
        ws = xw.book["Dispatch sheet"]
        hdr = [c.value for c in ws[1]]
        for name in ("Freight (Rs)", "Fuel (Rs)", "Trip cost (Rs)"):
            if name in hdr:
                col = get_column_letter(hdr.index(name) + 1)
                for c in ws[col][1:]:
                    c.number_format = "#,##0"
    return buf.getvalue()
