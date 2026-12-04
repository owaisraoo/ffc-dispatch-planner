"""Data loading and cleaning for the FFC Dispatch Planner.

Single source of truth: ``ffc_data_set_TLM_group_7.xlsx``. The workbook is read
with openpyxl ``data_only=True`` so formula cells return Excel's cached values.
If a formula cell comes back empty (file saved by a tool that does not store
cached values), the value is recomputed here from its source columns, using
the same formula as the workbook.

Distances come ONLY from the "Distance (km)" column of the Routes sheet.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
import pandas as pd

DATA_FILE = Path(__file__).parent / "ffc_data_set_TLM_group_7.xlsx"
CONTRACTED = ["C01", "C02", "C03", "C04", "C05"]
ADHOC = "ADHOC"
CARRIERS = CONTRACTED + [ADHOC]


# ---------------------------------------------------------------- helpers
def _read_table(ws, header_row: int = 1) -> pd.DataFrame:
    """Read a sheet into a DataFrame using ``header_row`` as column names.
    Fully empty rows are dropped."""
    rows = list(ws.iter_rows(min_row=header_row, values_only=True))
    header = [str(h).strip() if h is not None else f"col{i}" for i, h in enumerate(rows[0])]
    body = [r for r in rows[1:] if any(v not in (None, "") for v in r)]
    df = pd.DataFrame(body, columns=header)
    return df.loc[:, ~df.columns.str.startswith("col")]


def _find_header_row(ws, first_cell: str) -> int:
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if row and row[0] is not None and str(row[0]).strip() == first_cell:
            return i
    raise ValueError(f"Header '{first_cell}' not found in sheet '{ws.title}'")


def _missing(s: pd.Series) -> pd.Series:
    return s.isna() | (s.astype(str).str.strip() == "")


@dataclass
class Dataset:
    routes: pd.DataFrame            # Route, Destination, Route Description, Main Route?, Distance (km)
    contractors: pd.DataFrame       # ID, Contractor, Trucks, ...
    rates: dict                     # carrier id -> Rs per km
    destinations: list              # ordered destination names (D01..D10)
    plant: dict                     # parameter -> value
    fuel_prices: pd.DataFrame       # Month, Diesel Price (Rs/L)
    shipments: pd.DataFrame
    monthly_demand: pd.DataFrame
    operations: pd.DataFrame
    destination_info: pd.DataFrame
    notes: list = field(default_factory=list)   # data-quality messages

    # convenience accessors
    @property
    def truck_capacity(self) -> float:
        return float(self.plant["Truck capacity"])

    @property
    def km_per_litre(self) -> float:
        return float(self.plant["Fleet fuel average, round trip"])

    @property
    def loading_bays(self) -> int:
        return int(self.plant["Loading bays"])

    @property
    def gate_hours(self) -> float:
        return float(self.plant["Dispatch gate hours per day"])

    @property
    def latest_diesel(self) -> float:
        fp = self.fuel_prices.sort_values("Month")
        return float(fp["Diesel Price (Rs/L)"].iloc[-1])

    @property
    def latest_diesel_month(self) -> str:
        return pd.Timestamp(self.fuel_prices["Month"].max()).strftime("%b %Y")

    @property
    def fleet(self) -> dict:
        c = self.contractors
        return {r.ID: int(r.Trucks) for r in c.itertuples() if r.ID in CONTRACTED}

    @property
    def contractor_names(self) -> dict:
        return dict(zip(self.contractors["ID"], self.contractors["Contractor"]))

    def route_distance(self) -> dict:
        return dict(zip(self.routes["Route"], self.routes["Distance (km)"]))


# ---------------------------------------------------------------- loaders
def _load_plant(wb) -> dict:
    df = _read_table(wb["Plant data"])
    plant = {str(p).strip(): v for p, v in zip(df["Parameter"], df["Value"])}
    # recompute formula cells if cached value missing
    if plant.get("Max trucks dispatched per day") is None:
        plant["Max trucks dispatched per day"] = (
            plant["Loading bays"] * plant["Dispatch gate hours per day"]
            / plant["Average loading time per truck"])
    return plant


def _load_routes(wb, plant) -> pd.DataFrame:
    r = _read_table(wb["Routes"])
    r["Route"] = r["Route"].astype(str).str.strip()
    r["Destination"] = r["Destination"].astype(str).str.strip()
    r["Distance (km)"] = pd.to_numeric(r["Distance (km)"])
    r["Main Route?"] = r["Main Route?"].astype(str).str.strip()
    kmpl = float(plant["Fleet fuel average, round trip"])
    if "Fuel per Round Trip (L)" in r and _missing(r["Fuel per Round Trip (L)"]).any():
        r["Fuel per Round Trip (L)"] = 2 * r["Distance (km)"] / kmpl
    return r


def _load_rates(wb, contractors: pd.DataFrame, routes: pd.DataFrame, notes: list) -> dict:
    """Rs/km per carrier, derived from the Freight rates sheet (Rs per trip on the
    destination's main route / Routes distance). Falls back to the Contractors
    rate column when a Freight rates cell has no cached value."""
    ws = wb["Freight rates"]
    fr = _read_table(ws, _find_header_row(ws, "Destination"))
    main_km = dict(zip(routes.loc[routes["Main Route?"] == "Yes", "Destination"],
                       routes.loc[routes["Main Route?"] == "Yes", "Distance (km)"]))
    contractor_rate = dict(zip(contractors["ID"], pd.to_numeric(contractors.iloc[:, 5], errors="coerce")))
    rates = {}
    for c in CARRIERS:
        per_km = []
        for d, trip in zip(fr["Destination"], fr[c]):
            if trip in (None, "") or pd.isna(trip):
                continue
            km = main_km.get(str(d).strip())
            if km:
                per_km.append(float(trip) / km)
        if per_km:
            rate = round(sum(per_km) / len(per_km), 2)
            if max(per_km) - min(per_km) > 1.0:
                notes.append(f"Freight rates for {c} are not a constant Rs/km (range "
                             f"{min(per_km):.1f}-{max(per_km):.1f}); using the average {rate}.")
        else:
            rate = float(contractor_rate[c])
            notes.append(f"Freight rates for {c} had no values; used Contractors sheet rate {rate}.")
        if abs(rate - float(contractor_rate.get(c, rate))) > 0.5:
            notes.append(f"{c}: Freight rates sheet gives Rs {rate}/km but Contractors sheet says "
                         f"Rs {contractor_rate[c]}/km. Using Freight rates.")
        rates[c] = rate
    return rates


def _load_shipments(wb, routes, plant, notes) -> pd.DataFrame:
    s = _read_table(wb["Shipments"])
    s = s.rename(columns={
        "Dispatch Date & Time": "dt", "Destination": "dest", "Product": "product",
        "Route": "route", "Contractor": "con", "Truck Source (Contracted / Ad-hoc)": "source",
        "Truck Capacity (t)": "cap", "Load (tonnes)": "load", "Wait in Queue (hrs)": "wait",
        "Loading Time (hrs)": "loadt", "Travel Time (hrs)": "travel", "Reason for Delay": "reason",
        "Travel Distance, one way (km)": "dist", "Fuel Average, round trip (km/L)": "kmpl",
        "Fuel Used, Round Trip (L)": "fuel_L", "Fuel Cost (Rs)": "fuel_Rs"})
    s["dt"] = pd.to_datetime(s["dt"])
    s["route"] = s["route"].astype(str).str.strip()
    s["dest"] = s["dest"].astype(str).str.strip()
    s["con"] = s["con"].astype(str).str.strip()
    # recompute formula columns if Excel did not cache them
    km = s["route"].map(dict(zip(routes["Route"], routes["Distance (km)"])))
    n_fix = int(_missing(s["dist"]).sum())
    s["dist"] = pd.to_numeric(s["dist"].where(~_missing(s["dist"]), km))
    kmpl = float(plant["Fleet fuel average, round trip"])
    s["kmpl"] = pd.to_numeric(s["kmpl"].where(~_missing(s["kmpl"]), kmpl))
    speed = float(plant["Average truck speed"])
    s["travel"] = pd.to_numeric(s["travel"].where(~_missing(s["travel"]), (s["dist"] / speed).round(2)))
    s["fuel_L"] = pd.to_numeric(s["fuel_L"].where(~_missing(s["fuel_L"]), (2 * s["dist"] / s["kmpl"]).round(1)))
    avg_diesel = float(plant["Average diesel price (Jul-Sep 2026)"])
    s["fuel_Rs"] = pd.to_numeric(s["fuel_Rs"].where(~_missing(s["fuel_Rs"]), (s["fuel_L"] * avg_diesel).round(0)))
    if n_fix:
        notes.append(f"Recomputed {n_fix} Shipments distances from Routes (no cached values).")
    bad = s["dist"] != km
    if bad.any():
        notes.append(f"{int(bad.sum())} Shipments rows have a distance that differs from Routes; "
                     "Routes distance used.")
        s.loc[bad, "dist"] = km[bad]
    s["main"] = s["route"].map(dict(zip(routes["Route"], routes["Main Route?"]))) == "Yes"
    s["date"] = s["dt"].dt.normalize()
    return s


def _load_monthly_demand(wb) -> pd.DataFrame:
    m = _read_table(wb["Monthly demand"])
    m["Month"] = pd.to_datetime(m["Month"])
    for c in ["Demand (t)", "Dispatched (t)"]:
        m[c] = pd.to_numeric(m[c])
    m["Unfulfilled (t)"] = pd.to_numeric(m["Unfulfilled (t)"].where(
        ~_missing(m["Unfulfilled (t)"]), m["Demand (t)"] - m["Dispatched (t)"]))
    fr = m["Dispatched (t)"] / m["Demand (t)"].where(m["Demand (t)"] != 0)
    m["Fill Rate"] = pd.to_numeric(m["Fill Rate"].where(~_missing(m["Fill Rate"]), fr), errors="coerce")
    return m


def _load_operations(wb, monthly) -> pd.DataFrame:
    o = _read_table(wb["Operations monthly"])
    o["Month"] = pd.to_datetime(o["Month"])
    disp = o["Month"].map(monthly.groupby("Month")["Dispatched (t)"].sum())
    o["Dispatched (t)"] = pd.to_numeric(o["Dispatched (t)"].where(~_missing(o["Dispatched (t)"]), disp))
    return o


def _load_destinations(wb, routes) -> pd.DataFrame:
    d = _read_table(wb["Destinations"])
    d = d[d["ID"].astype(str).str.match(r"D\d+")].copy()
    d["Destination"] = d["Destination"].astype(str).str.strip()
    # distance always from Routes (main route)
    d["Distance (km)"] = d["Main Route"].map(dict(zip(routes["Route"], routes["Distance (km)"])))
    return d.reset_index(drop=True)


def load_data(path: str | Path = DATA_FILE) -> Dataset:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    notes: list = []
    plant = _load_plant(wb)
    routes = _load_routes(wb, plant)
    contractors = _read_table(wb["Contractors"])
    contractors["ID"] = contractors["ID"].astype(str).str.strip()
    rates = _load_rates(wb, contractors, routes, notes)
    dest_info = _load_destinations(wb, routes)
    fuel = _read_table(wb["Fuel prices"])
    fuel["Month"] = pd.to_datetime(fuel["Month"])
    fuel["Diesel Price (Rs/L)"] = pd.to_numeric(fuel["Diesel Price (Rs/L)"])
    shipments = _load_shipments(wb, routes, plant, notes)
    monthly = _load_monthly_demand(wb)
    ops = _load_operations(wb, monthly)
    wb.close()

    unknown = set(routes["Destination"]) - set(dest_info["Destination"])
    if unknown:
        notes.append(f"Routes reference destinations not in Destinations sheet: {sorted(unknown)}")
    return Dataset(routes=routes, contractors=contractors, rates=rates,
                   destinations=list(dest_info["Destination"]), plant=plant,
                   fuel_prices=fuel, shipments=shipments, monthly_demand=monthly,
                   operations=ops, destination_info=dest_info, notes=notes)


# ---------------------------------------------------------------- demand input
class DemandError(ValueError):
    """Raised when user-supplied demand fails validation."""


def validate_demand(df: pd.DataFrame, destinations: list) -> dict:
    """Validate a Destination/Demand table and return {destination: tonnes}.

    Rules: both columns present, destinations must be known, demand numeric and
    >= 0, no duplicate destinations. Destinations not listed get 0 t.
    """
    cols = {c.lower().strip(): c for c in df.columns}
    dcol = cols.get("destination")
    qcol = next((cols[k] for k in cols if k.startswith("demand")), None)
    if dcol is None or qcol is None:
        raise DemandError("Table must have a 'Destination' column and a 'Demand' column.")
    errors = []
    out = {d: 0.0 for d in destinations}
    seen = set()
    lookup = {d.lower(): d for d in destinations}
    for i, (d, q) in enumerate(zip(df[dcol], df[qcol]), start=1):
        if (d is None or (isinstance(d, float) and math.isnan(d)) or str(d).strip() == ""):
            if q is None or str(q).strip() in ("", "nan"):
                continue
            errors.append(f"Row {i}: destination is blank.")
            continue
        name = lookup.get(str(d).strip().lower())
        if name is None:
            errors.append(f"Row {i}: unknown destination '{d}'.")
            continue
        if name in seen:
            errors.append(f"Row {i}: '{name}' is listed more than once.")
            continue
        seen.add(name)
        if q is None or str(q).strip() in ("", "nan"):
            q = 0
        try:
            q = float(q)
        except (TypeError, ValueError):
            errors.append(f"Row {i}: demand for '{name}' is not a number ({q!r}).")
            continue
        if math.isnan(q) or math.isinf(q):
            errors.append(f"Row {i}: demand for '{name}' is not a valid number.")
        elif q < 0:
            errors.append(f"Row {i}: demand for '{name}' is negative ({q:g} t).")
        else:
            out[name] = q
    if errors:
        raise DemandError("\n".join(errors))
    return out


def read_demand_file(name: str, content: bytes) -> pd.DataFrame:
    """Parse an uploaded CSV or Excel demand file."""
    if name.lower().endswith(".csv"):
        return pd.read_csv(io.BytesIO(content))
    if name.lower().endswith((".xlsx", ".xlsm", ".xls")):
        return pd.read_excel(io.BytesIO(content))
    raise DemandError("Upload a .csv or .xlsx file.")
