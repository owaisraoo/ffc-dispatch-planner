import math
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data import ADHOC, CONTRACTED, DemandError, load_data, validate_demand  # noqa: E402
from model import (choose_routes, contractor_capacity, load_route_status, plan_day,  # noqa: E402
                   save_route_status, trip_cost, trucks_needed)


@pytest.fixture(scope="module")
def data():
    return load_data()


def heavy_demand(data, tonnes=2000):
    return {d: tonnes for d in data.destinations}


# ------------------------------------------------------------ data sanity
def test_data_loaded_from_workbook(data):
    assert len(data.destinations) == 10
    assert data.truck_capacity == 40
    assert data.km_per_litre == pytest.approx(2.42)
    assert data.fleet == {"C01": 27, "C02": 21, "C03": 20, "C04": 11, "C05": 21}
    assert data.rates == {"C01": 505, "C02": 520, "C03": 550, "C04": 540, "C05": 495, "ADHOC": 675}
    assert data.latest_diesel == pytest.approx(400.7)
    assert data.route_distance()["R14"] == 570


# ------------------------------------------------------------ cost formula
def test_cost_formula_matches_hand_calculation():
    # C05 to Rahim Yar Khan on R06 (98 km), diesel Rs 374.53, 2.42 km/L
    # freight = 495 x 98 = 48,510
    # fuel    = 2 x 98 / 2.42 x 374.53 = 80.9917 L x 374.53 = 30,333.83
    # total   = 78,843.83
    c = trip_cost(495, 98, 2.42, 374.53)
    assert c["freight"] == pytest.approx(48510)
    assert c["fuel"] == pytest.approx(30333.83, abs=0.01)
    assert c["total"] == pytest.approx(78843.83, abs=0.01)


def test_plan_cost_equals_sum_of_dispatch_sheet(data):
    plan = plan_day({"Multan": 410, "Quetta": 75}, data, set(), 400.7)
    sheet = plan.dispatch_sheet()
    assert sheet["Trip cost (Rs)"].sum() == pytest.approx(plan.cost["total"], abs=len(sheet))
    # Multan R12 347 km by cheapest carrier C05
    expect = 495 * 347 + 2 * 347 / 2.42 * 400.7
    assert sheet[sheet.Destination == "Multan"]["Trip cost (Rs)"].iloc[0] == round(expect)


# ------------------------------------------------------------ trucks
def test_trucks_needed_rounds_up():
    assert trucks_needed(0, 40) == 0
    assert trucks_needed(40, 40) == 1
    assert trucks_needed(40.01, 40) == 2
    assert trucks_needed(120, 40) == 3
    assert trucks_needed(0.1 + 0.2 + 39.7, 40) == 1  # float noise


@pytest.mark.parametrize("tpd", [1.0, 0.5, 2.0])
def test_plan_never_exceeds_fleet(data, tpd):
    plan = plan_day(heavy_demand(data), data, set(), 400.7, trips_per_truck=tpd)
    cap = contractor_capacity(data.fleet, tpd)
    for c in CONTRACTED:
        used = sum(n for (cc, _), n in plan.allocation.items() if cc == c)
        assert used <= cap[c], f"{c} uses {used} > {cap[c]}"
        used_b = sum(n for (cc, _), n in plan.baseline.items() if cc == c)
        assert used_b <= cap[c] + 1e-9, f"baseline {c} uses {used_b} > {cap[c]}"   # fractional


def test_every_destination_demand_is_covered(data):
    demand = {d: 37.5 + 13 * i for i, d in enumerate(data.destinations)}
    plan = plan_day(demand, data, set(), 400.7)
    sheet = plan.dispatch_sheet()
    for d, t in demand.items():
        n = sum(v for (_, dd), v in plan.allocation.items() if dd == d)
        assert n == math.ceil(t / 40)
        assert n * 40 >= t
        assert sheet[sheet.Destination == d]["Load (t)"].sum() == pytest.approx(t)
    assert (sheet["Load (t)"] <= 40).all()


def test_adhoc_only_when_contracted_fleet_full(data):
    small = plan_day({"Multan": 400}, data, set(), 400.7)
    assert small.cost["adhoc"] == 0
    big = plan_day(heavy_demand(data), data, set(), 400.7)
    cap = contractor_capacity(data.fleet, 1.0)
    if big.cost["adhoc"] > 0:
        for c in CONTRACTED:
            assert sum(n for (cc, _), n in big.allocation.items() if cc == c) == cap[c]


def test_baseline_follows_destination_mix_and_covers_demand(data):
    p = plan_day({"Quetta": 400, "Faisalabad": 400}, data, set(), 400.7)
    q = {c: n for (c, d), n in p.baseline.items() if d == "Quetta"}
    assert sum(q.values()) == pytest.approx(10)
    assert max(q, key=q.get) == "C04"           # C04 runs most Quetta trips in the log
    f = {c: n for (c, d), n in p.baseline.items() if d == "Faisalabad"}
    assert max(f, key=f.get) == "C03"


def test_optimised_never_costs_more_than_baseline(data):
    for demand in [heavy_demand(data, 300), heavy_demand(data, 2000), {"Faisalabad": 800}]:
        p = plan_day(demand, data, set(), 400.7)
        assert p.cost["total"] <= p.baseline_cost["total"] + 1e-6


# ------------------------------------------------------------ routes
def test_shortest_open_route_chosen(data):
    chosen, blocked = choose_routes(data.routes, set(), data.destinations)
    assert not blocked
    assert chosen["Sukkur"]["Route"] == "R04"
    assert chosen["Quetta"]["Route"] == "R16"
    chosen, _ = choose_routes(data.routes, {"R04", "R16"}, data.destinations)
    assert chosen["Sukkur"]["Route"] == "R05"
    assert chosen["Quetta"]["Route"] == "R17"


def test_closed_routes_never_used(data):
    closed = {"R04", "R06", "R08", "R10", "R12", "R14", "R16"}
    plan = plan_day(heavy_demand(data, 500), data, closed, 400.7)
    sheet = plan.dispatch_sheet()
    assert not set(sheet["Route ID"]) & closed
    assert set(sheet["Route ID"]) >= {"R05", "R07", "R09", "R11", "R13", "R15", "R17"}


def test_destination_with_no_open_route_is_skipped_with_warning(data):
    plan = plan_day({"Sukkur": 200, "Multan": 100}, data, {"R04", "R05"}, 400.7)
    assert plan.blocked == ["Sukkur"]
    assert any("Sukkur" in w for w in plan.warnings)
    assert all(d != "Sukkur" for (_, d) in plan.allocation)
    assert sum(plan.allocation.values()) == 3


def test_route_status_round_trip(data, tmp_path):
    f = tmp_path / "rs.json"
    st = load_route_status(data.routes, f)
    assert all(v["open"] for v in st.values())
    st["R04"].update(open=False, reason="Flooding")
    save_route_status(st, f)
    again = load_route_status(data.routes, f)
    assert again["R04"] == {"open": False, "reason": "Flooding", "updated": ""}


# ------------------------------------------------------------ input validation
def test_validation_rejects_negative_and_unknown(data):
    with pytest.raises(DemandError, match="negative"):
        validate_demand(pd.DataFrame({"Destination": ["Multan"], "Demand": [-5]}), data.destinations)
    with pytest.raises(DemandError, match="unknown destination"):
        validate_demand(pd.DataFrame({"Destination": ["Lahore"], "Demand": [40]}), data.destinations)
    with pytest.raises(DemandError, match="not a number"):
        validate_demand(pd.DataFrame({"Destination": ["Multan"], "Demand": ["abc"]}), data.destinations)
    with pytest.raises(DemandError, match="more than once"):
        validate_demand(pd.DataFrame({"Destination": ["Multan", "multan"], "Demand": [1, 2]}),
                        data.destinations)


def test_validation_accepts_good_input(data):
    out = validate_demand(pd.DataFrame({"destination": [" multan", "Quetta"],
                                        "Demand today (t)": [120, None]}), data.destinations)
    assert out["Multan"] == 120 and out["Quetta"] == 0 and out["Sukkur"] == 0
