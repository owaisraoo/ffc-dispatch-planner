# FFC Dispatch Planner

Prototype web app for FFC's **Mirpur Mathelo** fertilizer plant. It replaces the manual daily job of
allocating demand to trucks, contractors and routes. Built for the TLM Group 7 university project. The
model follows the report's method: shortest path → trucks needed → integer transportation problem.

All data is read from **`ffc_data_set_TLM_group_7.xlsx`** (the only data source).

## Pages

| Page | What it does |
|---|---|
| **Home** (`app.py`) | Overview, current route situation, contractor capacities. |
| **Daily Plan** | Enter or upload today's demand (t) per destination → **Generate plan** → summary cards, allocation matrix (contractor × destination), truck-by-truck dispatch sheet, comparison with the current method, Excel download. |
| **Route Status** | Open/close each route with a reason (saved to `route_status.json`); shows which route each destination uses now. |
| **Dashboard** | Historical KPIs and charts from the Shipments (Jul–Sep 2026) and Monthly demand (Oct 2024 – Sep 2026) sheets. |

Sidebar settings (shared by all pages): **diesel price** (default = latest value in *Fuel prices*) and
**trips per truck per day** (default 1).

## The model

```
Cost of one truck trip = freight  (contractor rate Rs/km × one-way km)
                       + fuel     (round-trip km ÷ km/L × diesel Rs/L)
```

1. **Route choice (shortest path):** for each destination, take the open route with the smallest
   *Distance (km)* in the Routes sheet. Closed routes (from `route_status.json`) are excluded. A destination
   with no open route is skipped and the app shows a warning.
2. **Trucks needed** = ⌈demand t ÷ truck capacity⌉. Each truck goes to one destination (no multi-drop).
3. **Contractor allocation (integer transportation problem, PuLP + CBC):**
   `x[c,d]` = integer trucks from carrier *c* to destination *d*; minimise Σ cost[c,d]·x[c,d]
   subject to Σ_c x[c,d] = trucks[d] and Σ_d x[c,d] ≤ ⌊fleet[c] × trips per truck per day⌋ for each
   contracted carrier. ADHOC is unlimited and priced at its own (highest) rate, so it is only used when
   the contracted fleet is full.

**Current-method baseline (Daily Plan comparison):** the report's benchmark method (as in `analysis.py`),
estimated from the Jul–Sep 2026 Shipments log. It uses the same routes and truck counts as the plan.
1. The ad-hoc share of the day's trucks comes from the OLS regression *ad-hoc trips/day = −3.24 + 0.203 ×
   trips/day*, clipped to 0–100%.
2. The remaining trucks for each destination are split by **that destination's own** historical
   contracted-carrier mix (e.g. C04 runs 66% of contracted Quetta trips; C03 runs about half of Faisalabad).
3. Trucks above a carrier's capacity go to ad-hoc.

Trucks are *expected* (fractional) values with no rounding, so small destinations don't bias the mix.
Over the quarter this reproduces the actual carriers' cost on main routes to within 0.02%.

Data sources:

| Parameter | Sheet |
|---|---|
| Distances | Routes → *Distance (km)* (only source of distances) |
| Truck capacity, fuel average (km/L, round trip), loading bays, gate hours | Plant data |
| Fleet sizes | Contractors |
| Rates (Rs/km) | Freight rates (C01–C05, ADHOC); Rs per trip ÷ main-route km |
| Default diesel price | Fuel prices (latest month) |

Formula cells are read with `openpyxl` (`data_only=True`). If a cached value is missing, `data.py`
recomputes it from its source columns with the same formula as the workbook.

## Project structure

```
app.py                 Entry point: page navigation (streamlit run app.py)
home.py                Home page
pages/1_Daily_Plan.py  Daily plan
pages/2_Route_Status.py
pages/3_Dashboard.py
data.py                Excel loading, cleaning, demand validation
model.py               Route choice, trucks, PuLP optimisation, baseline, Excel export
ui.py                  Shared sidebar, theme, chart styling
route_status.json      Open/closed state of each route
sanity_check.py        Runs the model on Jul–Sep 2026 and prints the quarterly cost
tests/test_model.py    pytest suite
analysis.py            Original report analysis script (reference only, not used by the app)
```

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

The app opens at http://localhost:8501.

Tests and the report sanity check:

```bash
pytest -q
python sanity_check.py
```

> **Apple Silicon Macs:** PuLP's bundled CBC binary for macOS is x86-only. `requirements.txt`
> therefore installs `cbcbox` (a native CBC build) on arm64 Macs only, and `model.py` falls back to it
> automatically. Linux and Windows (including Streamlit Cloud) use PuLP's bundled CBC.

## Deploy free on Streamlit Community Cloud

1. Create a GitHub repository and push this folder: all `.py` files, `pages/`, `tests/`,
   `requirements.txt`, `route_status.json`, `.streamlit/config.toml` and
   **`ffc_data_set_TLM_group_7.xlsx`**. Do not push `.venv/`.
   ```bash
   git init && git add . && git commit -m "FFC Dispatch Planner"
   git branch -M main
   git remote add origin https://github.com/<you>/ffc-dispatch-planner.git
   git push -u origin main
   ```
2. Go to <https://share.streamlit.io>, sign in with GitHub, click **Create app** → *Deploy a public app
   from GitHub*.
3. Choose the repository, branch `main`, main file path **`app.py`**. Under *Advanced settings* choose
   Python 3.12. Click **Deploy**.
4. After a minute or two you get a public `https://<name>.streamlit.app` URL. Every push to `main`
   redeploys the app.

Notes for the cloud version:
- `route_status.json` is written to the app container's disk. Changes survive while the app is running
  but are **reset to the version in GitHub** when the app restarts or redeploys. That is fine for a
  prototype. For production, keep route status in a database or a Google Sheet.
- The data file is public if the repository is public. Use a private repository if the data is
  confidential (Community Cloud supports private repos).

## Sanity check vs the report

`python sanity_check.py` runs the daily model on every day of Jul–Sep 2026 (Shipments grouped by
day) and prints the quarterly totals. See the section *Reconciliation with the report* below.

### Reconciliation with the report

Output of `python sanity_check.py` at the report's diesel price (Jul–Sep 2026 average, Rs 374.53/L):

| Quarterly cost, Jul–Sep 2026 | This app | Report |
|---|---|---|
| **A** Actual dispatches as logged (2,629 trips, 235 ad-hoc, 324 non-main-route trips) | **Rs 583.21M** | Rs 583.2M ✅ |
| A′ Same carriers, every trip on the main route (routing only) | Rs 565.75M (−17.5M) | |
| **B** Current-method baseline (destination mix + ad-hoc regression, main routes) | Rs 565.85M (≈ A′, +0.02%) | |
| **C** Optimised daily plan, 1 trip/truck/day (app default) | **Rs 538.15M** (0 ad-hoc, −7.7% vs A) | Rs 541.1M (−7.2%) |
| C Optimised daily plan, 0.5 trips/truck/day | Rs 541.13M (10 ad-hoc, −7.2% vs A) | Rs 541.1M ✅ |

**Why the default optimised figure is Rs 3.0M (0.6%) below the report.** The cost formula, rates,
distances and route choice are identical. Only the fleet-capacity constraint differs:

- The report's model (`analysis.py`) solves **one problem per week**. Capacity is in **truck-hours**:
  12 available hours per truck per day against a cycle time of queue wait + loading + 2 × km ÷ 40 km/h
  + 1 h unloading. A Faisalabad round trip takes about 37 truck-hours, so the long routes use up the fleet
  and some trips go to dearer carriers or ad-hoc trucks.
- This app solves **one problem per day**, as specified. Capacity is **fleet × trips per truck per day**,
  with any trip length counting as one trip. At the default of 1 trip/truck/day the 100 contracted trucks
  can cover about 100 trips a day, but Jul–Sep averaged about 29. Capacity never binds, ad-hoc is never
  needed, and every truck goes to the cheapest carriers (C05, then C01), which gives a lower cost.
- At **0.5 trips/truck/day** (each truck available every other day, roughly the report's truck-hour
  assumption on average) the app reproduces the report's **Rs 541.1M**.

The truck count matches either way: ⌈daily tonnes per destination ÷ 40⌉ gives exactly the 2,629 logged trips.

**Diesel price.** The app's default diesel is the *latest* Fuel prices value (Rs 400.7/L, Sep 2026), as
specified. The report used the Jul–Sep average (Rs 374.53/L). At Rs 400.7 every figure is higher
(A = Rs 598.1M, C = Rs 552.6M). Set the sidebar to 374.53 to reproduce the report.

**Daily Plan "% saved" vs the report's 7.2%.** The in-app comparison holds routes fixed and compares
contractor allocation only (B → C, about 4.9% over the quarter). The report's 7.2% also includes
removing the 293 undisrupted detour trips (A → A′, Rs 17.5M).
