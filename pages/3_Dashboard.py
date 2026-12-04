"""Dashboard: historical performance from the Shipments and Monthly demand sheets."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data import ADHOC, CARRIERS
from ui import GREEN, SERIES, chart, get_data, rs, rs_m, setup_page, sidebar_settings

setup_page("Dashboard", "Historical performance: Shipments (Jul–Sep 2026) and Monthly demand (Oct 2024 – Sep 2026)", "📊")
data = get_data()
sidebar_settings(data)

s = data.shipments
m = data.monthly_demand
hist_diesel = float(data.plant["Average diesel price (Jul-Sep 2026)"])
SEASONS = ["Off-peak", "Rabi peak (Dec-Feb)", "Kharif peak (May-Jul)"]
SEASON_COLOR = dict(zip(SEASONS, SERIES))

# ---------------------------------------------------------------- KPIs
freight = (s["con"].map(data.rates) * s["dist"]).sum()
fuel = (2 * s["dist"] / data.km_per_litre).sum() * hist_diesel
total = freight + fuel
tonnes = s["load"].sum()
adhoc = int((s["con"] == ADHOC).sum())
fill = 1 - m["Unfulfilled (t)"].sum() / m["Demand (t)"].sum()

k = st.columns(5)
k[0].metric("Total cost (Jul–Sep)", rs_m(total), help=f"Freight {rs_m(freight)} + fuel {rs_m(fuel)}")
k[1].metric("Cost per tonne", rs(total / tonnes) + "/t", help=f"{tonnes:,.0f} t over {len(s):,} trips")
k[2].metric("Ad-hoc trips", f"{adhoc:,}", help=f"{adhoc / len(s) * 100:.1f}% of {len(s):,} trips")
k[3].metric("Fill rate", f"{fill * 100:.1f}%", help="Dispatched ÷ demand, Oct 2024 – Sep 2026")
k[4].metric("Avg queue wait", f"{s['wait'].mean():.1f} h", help="Wait in queue at the plant gate, Jul–Sep 2026")
st.caption(f"Cost = rate × km + (2 × km ÷ {data.km_per_litre:g} km/L) × diesel, priced at the Jul–Sep 2026 "
           f"average diesel Rs {hist_diesel}/L (Plant data). The sidebar diesel price is not used on this page.")

# ---------------------------------------------------------------- demand
left, right = st.columns([3, 2], gap="large")
with left:
    mt = m.groupby("Month").agg(demand=("Demand (t)", "sum"), season=("Season", "first")).reset_index()
    fig = go.Figure()
    for sn in SEASONS:
        g = mt[mt["season"] == sn]
        fig.add_bar(x=g["Month"], y=g["demand"], name=sn, marker_color=SEASON_COLOR[sn],
                    hovertemplate="%{x|%b %Y}<br>" + sn + "<br>%{y:,.0f} t<extra></extra>")
    fig.update_layout(title="Monthly demand by season", yaxis_title="Demand (t)", bargap=0.25)
    fig.update_xaxes(dtick="M2", tickformat="%b\n%Y")
    chart(fig)
with right:
    sf = m.groupby("Season")[["Demand (t)", "Unfulfilled (t)"]].sum()
    sf["fill"] = 1 - sf["Unfulfilled (t)"] / sf["Demand (t)"]
    sf = sf.reindex(SEASONS)
    fig = go.Figure()
    for sn in SEASONS:
        fig.add_scatter(x=[sf.loc[sn, "fill"]], y=[sn], mode="markers+text", name=sn,
                        marker=dict(size=16, color=SEASON_COLOR[sn], line=dict(width=2, color="white")),
                        text=[f"{sf.loc[sn, 'fill'] * 100:.1f}%"], textposition="top center",
                        textfont=dict(color="#333"),
                        hovertemplate=sn + "<br>Fill rate %{x:.2%}<br>Unfulfilled "
                        f"{sf.loc[sn, 'Unfulfilled (t)']:,.0f} t<extra></extra>")
    fig.update_layout(title="Fill rate by season")
    fig.update_xaxes(range=[0.90, 1.0], tickformat=".0%", title="Fill rate (axis starts at 90%)", showgrid=True)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    chart(fig, legend=False)

# ---------------------------------------------------------------- trips
left, right = st.columns(2, gap="large")
with left:
    tc = s["con"].value_counts().reindex(CARRIERS, fill_value=0)
    fig = go.Figure(go.Bar(
        x=CARRIERS, y=tc.values,
        marker_color=[SERIES[1] if c == ADHOC else GREEN for c in CARRIERS],
        customdata=[data.contractor_names.get(c, c) for c in CARRIERS],
        text=[f"{v:,}" for v in tc.values], textposition="outside", cliponaxis=False,
        hovertemplate="%{x} · %{customdata}<br>%{y:,} trips<extra></extra>"))
    fig.update_layout(title="Trips by contractor (Jul–Sep 2026)", yaxis_title="Trips")
    fig.add_annotation(x=ADHOC, y=tc[ADHOC], text="spot market", showarrow=False, yshift=34,
                       font=dict(color=SERIES[1], size=12))
    chart(fig, legend=False)
with right:
    det = s[(~s["main"]) & (s["reason"] == "No major disruption")]
    dc = det["dest"].value_counts().reindex(data.destinations, fill_value=0).sort_values()
    main_km = dict(zip(data.routes.loc[data.routes["Main Route?"] == "Yes", "Destination"],
                       data.routes.loc[data.routes["Main Route?"] == "Yes", "Distance (km)"]))
    extra_km = (det["dist"] - det["dest"].map(main_km)).groupby(det["dest"]).sum().reindex(dc.index, fill_value=0)
    fig = go.Figure(go.Bar(
        x=dc.values, y=dc.index, orientation="h", marker_color=GREEN,
        text=[f"{v}" if v else "" for v in dc.values], textposition="outside", cliponaxis=False,
        customdata=extra_km.values,
        hovertemplate="%{y}<br>%{x} detour trips<br>%{customdata:,.0f} extra km<extra></extra>"))
    fig.update_layout(title=f"Detour trips with no disruption: {len(det)} trips, "
                            f"{extra_km.sum():,.0f} extra km", xaxis_title="Trips on a non-main route")
    fig.update_xaxes(showgrid=True)
    fig.update_yaxes(showgrid=False)
    chart(fig, legend=False)

# ---------------------------------------------------------------- ad-hoc vs volume
daily = s.groupby("date").agg(trips=("con", "size"), adhoc=("con", lambda x: (x == ADHOC).sum()))
b1, b0 = np.polyfit(daily["trips"], daily["adhoc"], 1)
r2 = np.corrcoef(daily["trips"], daily["adhoc"])[0, 1] ** 2
xs = np.array([daily["trips"].min(), daily["trips"].max()])
fig = go.Figure()
fig.add_scatter(x=daily["trips"], y=daily["adhoc"], mode="markers", name="Day",
                marker=dict(size=9, color=GREEN, opacity=0.75, line=dict(width=1.5, color="white")),
                customdata=daily.index.strftime("%a %d %b"),
                hovertemplate="%{customdata}<br>%{x} trips, %{y} ad-hoc<extra></extra>")
fig.add_scatter(x=xs, y=b0 + b1 * xs, mode="lines", name="OLS fit",
                line=dict(color=SERIES[1], width=2), hoverinfo="skip")
fig.add_annotation(x=xs[1], y=b0 + b1 * xs[1], text=f"ad-hoc = {b0:.2f} + {b1:.3f} × trips  (R² = {r2:.2f})",
                   showarrow=False, xanchor="right", yshift=18, font=dict(color="#333"))
fig.update_layout(title="Ad-hoc trips per day vs total trips per day (Jul–Sep 2026)",
                  xaxis_title="Total trips per day", yaxis_title="Ad-hoc trips per day")
fig.update_xaxes(showgrid=True)
chart(fig, 400)

with st.expander("Data tables"):
    t1, t2, t3 = st.tabs(["Monthly demand", "Trips by contractor", "Daily trips"])
    t1.dataframe(mt.assign(Month=mt["Month"].dt.strftime("%b %Y")), hide_index=True, width="stretch")
    t2.dataframe(pd.DataFrame({"Carrier": CARRIERS, "Trips": tc.values,
                               "Share": (tc / tc.sum()).map("{:.1%}".format).values}),
                 hide_index=True, width="stretch")
    t3.dataframe(daily.reset_index().assign(date=lambda d: d["date"].dt.date), hide_index=True,
                 width="stretch")
