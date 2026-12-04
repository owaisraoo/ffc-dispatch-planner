"""Route Status: open/close routes (saved to route_status.json) and show the route each destination uses."""
import pandas as pd
import streamlit as st

from model import (choose_routes, closed_routes, default_route_status, load_route_status,
                   save_route_status, timestamp)
from ui import get_data, setup_page, sidebar_settings

setup_page("Route Status", "Open or close routes. The Daily Plan always uses the shortest open route.", "🛣️")
data = get_data()
sidebar_settings(data)

status = load_route_status(data.routes)
routes = data.routes

# ---------------------------------------------------------------- routes in use now
chosen, blocked = choose_routes(routes, closed_routes(status), data.destinations)
main_km = dict(zip(routes.loc[routes["Main Route?"] == "Yes", "Destination"],
                   routes.loc[routes["Main Route?"] == "Yes", "Distance (km)"]))
rows = []
for d in data.destinations:
    r = chosen.get(d)
    rows.append({
        "Destination": d,
        "Route in use": r["Route"] if r else "— none open —",
        "Description": r["Route Description"] if r else "",
        "Distance (km)": r["Distance (km)"] if r else None,
        "Extra km vs main": (r["Distance (km)"] - main_km[d]) if r else None,
        "Status": "✅ Main route" if r and r["Main Route?"] == "Yes" else ("↪️ Alternate" if r else "⛔ Blocked"),
    })
st.subheader("Routes in use now")
if blocked:
    st.error("No open route for: " + ", ".join(blocked) + ". Demand for these destinations will be skipped.")
st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
             column_config={"Distance (km)": st.column_config.NumberColumn(format="%d"),
                            "Extra km vs main": st.column_config.NumberColumn(format="%+d")})

# ---------------------------------------------------------------- editor
st.subheader("Open / close routes")
st.caption("Change toggles and reasons, then press **Save route status**. Saved to `route_status.json`.")
with st.form("route_form"):
    new = {}
    cols = st.columns(2, gap="large")
    for i, d in enumerate(data.destinations):
        with cols[i % 2].container(border=True):
            st.markdown(f"**{d}**")
            for r in routes[routes["Destination"] == d].sort_values("Distance (km)").to_dict("records"):
                rid = r["Route"]
                cur = status[rid]
                a, b = st.columns([3, 2])
                tag = "main" if r["Main Route?"] == "Yes" else "alternate"
                is_open = a.toggle(f"{rid} · {r['Distance (km)']:g} km · {tag}",
                                   value=cur["open"], key=f"open_{rid}")
                reason = b.text_input("Reason", value=cur["reason"], key=f"reason_{rid}",
                                      placeholder="Reason if closed", label_visibility="collapsed")
                a.caption(r["Route Description"] + (f" · updated {cur['updated']}" if cur.get("updated") else ""))
                new[rid] = {"open": is_open, "reason": reason.strip()}
    saved = st.form_submit_button("💾 Save route status", type="primary", width="stretch")

if saved:
    missing = [rid for rid, v in new.items() if not v["open"] and not v["reason"]]
    out = {}
    for rid, v in new.items():
        changed = v["open"] != status[rid]["open"] or v["reason"] != status[rid]["reason"]
        out[rid] = {**v, "updated": timestamp() if changed else status[rid].get("updated", "")}
    save_route_status(out)
    st.session_state["route_msg"] = ("Saved. " + (f"Tip: add a reason for closed route(s) {', '.join(missing)}." if missing else ""))
    st.rerun()

if msg := st.session_state.pop("route_msg", None):
    st.success(msg)

if st.button("Reopen all routes"):
    save_route_status(default_route_status(routes))
    for k in list(st.session_state):
        if k.startswith(("open_", "reason_")):
            del st.session_state[k]
    st.session_state["route_msg"] = "All routes reopened."
    st.rerun()
