"""FFC Dispatch Planner - home page (routed from app.py)."""
import pandas as pd
import streamlit as st

from data import CONTRACTED
from model import choose_routes, closed_routes, load_route_status
from ui import get_data, setup_page, sidebar_settings

setup_page("FFC Dispatch Planner",
           "Mirpur Mathelo plant · daily allocation of demand to trucks, contractors and routes")
data = get_data()
diesel, tpd = sidebar_settings(data)

status = load_route_status(data.routes)
closed = closed_routes(status)
chosen, blocked = choose_routes(data.routes, closed, data.destinations)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Destinations", len(data.destinations))
c2.metric("Routes open", f"{len(data.routes) - len(closed)} / {len(data.routes)}")
c3.metric("Contracted fleet", f"{sum(data.fleet.values())} trucks")
c4.metric("Diesel price", f"Rs {diesel:,.2f}/L")

if blocked:
    st.error("No open route to: " + ", ".join(blocked) + ". Open a route on the Route Status page.")
elif closed:
    st.warning(f"{len(closed)} route(s) closed: {', '.join(sorted(closed))}. "
               "The planner is using the shortest open alternative.")

st.markdown("### How the planner works")
st.markdown(f"""
1. **Route choice (shortest path)**: for each destination, take the open route with the smallest
   distance from the *Routes* sheet. Routes closed on the **Route Status** page are excluded.
2. **Trucks needed** = ⌈ demand t ÷ {data.truck_capacity:g} t ⌉. Each truck serves one destination.
3. **Contractor allocation** is an integer transportation problem (PuLP / CBC) that minimises total cost.
   Each destination gets exactly the trucks it needs. A contracted carrier supplies at most
   *fleet × trips per truck per day*. Ad-hoc trucks are unlimited but cost Rs {data.rates['ADHOC']:g}/km,
   so they are used only when the contracted fleet is full.

**Cost of one trip** = rate (Rs/km) × one-way km + (2 × km ÷ {data.km_per_litre:g} km/L) × diesel price.
""")

st.markdown("### Pages")
p1, p2, p3 = st.columns(3)
with p1:
    st.page_link("pages/1_Daily_Plan.py", label="**Daily Plan**: today's truck list", icon="📋")
with p2:
    st.page_link("pages/2_Route_Status.py", label="**Route Status**: open/close routes", icon="🛣️")
with p3:
    st.page_link("pages/3_Dashboard.py", label="**Dashboard**: history", icon="📊")

st.markdown("### Contractors")
con = pd.DataFrame({
    "ID": list(data.rates),
    "Contractor": [data.contractor_names.get(c, c) for c in data.rates],
    "Fleet (trucks)": [str(data.fleet.get(c, "Unlimited")) for c in data.rates],
    "Max trucks today": [str(int(data.fleet[c] * tpd + 1e-9)) if c in CONTRACTED else "Unlimited"
                         for c in data.rates],
    "Rate (Rs/km)": list(data.rates.values()),
})
st.dataframe(con, hide_index=True, width="stretch")

if data.notes:
    with st.expander("Data-quality notes"):
        for n in data.notes:
            st.write("•", n)
st.caption("Data source: ffc_data_set_TLM_group_7.xlsx · TLM Group 7 university project prototype")
