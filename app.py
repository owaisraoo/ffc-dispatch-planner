"""FFC Dispatch Planner - entry point.

Run:  streamlit run app.py
"""
import streamlit as st

st.set_page_config(page_title="FFC Dispatch Planner", page_icon="🚚", layout="wide")

nav = st.navigation([
    st.Page("home.py", title="Home", icon="🏠", default=True),
    st.Page("pages/1_Daily_Plan.py", title="Daily Plan", icon="📋"),
    st.Page("pages/2_Route_Status.py", title="Route Status", icon="🛣️"),
    st.Page("pages/3_Dashboard.py", title="Dashboard", icon="📊"),
])
nav.run()
