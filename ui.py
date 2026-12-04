"""Shared Streamlit helpers: cached data, sidebar settings, theme CSS."""
from __future__ import annotations

import streamlit as st

from data import Dataset, load_data

GREEN = "#00703C"
GREEN_DARK = "#004D29"
GREEN_LIGHT = "#E8F3EC"

CSS = f"""
<style>
  .block-container {{ padding-top: 2rem; max-width: 1300px; }}
  h1, h2, h3 {{ color: {GREEN_DARK}; }}
  [data-testid="stSidebar"] {{ background: {GREEN_LIGHT}; }}
  .ffc-banner {{
      background: linear-gradient(90deg, {GREEN_DARK} 0%, {GREEN} 100%);
      color: #fff; padding: 1.1rem 1.4rem; border-radius: 10px; margin-bottom: 1.2rem;
  }}
  .ffc-banner h1 {{ color: #fff; margin: 0; font-size: 1.7rem; }}
  .ffc-banner p {{ color: #DDEFE4; margin: .25rem 0 0 0; font-size: .95rem; }}
  [data-testid="stMetric"] {{
      background: #fff; border: 1px solid #D5E6DB; border-left: 5px solid {GREEN};
      border-radius: 8px; padding: .7rem .9rem;
  }}
  [data-testid="stMetricLabel"] p {{ color: #4A5B50; font-weight: 600; }}
  [data-testid="stMetricValue"] {{ font-size: 1.55rem; }}
  .ffc-note {{ color: #5C6B61; font-size: .88rem; }}
</style>
"""


def setup_page(title: str, subtitle: str = "", icon: str = "🚚") -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="ffc-banner"><h1>{title}</h1><p>{subtitle}</p></div>',
                unsafe_allow_html=True)


@st.cache_resource(show_spinner="Reading ffc_data_set_TLM_group_7.xlsx ...")
def get_data() -> Dataset:
    return load_data()


def _persist(key: str) -> None:
    st.session_state[key] = st.session_state["_w_" + key]


def _persistent_number(label: str, key: str, default: float, **kw) -> float:
    """number_input whose value survives page switches (Streamlit drops widget
    state for widgets not rendered on the current page)."""
    st.session_state.setdefault(key, default)
    st.session_state["_w_" + key] = st.session_state[key]
    st.sidebar.number_input(label, key="_w_" + key, on_change=_persist, args=(key,), **kw)
    return float(st.session_state[key])


def sidebar_settings(data: Dataset) -> tuple[float, float]:
    """Render the shared sidebar. Returns (diesel Rs/L, trips per truck per day)."""
    st.sidebar.markdown("### ⚙️ Settings")
    diesel = _persistent_number(
        "Diesel price (Rs/L)", "diesel", data.latest_diesel, min_value=1.0, max_value=2000.0,
        step=0.5, format="%.2f",
        help=f"Default = latest value in the Fuel prices sheet ({data.latest_diesel_month}).")
    tpd = _persistent_number(
        "Trips per truck per day", "trips_per_truck", 1.0, min_value=0.1, max_value=5.0, step=0.1,
        format="%.1f",
        help="Daily capacity of a contracted carrier = floor(fleet size × this value).")
    if st.sidebar.button("Reset to defaults", width="stretch"):
        st.session_state["diesel"] = data.latest_diesel
        st.session_state["trips_per_truck"] = 1.0
        st.rerun()
    st.sidebar.markdown("---")
    st.sidebar.markdown(
        f"**Plant data (from Excel)**  \n"
        f"Truck capacity: **{data.truck_capacity:g} t**  \n"
        f"Fuel average: **{data.km_per_litre:g} km/L** (round trip)  \n"
        f"Loading bays: **{data.loading_bays}** · Gate hours: **{data.gate_hours:g} h**")
    rates = " · ".join(f"{c} {r:g}" for c, r in data.rates.items())
    st.sidebar.caption(f"Freight Rs/km: {rates}")
    return diesel, tpd


# chart colours: brand green for single-series charts; validated categorical slots otherwise
SERIES = ["#2a78d6", "#eb6834", "#1baf7a"]     # slots 1-3 (blue, orange, aqua)
MUTED = "#9AA59E"


def style_fig(fig, height: int = 360, legend: bool = True):
    """Recessive axes/grid, thin bars, consistent margins. The title is removed
    from the figure (see ``chart``) so it can never collide with the legend."""
    fig.update_layout(
        title=None, height=height, margin=dict(l=10, r=10, t=36 if legend else 10, b=10),
        bargap=0.35, bargroupgap=0.08, font=dict(size=13), showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
        hoverlabel=dict(font_size=13))
    fig.update_xaxes(showgrid=False, linewidth=1, title_standoff=8)
    fig.update_yaxes(gridwidth=1, zeroline=False, title_standoff=8)
    fig.update_traces(selector=dict(type="bar"), marker_line_width=0)
    return fig


def chart(fig, height: int = 360, legend: bool = True) -> None:
    """Render a Plotly figure with its title as a Streamlit heading above it."""
    title = fig.layout.title.text
    if title:
        st.markdown(f"**{title}**")
    st.plotly_chart(style_fig(fig, height, legend), width="stretch")


def rs(x: float, digits: int = 0) -> str:
    return f"Rs {x:,.{digits}f}"


def rs_m(x: float) -> str:
    return f"Rs {x / 1e6:,.2f}M"
