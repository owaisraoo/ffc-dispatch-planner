"""FFC Mirpur Mathelo distribution - Group 7 TLM project analysis.
Benchmark (current system) statistics + proposed optimisation model + scenarios.
Only course methods: descriptive stats, Poisson/exponential, M/M/s, Little's law,
OLS regression (simple/multiple, segmentation), shortest path, transportation/integer programming.
"""
import json, math
import numpy as np, pandas as pd
from scipy import stats
from scipy.optimize import milp, LinearConstraint, Bounds

X = 'data/ffc.xlsx'
R = {}

# ---------------------------------------------------------------- load
s = pd.read_excel(X, 'Shipments')
s.columns = ['dt','dest','prod','route','con','src','cap','load','wait','loadt','travel',
             'reason','dist','fuelavg','fuelL','fuelRs']
routes = pd.read_excel(X, 'Routes')
routes.columns = ['route','dest','desc','main','rdist','spd','fuelrt']
con = pd.read_excel(X, 'Contractors')
con.columns = ['id','name','trucks','cap','terms','rate']
dem = pd.read_excel(X, 'Monthly demand')
dem.columns = ['month','season','dest','demand','disp','unf','fill']
dst = pd.read_excel(X, 'Destinations')
dst.columns = ['id','dest','prov','mainroute','dist','avgdem','peakdem','peakmonth','storage']
ops = pd.read_excel(X, 'Operations monthly')
ops.columns = ['month','queue','loadmin','disp','tpd']
fuelp = pd.read_excel(X, 'Fuel prices'); fuelp.columns = ['month','diesel']

DIESEL = 374.53          # Rs/L, dataset's Jul-Sep 2026 average
KMPL = 2.42              # round-trip km per litre
SPEED = 40
UNLOAD = 1.0             # h at destination (assumption)
AVAIL_H = 12             # truck-hours/day a contracted truck is available to FFC (50%: rest, maintenance, other clients)
DAYS = 92
RATE = dict(zip(con.id, con.rate))
FLEET = {r.id: int(r.trucks) for r in con.itertuples() if r.id != 'ADHOC'}
CONS = ['C01','C02','C03','C04','C05','ADHOC']
DESTS = list(dst.dest)
MAIN = {r.dest: r.rdist for r in routes[routes.main == 'Yes'].itertuples()}
s['main'] = s.route.map(dict(zip(routes.route, routes.main)))
s['freight'] = s.con.map(RATE) * s.dist
s['delayed'] = s.reason != 'No major disruption'
s['date'] = s.dt.dt.date
s['wk'] = (s.dt - pd.Timestamp('2026-07-01')).dt.days // 7
s['cyc'] = s.wait + s.loadt + 2 * s.travel + UNLOAD

# ================================================================ 1. DEMAND
dem['month'] = pd.to_datetime(dem.month)
mt = dem.groupby('month').agg(demand=('demand','sum'), disp=('disp','sum'), unf=('unf','sum')).reset_index()
mt['season'] = dem.groupby('month').season.first().values
mt['fill'] = mt.disp / mt.demand
seas = dem.groupby('season').agg(demand=('demand','sum'), unf=('unf','sum'), months=('month','nunique'))
seas['fill'] = 1 - seas.unf / seas.demand
seas['avg_month_demand'] = seas.demand / seas.months
R['demand'] = dict(
    months=len(mt), total=float(dem.demand.sum()), unfulfilled=float(dem.unf.sum()),
    fill_overall=float(1 - dem.unf.sum() / dem.demand.sum()),
    seasons={k: dict(fill=float(v.fill), avg_month=float(v.avg_month_demand), unf=float(v.unf))
             for k, v in seas.iterrows()},
    peak_ratio=float(seas.loc['Rabi peak (Dec-Feb)', 'avg_month_demand'] / seas.loc['Off-peak', 'avg_month_demand']),
    monthly=mt.assign(month=mt.month.dt.strftime('%Y-%m')).to_dict('records'))
fill_dest_season = dem.pivot_table(index='dest', columns='season', values='fill', aggfunc='mean')
R['demand']['fill_dest_season'] = fill_dest_season.round(4).to_dict()

def ols(y, Xm, names):
    """OLS exactly like Excel's regression tool output."""
    y = np.asarray(y, float); Xm = np.column_stack([np.ones(len(y))] + [np.asarray(c, float) for c in Xm])
    n, k = Xm.shape
    b, *_ = np.linalg.lstsq(Xm, y, rcond=None)
    e = y - Xm @ b
    sse = e @ e; sst = ((y - y.mean()) ** 2).sum()
    r2 = 1 - sse / sst; adj = 1 - (1 - r2) * (n - 1) / (n - k)
    s2 = sse / (n - k); se = np.sqrt(np.diag(s2 * np.linalg.inv(Xm.T @ Xm)))
    t = b / se; p = 2 * stats.t.sf(np.abs(t), n - k)
    F = ((sst - sse) / (k - 1)) / s2; pF = stats.f.sf(F, k - 1, n - k)
    return dict(n=n, r2=r2, adj_r2=adj, se=math.sqrt(s2), F=F, sigF=pF,
                coef={nm: dict(b=float(bb), se=float(ss), t=float(tt), p=float(pp))
                      for nm, bb, ss, tt, pp in zip(['Intercept'] + names, b, se, t, p)})

# Direct demand model: monthly demand of a destination zone vs its zone attributes
# (storage capacity = market size proxy, distance = accessibility).
dd = dem.merge(dst[['dest','storage','dist']], on='dest')
pooled = ols(dd.demand, [dd.storage, dd.dist], ['Storage (t)', 'Distance (km)'])
pooled_s = ols(dd.demand, [dd.storage], ['Storage (t)'])
seg = {}
for sname, g in dd.groupby('season'):
    seg[sname] = ols(g.demand, [g.storage], ['Storage (t)'])
R['regression_demand'] = dict(pooled_two_var=pooled, pooled=pooled_s, segmented=seg)

# Peak (Rabi) forecast per destination from segmented model -> peak scenario multiplier
cf = seg['Rabi peak (Dec-Feb)']['coef']
rabi_fc = {r.dest: cf['Intercept']['b'] + cf['Storage (t)']['b'] * r.storage for r in dst.itertuples()}
jas_tons = s.groupby('dest').load.sum() / 3       # avg monthly tonnes Jul-Sep 2026
peak_mult = {d: rabi_fc[d] / jas_tons[d] for d in DESTS}
R['regression_demand']['rabi_forecast'] = {d: round(v, 0) for d, v in rabi_fc.items()}
R['regression_demand']['jas_monthly_tons'] = {d: round(float(v), 0) for d, v in jas_tons.items()}
R['regression_demand']['peak_mult'] = {d: round(v, 3) for d, v in peak_mult.items()}

# ================================================================ 2. PERFORMANCE (queue at plant)
s = s.sort_values('dt')
hr = s.groupby([s.date, s.dt.dt.hour]).size().unstack(fill_value=0)
busy = hr[[11, 12, 13, 14]].values.ravel()            # peak window 11:00-15:00
lam_peak = busy.mean()
k = np.arange(0, busy.max() + 1)
obs = np.bincount(busy, minlength=len(k)) / len(busy)
pois = stats.poisson.pmf(k, lam_peak)
ia = s.groupby('date').dt.diff().dt.total_seconds().dropna() / 3600
R['poisson'] = dict(lam_peak=float(lam_peak), var_peak=float(busy.var()), k=k.tolist(),
                    observed=obs.tolist(), poisson=pois.tolist(),
                    ia_mean_h=float(ia.mean()), ia_sd_h=float(ia.std()), ia_cv=float(ia.std() / ia.mean()),
                    hourly_avg={int(h): float(v) for h, v in s.groupby(s.dt.dt.hour).size().div(DAYS).items()})

def mms(lam, mu, c):
    rho = lam / (c * mu)
    if rho >= 1: return dict(rho=rho, Pw=1, Lq=float('inf'), Wq=float('inf'))
    a = lam / mu
    p0 = 1 / (sum(a ** n / math.factorial(n) for n in range(c)) + a ** c / (math.factorial(c) * (1 - rho)))
    pw = a ** c / (math.factorial(c) * (1 - rho)) * p0          # Erlang C
    Lq = pw * rho / (1 - rho); Wq = Lq / lam
    return dict(rho=rho, P0=p0, Pw=pw, Lq=Lq, Wq=Wq, W=Wq + 1 / mu, L=Lq + a)

mu = 1 / s.loadt.mean()
R['queue'] = dict(mu=float(mu), loadt=float(s.loadt.mean()), obs_wait=float(s.wait.mean()),
                  obs_wait_p90=float(s.wait.quantile(.9)),
                  by_bays={c: mms(lam_peak, mu, c) for c in range(3, 7)},
                  lam_day=float(len(s) / DAYS / 18))
R['queue']['little_L_yard'] = R['queue']['lam_day'] * R['queue']['obs_wait']   # Little's law
R['queue']['truck_hours_queue'] = float(s.wait.sum())
R['queue']['idle_truck_equiv'] = float(s.wait.sum() / (DAYS * AVAIL_H))
qreg = ols(ops.queue, [ops.tpd], ['Trucks per day'])
R['regression_queue'] = qreg
R['ops'] = ops.assign(month=pd.to_datetime(ops.month).dt.strftime('%Y-%m')).to_dict('records')

# ================================================================ 3. BENCHMARK (current system, Jul-Sep 2026)
def pm_from_trips(df):
    """performance measures for a trip-level frame with columns con, dist, n(trips), tons"""
    n = df.n.sum()
    return dict(trips=float(n), adhoc=float(df.loc[df.con == 'ADHOC', 'n'].sum()),
                km=float((df.dist * df.n).sum()),
                freight=float((df.con.map(RATE) * df.dist * df.n).sum()),
                fuel_L=float((2 * df.dist / KMPL * df.n).sum()))

bm = s.assign(n=1)
BM = pm_from_trips(bm)
BM['fuel_Rs'] = BM['fuel_L'] * DIESEL
BM['fuel_Rs_dataset'] = float(s.fuelRs.sum())
BM['total'] = BM['freight'] + BM['fuel_Rs']
BM['tons'] = float(s.load.sum())
BM['delayed_exp'] = float(s.delayed.sum())
R['benchmark'] = BM
alt = s[s.main == 'No']
R['routes'] = dict(alt_trips=int(len(alt)), alt_share=float(len(alt) / len(s)),
                   alt_undisrupted=int((alt.reason == 'No major disruption').sum()),
                   extra_km=float((alt.dist - alt.dest.map(MAIN)).sum()),
                   extra_freight=float(((alt.dist - alt.dest.map(MAIN)) * alt.con.map(RATE)).sum()),
                   by_dest=alt.groupby('dest').size().to_dict())
R['contractor_current'] = dict(
    trips=s.con.value_counts().to_dict(),
    share=s.con.value_counts(normalize=True).round(4).to_dict(),
    delay_rate=s.groupby('con').delayed.mean().round(4).to_dict(),
    freight=s.groupby('con').freight.sum().to_dict())
daily = s.groupby('date').agg(trips=('n' if 'n' in s else 'load', 'size'),
                              adhoc=('src', lambda x: (x == 'Ad-hoc').sum()))
adreg = ols(daily.adhoc, [daily.trips], ['Trips per day'])
R['regression_adhoc'] = adreg
R['daily'] = dict(trips=daily.trips.tolist(), adhoc=daily.adhoc.tolist())
DELAY = s.groupby('con').delayed.mean().to_dict()

# ================================================================ 4. OPTIMISATION MODEL
def solve_week(T, dist, cap_hours, cyc, delay_cap=None):
    """Integer transportation problem (Hitchcock) for one week.
    T[d] trips required, dist[d] one-way km of chosen route, cap_hours[c] truck-hours,
    cyc[d] truck-hours per trip. Returns x[c][d]."""
    C, D = CONS, DESTS
    nv = len(C) * len(D)
    idx = lambda i, j: i * len(D) + j
    cost = np.array([RATE[c] * dist[d] for c in C for d in D], float)
    A, lb, ub = [], [], []
    for j, d in enumerate(D):                                   # meet demand
        row = np.zeros(nv); row[[idx(i, j) for i in range(len(C))]] = 1
        A.append(row); lb.append(T[d]); ub.append(T[d])
    for i, c in enumerate(C):                                   # contractor capacity
        if c == 'ADHOC': continue
        row = np.zeros(nv)
        for j, d in enumerate(D): row[idx(i, j)] = cyc[d]
        A.append(row); lb.append(0); ub.append(cap_hours[c])
    if delay_cap is not None:                                   # on-time requirement
        row = np.array([DELAY[c] for c in C for d in D], float)
        A.append(row); lb.append(0); ub.append(delay_cap * sum(T.values()))
    res = milp(cost, constraints=LinearConstraint(np.array(A), lb, ub),
               integrality=np.ones(nv), bounds=Bounds(0, np.inf),
               options={'time_limit': 10, 'mip_rel_gap': 1e-4})
    if res.x is None:
        raise RuntimeError(res.message)
    x = np.round(res.x).reshape(len(C), len(D))
    return {c: {d: int(x[i, j]) for j, d in enumerate(D)} for i, c in enumerate(C)}

WQ = s.wait.mean(); LT = s.loadt.mean()
def cyc_of(dist): return {d: WQ + LT + 2 * dist[d] / SPEED + UNLOAD for d in DESTS}

weeks = sorted(s.wk.unique())
wdays = {w: s[s.wk == w].date.nunique() for w in weeks}
wdays = {w: (7 if w < 13 else DAYS - 7 * 13) for w in weeks}
base_T = {w: s[s.wk == w].dest.value_counts().reindex(DESTS, fill_value=0).to_dict() for w in weeks}

ALT_OF = {'Sukkur': 127, 'DG Khan': 372, 'Quetta': 549}   # R05, R09, R17

def run_plan(scn, policy, delay_cap=None):
    """Return PM dict + allocation for a scenario under 'proposed' (IP) or 'benchmark' (current practice)."""
    mult = scn.get('mult', {d: 1.0 for d in DESTS})
    fleet = {c: FLEET[c] * scn.get('fleet', 1.0) for c in FLEET}
    diesel = scn.get('diesel', DIESEL)
    closed = scn.get('closed', [])
    rows = []
    alloc = {c: 0 for c in CONS}
    util = []
    for w in weeks:
        T = {d: int(round(base_T[w][d] * mult[d])) for d in DESTS}
        cap = {c: fleet[c] * wdays[w] * AVAIL_H for c in FLEET}
        if policy == 'proposed':
            dist = {d: (ALT_OF[d] if d in closed else MAIN[d]) for d in DESTS}   # shortest open path
            cyc = cyc_of(dist)
            x = solve_week(T, dist, cap, cyc, delay_cap)
            for c in CONS:
                for d in DESTS:
                    if x[c][d]: rows.append((w, c, d, dist[d], x[c][d]))
        else:   # benchmark: replicate current practice
            wk = s[s.wk == w]
            for d in DESTS:
                g = s[s.dest == d]
                if T[d] == 0: continue
                # current route mix per destination (closed main routes forced to alternate)
                rmix = g.dist.value_counts(normalize=True)
                if d in closed: rmix = pd.Series({ALT_OF[d]: 1.0})
                # current contractor mix (contracted only); ad-hoc share from regression on daily volume
                cmix = g[g.con != 'ADHOC'].con.value_counts(normalize=True)
                for km, pr in rmix.items():
                    for c, pc in cmix.items():
                        rows.append((w, c, d, km, T[d] * pr * pc))
        # nothing else
    df = pd.DataFrame(rows, columns=['wk','con','dest','dist','n'])
    if policy == 'benchmark':
        # ad-hoc usage: predicted by regression adhoc/day = b0 + b1*trips/day, scaled to each week
        b0 = R['regression_adhoc']['coef']['Intercept']['b']; b1 = R['regression_adhoc']['coef']['Trips per day']['b']
        out = []
        for w, g in df.groupby('wk'):
            tpd = g.n.sum() / wdays[w]
            ad_share = max(0.0, min(1.0, (b0 + b1 * tpd) / tpd)) if tpd else 0
            g = g.copy(); adhoc = g.copy()
            g['n'] *= (1 - ad_share); adhoc['n'] *= ad_share; adhoc['con'] = 'ADHOC'
            # capacity overflow -> ad-hoc
            cyc = g.apply(lambda r: WQ + LT + 2 * r.dist / SPEED + UNLOAD, axis=1)
            for c in FLEET:
                m = g.con == c
                used = (cyc[m] * g.n[m]).sum(); capw = fleet[c] * wdays[w] * AVAIL_H
                if used > capw:
                    f = capw / used
                    over = g[m].copy(); over['n'] *= (1 - f); over['con'] = 'ADHOC'
                    g.loc[m, 'n'] *= f; out.append(over)
            out += [g, adhoc]
        df = pd.concat(out).groupby(['wk','con','dest','dist'], as_index=False).n.sum()
    pm = pm_from_trips(df)
    pm['fuel_Rs'] = pm['fuel_L'] * diesel
    pm['total'] = pm['freight'] + pm['fuel_Rs']
    pm['delayed_exp'] = float((df.con.map(DELAY) * df.n).sum())
    pm['truck_hours'] = float(((WQ + LT + 2 * df.dist / SPEED + UNLOAD) * df.n)[df.con != 'ADHOC'].sum())
    pm['fleet_util'] = pm['truck_hours'] / sum(fleet[c] * DAYS * AVAIL_H for c in FLEET)
    pm['alloc'] = df.groupby('con').n.sum().reindex(CONS, fill_value=0).round(1).to_dict()
    pm['alloc_dest'] = df.pivot_table(index='dest', columns='con', values='n', aggfunc='sum', fill_value=0).round(1).to_dict()
    pm['weekly_cost'] = df.assign(c=df.con.map(RATE) * df.dist * df.n).groupby('wk').c.sum().to_dict()
    pm['weekly_util'] = {int(w): float(((WQ + LT + 2 * g.dist / SPEED + UNLOAD) * g.n)[g.con != 'ADHOC'].sum()
                         / sum(fleet[c] * wdays[w] * AVAIL_H for c in FLEET)) for w, g in df.groupby('wk')}
    return pm

SCN = {
    'Base case': {},
    'Peak demand (Rabi)': {'mult': peak_mult},
    'Low demand (-20%)': {'mult': {d: 0.8 for d in DESTS}},
    'Fuel price surge': {'diesel': 480.0},
    'Fleet shortage (-30%)': {'fleet': 0.7},
    'Monsoon flooding': {'closed': ['Sukkur', 'DG Khan', 'Quetta']},
}
ONTIME_CAP = 0.08   # Alt 3: at most 8% of trips expected to be delayed (current 9.2%)
R['scenarios'] = {}
for name, sc in SCN.items():
    b = run_plan(sc, 'benchmark'); p = run_plan(sc, 'proposed')
    r = run_plan(sc, 'proposed', delay_cap=ONTIME_CAP)
    R['scenarios'][name] = dict(benchmark=b, proposed=p, ontime=r)
    print(f"{name:24s} bench {b['total']/1e6:8.1f}M  prop {p['total']/1e6:8.1f}M  "
          f"({(1-p['total']/b['total'])*100:5.1f}%)  ontime {r['total']/1e6:8.1f}M dly {b['delayed_exp']/b['trips']:.3f}/{p['delayed_exp']/p['trips']:.3f}/{r['delayed_exp']/r['trips']:.3f} util {b['fleet_util']:.2f}/{p['fleet_util']:.2f}  adhoc {b['adhoc']:.0f}->{p['adhoc']:.0f}")

# decomposition of base-case saving
base = R['scenarios']['Base case']
# step 1: routing only (keep actual contractors, move every trip to the shortest path)
route_only = s.assign(d2=s.dest.map(MAIN))
r1_freight = float((route_only.con.map(RATE) * route_only.d2).sum())
r1_fuel = float((2 * route_only.d2 / KMPL).sum() * DIESEL)
R['decomposition'] = dict(actual=BM['total'], routing_only=r1_freight + r1_fuel,
                          optimised=base['proposed']['total'], ontime=base['ontime']['total'])
R['benchmark_model_check'] = dict(model=base['benchmark']['total'], actual=BM['total'])
print(json.dumps(R['decomposition'], indent=1))
print('bench model vs actual', base['benchmark']['total'] / 1e6, BM['total'] / 1e6)

# Alt 2: contracted vs ad-hoc mix - how small can the contracted fleet be at Rabi peak?
sweep = []
for f in [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]:
    pk = run_plan({'mult': peak_mult, 'fleet': f}, 'proposed')
    bk = run_plan({'mult': peak_mult, 'fleet': f}, 'benchmark')
    sweep.append(dict(fleet=f, trucks=round(100 * f), adhoc=pk['adhoc'], total=pk['total'], util=pk['fleet_util'],
                      b_adhoc=bk['adhoc'], b_total=bk['total']))
    print('fleet', f, round(pk['adhoc']), round(pk['total'] / 1e6, 1), round(pk['fleet_util'], 2), '| bench', round(bk['adhoc']), round(bk['total'] / 1e6, 1))
R['fleet_sweep'] = sweep

json.dump(R, open('results.json', 'w'), indent=1, default=lambda o: float(o) if isinstance(o, (np.floating, np.integer)) else str(o))
