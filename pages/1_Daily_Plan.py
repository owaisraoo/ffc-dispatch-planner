"""Daily Plan: enter today's demand -> routes, trucks, contractor allocation, dispatch sheet."""
import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data import ADHOC, CARRIERS, DemandError, read_demand_file, validate_demand
from model import closed_routes, current_practice, load_route_status, plan_day, plan_to_excel
from ui import SERIES, chart, get_data, rs, rs_m, setup_page, sidebar_settings

setup_page("Daily Plan", "Enter today's demand → optimised truck, contractor and route allocation", "📋")
data = get_data()
diesel, tpd = sidebar_settings(data)
ss = st.session_state
ship = data.shipments
dest_info = data.destination_info.set_index("Destination")


# ---------------------------------------------------------------- demand input
def demand_frame(values: dict) -> pd.DataFrame:
    return pd.DataFrame({
        "Destination": data.destinations,
        "Province": [dest_info.loc[d, "Province"] for d in data.destinations],
        "Demand today (t)": [float(values.get(d, 0)) for d in data.destinations],
    })


def avg_day() -> dict:
    t = ship.groupby("dest")["load"].sum() / ship["date"].nunique()
    return {d: round(float(t.get(d, 0)) / 5) * 5 for d in data.destinations}


def log_day(day) -> dict:
    t = ship[ship["date"] == pd.Timestamp(day)].groupby("dest")["load"].sum()
    return {d: round(float(t.get(d, 0)), 2) for d in data.destinations}


def set_demand(values: dict, source: str) -> None:
    ss.demand_df = demand_frame(values)
    ss.demand_source = source
    ss.editor_ver = ss.get("editor_ver", 0) + 1
    ss.pop("plan", None)


if "demand_df" not in ss:
    set_demand(avg_day(), "Jul–Sep 2026 average day")

st.subheader("1 · Today's demand")
left, right = st.columns([3, 2], gap="large")
with right:
    st.markdown("**Prefill the table**")
    mode = st.radio("Prefill", ["Jul–Sep 2026 average day", "A day from the Shipments log", "All zero"],
                    label_visibility="collapsed")
    day = None
    if mode == "A day from the Shipments log":
        day = st.date_input("Day", value=dt.date(2026, 8, 12), min_value=ship["dt"].min().date(),
                            max_value=ship["dt"].max().date())
    if st.button("Apply prefill", width="stretch"):
        if mode == "Jul–Sep 2026 average day":
            set_demand(avg_day(), mode)
        elif mode == "All zero":
            set_demand({}, mode)
        else:
            set_demand(log_day(day), f"Shipments log, {day:%d %b %Y}")
        st.rerun()

    st.markdown("**…or upload a file**")
    up = st.file_uploader("CSV or Excel with columns Destination, Demand", type=["csv", "xlsx"],
                          label_visibility="collapsed")
    if up is not None and ss.get("upload_id") != up.file_id:
        ss.upload_id = up.file_id
        try:
            vals = validate_demand(read_demand_file(up.name, up.getvalue()), data.destinations)
            set_demand(vals, f"Uploaded file {up.name}")
            st.rerun()
        except (DemandError, ValueError) as e:
            ss.upload_error = str(e)
    if ss.get("upload_error") and up is not None:
        st.error("Upload rejected:\n\n" + ss.upload_error.replace("\n", "  \n"))
    elif up is None:
        ss.pop("upload_error", None)
    template = pd.DataFrame({"Destination": data.destinations, "Demand": 0}).to_csv(index=False)
    st.download_button("Download CSV template", template, "demand_template.csv", "text/csv",
                       width="stretch")

with left:
    st.caption(f"Source: {ss.demand_source}. Edit the green column, then press **Generate plan**.")
    edited = st.data_editor(
        ss.demand_df, key=f"editor_{ss.editor_ver}", hide_index=True, width="stretch",
        disabled=["Destination", "Province"], num_rows="fixed",
        column_config={"Demand today (t)": st.column_config.NumberColumn(
            "Demand today (t)", min_value=0.0, step=0.5, format="%.2f", required=True)})
    total_t = pd.to_numeric(edited["Demand today (t)"], errors="coerce").fillna(0).sum()
    st.markdown(f'<span class="ffc-note">Total: <b>{total_t:,.1f} t</b> '
                f'≈ {total_t / data.truck_capacity:,.1f} truck-loads</span>', unsafe_allow_html=True)
    go_btn = st.button("🚚 Generate plan", type="primary", width="stretch")

status = load_route_status(data.routes)
closed = closed_routes(status)

if go_btn:
    try:
        demand = validate_demand(edited[["Destination", "Demand today (t)"]], data.destinations)
    except DemandError as e:
        st.error("Please fix the demand table:\n\n" + str(e).replace("\n", "  \n"))
        st.stop()
    if sum(demand.values()) == 0:
        st.warning("All demand is zero. Nothing to plan.")
        st.stop()
    with st.spinner("Solving the transportation problem (CBC)…"):
        ss.plan = plan_day(demand, data, closed, diesel, tpd)
        ss.plan_settings = (diesel, tpd, frozenset(closed))

plan = ss.get("plan")
if plan is None:
    st.stop()
if ss.plan_settings != (diesel, tpd, frozenset(closed)):
    st.info("Settings or route status changed since this plan was generated. Press **Generate plan** to refresh.")

# ---------------------------------------------------------------- results
st.divider()
st.subheader("2 · Plan")
for w in plan.warnings:
    st.error("⚠️ " + w)
if closed:
    st.caption("Closed routes excluded: " + ", ".join(sorted(closed)))

c = plan.cost
k = st.columns(5)
k[0].metric("Total tonnes", f"{plan.tonnes:,.1f} t")
k[1].metric("Trucks", f"{c['trucks']:,}")
k[2].metric("Total cost", rs_m(c["total"]), help=f"Freight {rs(c['freight'])} + fuel {rs(c['fuel'])}")
k[3].metric("Cost per tonne", rs(c["total"] / plan.tonnes) + "/t" if plan.tonnes else "–")
k[4].metric("Ad-hoc trucks", f"{c['adhoc']:,}",
            help="Spot-market trucks. Used only when contracted carriers are at capacity.")

cap_txt = " · ".join(f"{cc} {plan.capacity[cc]}" for cc in plan.capacity)
st.caption(f"Contracted capacity today (fleet × {tpd:g} trips/truck/day): {cap_txt} · "
           f"Diesel Rs {plan.diesel:,.2f}/L")

tab_m, tab_s, tab_r = st.tabs(["Allocation matrix", "Dispatch sheet", "Routes used"])
with tab_m:
    m = plan.matrix("allocation")

    def shade(v):
        return "background-color: #CFE7D8; font-weight: 600" if isinstance(v, (int, float)) and v > 0 else "color: #B8C2BB"
    st.dataframe(m.style.map(shade), width="stretch")
    st.caption("Truck counts, contractor (rows) × destination (columns). "
               + " · ".join(f"{i} = {n}" for i, n in data.contractor_names.items() if i != ADHOC))
with tab_s:
    sheet = plan.dispatch_sheet(data.contractor_names)
    st.dataframe(sheet, hide_index=True, width="stretch", height=420,
                 column_config={
                     "Load (t)": st.column_config.NumberColumn(format="%.2f"),
                     "Distance (km)": st.column_config.NumberColumn(format="%d"),
                     "Freight (Rs)": st.column_config.NumberColumn(format="localized"),
                     "Fuel (Rs)": st.column_config.NumberColumn(format="localized"),
                     "Trip cost (Rs)": st.column_config.NumberColumn(format="localized")})
with tab_r:
    rr = pd.DataFrame([{
        "Destination": d, "Route ID": r["Route"], "Route description": r["Route Description"],
        "Main route?": r["Main Route?"], "Distance (km)": r["Distance (km)"],
        "Demand (t)": plan.demand[d], "Trucks": plan.trucks[d]} for d, r in plan.routes.items()])
    st.dataframe(rr, hide_index=True, width="stretch")

xlsx = plan_to_excel(plan, data.contractor_names, dt.date.today().isoformat())
st.download_button("⬇️ Download dispatch sheet (Excel)", xlsx,
                   f"FFC_dispatch_{dt.date.today():%Y%m%d}.xlsx",
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")

# ---------------------------------------------------------------- comparison
st.divider()
st.subheader("3 · Comparison with the current method")
b = plan.baseline_cost
k = st.columns(4)
k[0].metric("Current method", rs_m(b["total"]),
            help=f"{b['trucks']:.0f} trucks, of which {b['adhoc']:.1f} ad-hoc (expected)")
k[1].metric("Optimised plan", rs_m(c["total"]))
k[2].metric("Saved", rs(plan.saving))
k[3].metric("Saved (%)", f"{plan.saving_pct * 100:.2f}%")

practice = current_practice(data.shipments)
left, right = st.columns([3, 2], gap="large")
with left:
    opt_n = [sum(n for (cc, _), n in plan.allocation.items() if cc == x) for x in CARRIERS]
    base_n = [sum(n for (cc, _), n in plan.baseline.items() if cc == x) for x in CARRIERS]
    fig = go.Figure([
        go.Bar(name="Current method", x=CARRIERS, y=base_n, marker_color=SERIES[0],
               hovertemplate="%{x}<br>Current method: %{y:.1f} trucks (expected)<extra></extra>"),
        go.Bar(name="Optimised", x=CARRIERS, y=opt_n, marker_color=SERIES[1],
               hovertemplate="%{x}<br>Optimised: %{y} trucks<extra></extra>")])
    fig.update_layout(title="Trucks per carrier", barmode="group", yaxis_title="Trucks")
    chart(fig, 340)
with right:
    total_trucks = sum(plan.trucks.values())
    st.markdown("**How the current method is modelled**")
    st.markdown(
        f"This is the report's benchmark method, estimated from the Jul–Sep 2026 Shipments log. "
        f"It uses the same routes and truck counts as the optimised plan, so the saving comes "
        f"**only from contractor allocation**.\n\n"
        f"1. **Ad-hoc share**: ad-hoc trips/day = {practice.b0:.2f} + {practice.b1:.3f} × trips/day "
        f"(OLS). With {total_trucks} trucks today that's "
        f"**{practice.adhoc_share(total_trucks) * 100:.1f}%**.\n"
        f"2. **The rest** go to contracted carriers in each destination's own historical mix (table).\n"
        f"3. Trucks above a carrier's fleet limit go to ad-hoc.\n\n"
        f"Truck counts are *expected* values, so they can be fractional.")
mix = pd.DataFrame(practice.mix).T.reindex(index=data.destinations, columns=CARRIERS[:-1]).fillna(0)
with st.expander("Historical contracted-carrier mix by destination (Jul–Sep 2026)"):
    st.dataframe((mix * 100).round(1).astype(str) + "%", width="stretch")
with st.expander("Current-method allocation matrix (expected trucks)"):
    st.dataframe(plan.matrix("baseline"), width="stretch")
