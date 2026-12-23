"""Screen 1 (site strength) and Screen 2 (fault-dip exposure).

Screen 1, for each site:
    scmva          three-phase short-circuit level at the site bus, MVA (classical model)
    x_over_r       X/R ratio of the Thevenin impedance
    scr_load       scmva / site MW. Shown for context; there is no industry threshold
                   for loads, so it is not flagged.
    dv_inst_pct    estimated instantaneous voltage rise at the site bus if the site
                   trips, from the Thevenin impedance: ΔV ≈ (P·R + Q·X) / S_base, with P the
                   MW the grid loses (trip_mw, net of onsite generation that disconnects) and
                   Q the tripped Mvar
                   (sources behind sub-transient reactance, before any control acts)
    dv_dp, dv_dq   voltage sensitivity at the site bus from the power flow,
                   % per 100 MW and % per 100 Mvar of added site demand
    dv_trip_poi_pct, dv_trip_max_pct
                   steady-state voltage change after the site trips, from the power
                   flow (generators hold their voltage set points, reactive limits
                   enforced; transformer taps and switched shunts do not move), at
                   the site bus and the largest change at any bus
    flag           'flag' / 'watch' / 'ok' by comparing the larger of the post-trip
                   voltage changes with the user's limits

Screen 2, for each pair (site k, fault f): retained voltage at k during a
three-phase bolted fault at f (see zbus.py); f is a bus, or a point along a line.
The site trips when
    retained voltage < ride_through_v_pu  AND  clearing time > the time the site
    rides through at that voltage (ride_through_t_s, or its ride-through curve;
    see sites.py).
"""

from __future__ import annotations

import copy
import math
import warnings
from dataclasses import asdict, dataclass, field

import numpy as np

from .errors import InputError
from .sites import Site
from .zbus import S_BASE_MVA, ImpedanceModel, build_model


@dataclass
class Settings:
    clearing_time_s: float = 0.10      # assumed normal clearing time of a transmission fault
    dv_watch_pct: float = 3.0          # common screening values, not any ISO, RTO or utility criteria
    dv_flag_pct: float = 5.0
    fault_min_kv: float = 0.0          # fault only buses at or above this nominal voltage
    prefault: str = "flat"             # "flat" (1.0 pu) or "powerflow"
    loss_limit_mw: float | None = None  # optional: flag faults that trip more than this (user value)
    line_points_pct: tuple = (50.0,)    # faults along every line at these % of its length; () = bus faults only

    def check(self) -> None:
        if any(not 0 < p < 100 for p in self.line_points_pct):
            raise InputError("--line-faults points must be between 0 and 100 (percent of the line length).")
        if len(set(self.line_points_pct)) != len(self.line_points_pct):
            raise InputError("--line-faults lists the same point twice.")
        if self.clearing_time_s <= 0:
            raise InputError("--clearing-time must be greater than 0 seconds.")
        if not 0 < self.dv_watch_pct <= self.dv_flag_pct:
            raise InputError("Voltage-change limits must satisfy 0 < watch <= flag.")
        if self.prefault not in ("flat", "powerflow"):
            raise InputError("--prefault must be 'flat' or 'powerflow'.")
        if self.fault_min_kv < 0:
            raise InputError("--fault-min-kv cannot be negative.")
        if self.loss_limit_mw is not None and self.loss_limit_mw <= 0:
            raise InputError("--loss-limit must be greater than 0 MW.")


@dataclass
class StrengthRow:
    site_id: str
    bus: object
    p_mw: float
    q_mvar: float
    scmva: float
    x_over_r: float | None
    scr_load: float
    dv_inst_pct: float
    dv_dp_pct_per_100mw: float
    dv_dq_pct_per_100mvar: float
    v_pre_pu: float
    dv_trip_poi_pct: float
    dv_trip_max_pct: float
    dv_trip_max_bus: object
    flag: str
    onsite_mw: float = 0.0            # onsite solar + BESS output (behind the meter)
    net_mw: float | None = None       # demand the grid serves (p_mw - onsite_mw)
    trip_mw: float | None = None      # MW the grid loses when the site trips


@dataclass
class DipResult:
    fault_buses: list                      # bus numbers, in matrix column order
    fault_kv: list[float]
    retained: np.ndarray                   # sites x faults, pu
    trips: np.ndarray                      # sites x faults, bool
    site_ids: list[str]
    site_trip_mw: list[float]
    notes: list[str] = field(default_factory=list)
    fault_info: list[dict] = field(default_factory=list)   # one per fault: kind 'bus' or 'line', and where

    def describe(self, fault) -> str:
        """'bus 16' or 'line 16-17 at 50%'."""
        for f in self.fault_info:
            if f["id"] == fault:
                if f["kind"] == "line":
                    c = f" circuit {f['circuit']}" if f.get("circuit", 1) > 1 else ""
                    return f"line {f['from']}-{f['to']}{c} at {f['pct']:g}%"
                return f"bus {f['bus']}"
        return f"bus {fault}"

    def site_summary(self) -> list[dict]:
        out = []
        for i, sid in enumerate(self.site_ids):
            tripping = [self.fault_buses[j] for j in np.flatnonzero(self.trips[i])]
            order = np.argsort(self.retained[i])
            out.append({
                "site_id": sid,
                "faults_screened": len(self.fault_buses),
                "faults_that_trip": len(tripping),
                "share_of_faults_pct": round(100.0 * len(tripping) / max(len(self.fault_buses), 1), 1),
                "tripping_fault_buses": tripping,
                "lowest_retained_v_pu": [(self.fault_buses[j], round(float(self.retained[i, j]), 4))
                                         for j in order[:5]],
            })
        return out

    def fault_summary(self) -> list[dict]:
        out = []
        kinds = [f["kind"] for f in self.fault_info] or ["bus"] * len(self.fault_buses)
        for j, fb in enumerate(self.fault_buses):
            hit = np.flatnonzero(self.trips[:, j])
            out.append({
                "fault_bus": fb,
                "kind": kinds[j],
                "kv": self.fault_kv[j],
                "sites_tripped": [self.site_ids[i] for i in hit],
                "mw_tripped": round(float(sum(self.site_trip_mw[i] for i in hit)), 3),
            })
        return out


@dataclass
class ScreenResult:
    strength: list[StrengthRow]
    dips: DipResult
    settings: Settings
    notes: list[str]
    common: object = None              # CommonModeResult (Screen 3)
    dynamic: object = None             # dynamics.DynResult of the worst event (Screen 4), or None
    dynamics: list = field(default_factory=list)   # all simulated events, worst first
    dynamic_skipped: str = ""          # why Screen 4 did not run
    pf_voltages: dict = field(default_factory=dict, repr=False)
    dyn_settings: dict = field(default_factory=dict)   # Screen 4 settings used (empty if not run)

    def to_dict(self) -> dict:
        return {
            "settings": asdict(self.settings),
            "screen1_site_strength": [asdict(r) for r in self.strength],
            "screen2_fault_dip_exposure": {
                "sites": self.dips.site_summary(),
                "faults": self.dips.fault_summary(),
                "fault_locations": self.dips.fault_info,
                "retained_voltage_pu": {
                    "sites": self.dips.site_ids,
                    "fault_buses": self.dips.fault_buses,
                    "values": np.round(self.dips.retained, 4).tolist(),
                },
            },
            "screen3_common_mode": self.common.to_dict() if self.common else None,
            "screen4_load_loss_dynamics": ({"settings": _plain_settings(self.dyn_settings),
                                            "events": [e.to_dict() for e in self.dynamics]} if self.dynamics
                                           else {"skipped": self.dynamic_skipped}),
            "notes": self.notes,
        }


@dataclass
class CommonModeResult:
    """Screen 3: demand that one fault can trip at several sites at once."""

    worst_fault_bus: object
    worst_mw: float
    worst_sites: list[str]
    total_site_mw: float
    faults_tripping_any: int
    faults_tripping_multiple_sites: int
    top_faults: list[dict]
    co_trip: dict                     # site -> {site: number of faults that trip both}
    loss_limit_mw: float | None
    faults_over_limit: list[dict]
    trip_sets: list[dict] = field(default_factory=list)   # distinct groups of sites tripped, worst first

    def to_dict(self) -> dict:
        return asdict(self)


def common_mode(dips: DipResult, loss_limit_mw: float | None = None, top: int = 10) -> CommonModeResult:
    """Screen 3 from the Screen 2 trip matrix.

    For every fault: the MW tripped is the sum of each site's trip_mw (see sites.py) over the
    sites whose retained voltage falls below their ride-through threshold.
    Ties in MW are broken by the number of sites, then by the deepest average dip.
    The co-trip table counts, for each pair of sites, the faults that trip both.
    """
    faults = dips.fault_summary()
    # Rank by MW tripped, then by number of sites, then by the deepest average dip
    # (lowest mean retained voltage over all sites), then by bus order.
    mean_v = dips.retained.mean(axis=0)
    order = {f["fault_bus"]: j for j, f in enumerate(faults)}
    ranked = sorted(faults, key=lambda f: (-f["mw_tripped"], -len(f["sites_tripped"]),
                                           round(float(mean_v[order[f["fault_bus"]]]), 9), order[f["fault_bus"]]))
    worst = ranked[0]
    trips = dips.trips.astype(int)
    both = trips @ trips.T
    co = {a: {b: int(both[i, j]) for j, b in enumerate(dips.site_ids)} for i, a in enumerate(dips.site_ids)}
    over = [f for f in ranked if loss_limit_mw is not None and f["mw_tripped"] > loss_limit_mw]
    # Distinct trip sets: faults that trip exactly the same sites form one set. Sets keep
    # the order of their worst (first-ranked) fault, so set 1 always holds the worst fault.
    sets: dict[tuple, dict] = {}
    for f in ranked:
        if f["mw_tripped"] <= 0:
            continue
        key = tuple(f["sites_tripped"])
        if key not in sets:
            sets[key] = {"sites_tripped": list(key), "mw_tripped": f["mw_tripped"],
                         "worst_fault_bus": f["fault_bus"], "fault_buses": []}
        sets[key]["fault_buses"].append(f["fault_bus"])
    trip_sets = [dict(v, n_faults=len(v["fault_buses"])) for v in sets.values()]
    return CommonModeResult(
        worst_fault_bus=worst["fault_bus"] if worst["mw_tripped"] > 0 else None,
        worst_mw=worst["mw_tripped"], worst_sites=worst["sites_tripped"],
        total_site_mw=round(float(sum(dips.site_trip_mw)), 3),
        faults_tripping_any=sum(1 for f in faults if f["sites_tripped"]),
        faults_tripping_multiple_sites=sum(1 for f in faults if len(f["sites_tripped"]) > 1),
        top_faults=[f for f in ranked[:top] if f["mw_tripped"] > 0],
        co_trip=co, loss_limit_mw=loss_limit_mw, faults_over_limit=over, trip_sets=trip_sets)


def run_screens(model, sites: list[Site], settings: Settings | None = None) -> ScreenResult:
    """Run Screens 1 and 2 for all sites on a NetworkModel."""
    settings = settings or Settings()
    settings.check()
    net = model.net
    site_bus = [model.bus_index(s.bus) for s in sites]
    for s, b in zip(sites, site_bus):
        if not bool(net.bus.at[b, "in_service"]):
            raise InputError(f"Site {s.site_id}: bus {s.bus} is out of service.")
    zm = build_model(net)
    notes = list(model.notes) + list(zm.notes)
    rows_z = {b: zm.row(b) for b in set(site_bus)}

    pf = _PowerFlow(net, sites, site_bus)
    strength = []
    for s, b in zip(sites, site_bus):
        zrow = rows_z[b]
        zkk = complex(zrow[zm.pos[b]])
        scmva = S_BASE_MVA / abs(zkk)
        xr = (zkk.imag / zkk.real) if zkk.real > 1e-12 else None
        dv_inst = 100.0 * (s.trip_mw * zkk.real + s.trip_mvar * zkk.imag) / S_BASE_MVA
        sens = pf.sensitivity(s, b)
        trip = pf.trip(s, b)
        worst = max(abs(trip["dv_poi_pct"]), abs(trip["dv_max_pct"]))
        flag = "flag" if worst > settings.dv_flag_pct else "watch" if worst > settings.dv_watch_pct else "ok"
        strength.append(StrengthRow(
            site_id=s.site_id, bus=model.bus_label(b), p_mw=s.p_mw, q_mvar=round(s.q_mvar, 3),
            scmva=round(scmva, 1), x_over_r=round(xr, 2) if xr is not None else None,
            scr_load=round(scmva / s.p_mw, 2), dv_inst_pct=round(dv_inst, 2),
            dv_dp_pct_per_100mw=round(sens["dv_dp"], 3), dv_dq_pct_per_100mvar=round(sens["dv_dq"], 3),
            v_pre_pu=round(pf.v_base[b], 4), dv_trip_poi_pct=round(trip["dv_poi_pct"], 2),
            dv_trip_max_pct=round(trip["dv_max_pct"], 2), dv_trip_max_bus=model.bus_label(trip["max_bus"]),
            flag=flag, onsite_mw=round(s.onsite_mw, 3), net_mw=round(s.net_mw, 3), trip_mw=round(s.trip_mw, 3)))
    notes += pf.notes

    dips = fault_dips(model, zm, sites, site_bus, rows_z, settings,
                      v_pre=pf.v_complex if settings.prefault == "powerflow" else None)
    notes += dips.notes
    notes.append(f"Ride-through check uses an assumed fault clearing time of {settings.clearing_time_s:g} s for every "
                 "fault." + ("" if settings.line_points_pct else " Bus faults only (--line-faults none)."))
    notes.append("Screen 2 uses the initial (sub-transient) voltage dip. During a longer fault the voltage can sag "
                 "further as machine fluxes decay (up to 0.08 pu in the IEEE 14-bus check), so treat sites within about 0.1 pu of their threshold as possibly exposed.")
    notes.append(f"Post-trip voltage-change limits: {settings.dv_watch_pct:g}% (watch) and {settings.dv_flag_pct:g}% "
                 "(flag). The defaults (3% and 5%) are common screening values, not any ISO, RTO or utility "
                 "criteria; set your own with --dv-watch and --dv-flag.")
    common = common_mode(dips, settings.loss_limit_mw)
    if settings.loss_limit_mw is not None:
        notes.append(f"Screen 3 loss limit {settings.loss_limit_mw:g} MW is a user setting.")
    pf_v = {model.bus_label(b): float(pf.v_base[b]) for b in net.bus.index if b in pf.v_base.index}
    return ScreenResult(strength, dips, settings, notes, common=common, pf_voltages=pf_v)


def fault_dips(model, zm: ImpedanceModel, sites, site_bus, rows_z, settings: Settings, v_pre=None) -> DipResult:
    net = model.net
    diag = zm.diag()
    # one fault location per matrix position (buses joined by bus-tie switches are one node)
    cols, seen = [], set()
    for b in sorted(zm.pos):
        p = zm.pos[b]
        name = net.bus.at[b, "name"]
        if p in seen or (isinstance(name, str) and name.startswith("star ")):
            continue
        if float(net.bus.at[b, "vn_kv"]) < settings.fault_min_kv:
            continue
        seen.add(p)
        cols.append(b)
    if not cols:
        raise InputError("No fault buses left to screen (check --fault-min-kv).")
    fpos = np.array([zm.pos[b] for b in cols])
    zff = diag[fpos]
    labels = [model.bus_label(b) for b in cols]
    kv = [float(net.bus.at[b, "vn_kv"]) for b in cols]
    info = [{"id": lab, "kind": "bus", "bus": lab} for lab in labels]
    # Z[k, f] for every site k (rows) and fault f (columns), and Z[f, f]
    zkf = np.array([rows_z[b][fpos] for b in site_bus], dtype=complex).reshape(len(site_bus), len(cols))
    vpre_site = np.array([v_pre[b] for b in site_bus]) if v_pre is not None else np.ones(len(site_bus))
    vpre_f = [v_pre[c] for c in cols] if v_pre is not None else [1.0] * len(cols)

    lines = _line_faults(model, zm, settings)
    if lines:
        z_ij = zm.entries([(zm.pos[f], zm.pos[t]) for _, f, t, _, _, _ in lines])
        extra_z, extra_zff, extra_v = [], [], []
        for (idx, f, t, zc, a, circuit) in lines:
            i, j = zm.pos[f], zm.pos[t]
            zmm = (1 - a) ** 2 * diag[i] + a ** 2 * diag[j] + 2 * a * (1 - a) * z_ij[(i, j)] + a * (1 - a) * zc
            extra_zff.append(zmm)
            extra_z.append([(1 - a) * rows_z[b][i] + a * rows_z[b][j] for b in site_bus])
            extra_v.append((1 - a) * v_pre[f] + a * v_pre[t] if v_pre is not None else 1.0)
            fl, tl = model.bus_label(f), model.bus_label(t)
            pct = round(a * 100, 3)
            lab = f"{fl}-{tl}" + (f"#{circuit}" if circuit > 1 else "") + f"@{pct:g}%"
            labels.append(lab)
            kv.append(float(net.bus.at[f, "vn_kv"]))
            info.append({"id": lab, "kind": "line", "from": fl, "to": tl, "pct": pct, "circuit": circuit,
                         "line": idx})
        zkf = np.hstack([zkf, np.array(extra_z, dtype=complex).T.reshape(len(site_bus), len(lines))])
        zff = np.concatenate([zff, np.array(extra_zff)])
        vpre_f = list(vpre_f) + extra_v
    vpre_f = np.array(vpre_f, dtype=complex)
    retained = np.abs(vpre_site[:, None] - zkf / zff[None, :] * vpre_f[None, :])
    retained = np.clip(retained, 0.0, None)
    trips = np.array([[s.trips(float(v), settings.clearing_time_s) for v in retained[i]]
                      for i, s in enumerate(sites)], dtype=bool).reshape(retained.shape)
    notes = [f"Screen 2 faulted {len(cols)} bus(es)"
             + (f" and {len(lines)} point(s) along lines ({', '.join(f'{p:g}%' for p in settings.line_points_pct)} "
                "of each line's length)" if lines else "")
             + f" with a {'flat 1.0 pu' if v_pre is None else 'power-flow'} pre-fault voltage."]
    if lines and v_pre is not None:
        notes.append("With --prefault powerflow, the pre-fault voltage at a point along a line is interpolated "
                     "between the line's end voltages.")
    if any(s.curve for s in sites):
        notes.append("Sites with a ride-through curve are checked against it (step curve, no interpolation "
                     "between points).")
    return DipResult(
        fault_buses=labels, fault_kv=kv, retained=retained, trips=trips, site_ids=[s.site_id for s in sites],
        site_trip_mw=[s.trip_mw for s in sites], notes=notes, fault_info=info)


def _line_faults(model, zm: ImpedanceModel, settings: Settings) -> list:
    """(line index, from bus, to bus, z of one circuit, fraction, circuit number) per fault point."""
    if not settings.line_points_pct:
        return []
    net = model.net
    out, count = [], {}
    for idx, f, t, zc, _par in sorted(zm.lines, key=lambda li: li[0]):
        if float(net.bus.at[f, "vn_kv"]) < settings.fault_min_kv:
            continue
        key = (min(f, t), max(f, t))
        count[key] = count.get(key, 0) + 1
        for p in sorted(settings.line_points_pct):
            out.append((idx, f, t, zc, p / 100.0, count[key]))
    return out


class _PowerFlow:
    """Power flows with every site's demand added to the network."""

    def __init__(self, net, sites, site_bus):
        import pandapower as pp

        self.pp = pp
        self.work = copy.deepcopy(net)
        self.load_idx = {}
        for s, b in zip(sites, site_bus):
            self.load_idx[s.site_id] = pp.create_load(self.work, b, p_mw=s.net_mw, q_mvar=s.q_mvar,
                                                      name=f"site {s.site_id}")
        self._run(init="auto")
        self.v_base = self.work.res_bus["vm_pu"].copy()
        va = np.deg2rad(self.work.res_bus["va_degree"])
        self.v_complex = (self.work.res_bus["vm_pu"] * np.exp(1j * va)).to_dict()
        self._saved = self.work.res_bus.copy()
        self.notes = ["Power flows: all sites added at full demand (net of any onsite solar and BESS output); "
                      "generator reactive limits enforced; transformer taps and switched shunts held at their "
                      "case positions."]

    def _run(self, init="results"):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self.pp.runpp(self.work, enforce_q_lims=True, init=init, max_iteration=30, numba=False)
        except Exception:
            if init == "auto":
                raise InputError("The power flow does not solve with all sites added at full demand. "
                                 "Reduce the site MW, or check the base case.") from None
            raise InputError("A power flow did not solve while testing a site. The site may be too large "
                             "for its location.") from None

    def _with(self, site_id, dp=0.0, dq=0.0, scale=1.0):
        i = self.load_idx[site_id]
        p0, q0 = self.work.load.at[i, "p_mw"], self.work.load.at[i, "q_mvar"]
        self.work.load.at[i, "p_mw"] = p0 * scale + dp
        self.work.load.at[i, "q_mvar"] = q0 * scale + dq
        try:
            self._run()
            return self.work.res_bus["vm_pu"].copy()
        finally:
            self.work.load.at[i, "p_mw"], self.work.load.at[i, "q_mvar"] = p0, q0
            self.work.res_bus = self._saved.copy()

    def sensitivity(self, s, b) -> dict:
        step = max(0.01 * s.p_mw, 1.0)
        vp = self._with(s.site_id, dp=step)
        vq = self._with(s.site_id, dq=step)
        to_pct_per_100 = 100.0 * 100.0 / step
        return {"dv_dp": (vp[b] - self.v_base[b]) * to_pct_per_100,
                "dv_dq": (vq[b] - self.v_base[b]) * to_pct_per_100}

    def trip(self, s, b) -> dict:
        v = self._with(s.site_id, dp=-s.trip_mw, dq=-s.trip_mvar)
        dv = (v - self.v_base) * 100.0
        k = dv.abs().idxmax()
        return {"dv_poi_pct": float(dv[b]), "dv_max_pct": float(dv[k]), "max_bus": int(k)}


def run_dynamic(model, sites: list[Site], result: ScreenResult, dyn_settings=None, fault_bus=None,
                n_events: int = 1, pick: str = "set") -> None:
    """Screen 4: simulate the worst common-mode events from Screen 3.

    With `fault_bus`, only that fault is simulated. Otherwise, with pick="set"
    (default), the worst fault of each of the first `n_events` distinct trip sets
    is simulated, so every event disconnects a different group of sites; with
    pick="fault", the `n_events` highest-ranked faults are simulated, even if they
    trip the same sites. Events are ordered worst first. Results go to result.dynamics (and result.dynamic = the first);
    if nothing can be simulated, the reason goes to result.dynamic_skipped.
    """
    from .dynamics import DynSettings, dynamic_source, simulate_load_loss, unavailable_reason

    dyn_settings = dyn_settings or DynSettings()
    dyn_settings.check()
    if not 1 <= int(n_events) <= 5:
        raise InputError("--dyn-events must be between 1 and 5.")
    if pick not in ("set", "fault"):
        raise InputError("--dyn-pick must be 'set' or 'fault'.")
    result.dynamic, result.dynamics, result.dynamic_skipped = None, [], ""
    result.dyn_settings = asdict(dyn_settings)
    if dynamic_source(model) is None:
        result.dynamic_skipped = unavailable_reason(model)
        return
    d = result.dips
    if fault_bus is None:
        if result.common.worst_fault_bus is None:
            result.dynamic_skipped = ("No bus fault trips any site, so there is no common-mode load loss to "
                                      "simulate. Use --dyn-fault-bus to simulate a chosen fault.")
            return
        if pick == "set":
            ts = result.common.trip_sets
            buses = [t["worst_fault_bus"] for t in ts[:int(n_events)]]
            result.notes.append(
                f"Screen 4 events: the worst fault of each distinct trip set (a group of sites that one fault "
                f"trips together); {len(ts)} distinct set(s) found, {len(buses)} simulated"
                + (f" (fewer than the {int(n_events)} requested)." if len(buses) < int(n_events) else "."))
        else:
            result.notes.append("Screen 4 events: the highest-ranked faults of Screen 3, which may trip the "
                                "same sites.")
            buses = [f["fault_bus"] for f in result.common.top_faults[:int(n_events)]]
    else:
        key = _bus_key(fault_bus)
        if key not in d.fault_buses:
            raise InputError(f"--dyn-fault-bus {fault_bus} is not one of the screened faults (a bus number, or a "
                             "line fault as listed, for example 16-17@50%).")
        buses = [key]
    pf_v = result.pf_voltages if model.import_report is not None else None
    info = {f["id"]: f for f in d.fault_info}
    for fb in buses:
        j = d.fault_buses.index(fb)
        trip_ids = [d.site_ids[i] for i in np.flatnonzero(d.trips[:, j])]
        if dyn_settings.mode == "trip" and not trip_ids:
            result.dynamic_skipped = f"No site trips for a fault at {d.describe(fb)}; nothing to disconnect in 'trip' mode."
            continue
        loc = info.get(fb, {"kind": "bus", "bus": fb})
        try:
            ev = simulate_load_loss(model, sites, trip_ids, fb, result.settings.clearing_time_s, dyn_settings,
                                    pf_voltages=pf_v, fault_line=loc if loc["kind"] == "line" else None,
                                    fault_label=d.describe(fb))
        except InputError as err:
            # Skip only an auto-picked line fault whose line is not a plain line in the dynamic case
            # (for example a transformer there); other errors apply to every event, so stop with them.
            if fault_bus is not None or loc["kind"] != "line" or "is not in the dynamic case" not in str(err):
                raise
            result.notes.append(f"Screen 4: the event at {d.describe(fb)} was not simulated ({err})")
            result.dynamic_skipped = result.dynamic_skipped or f"No event could be simulated: {err}"
            continue
        if ev.bess and dyn_settings.bess_compare and ev.completed:
            _compare_without_bess(ev, model, sites, trip_ids, fb, result, dyn_settings, pf_v, loc, d)
        ev.notes.append(
            "Screen 4: frequency is the center-of-inertia frequency of the synchronous machines. Hand estimates "
            "assume constant-power loads and no damping; with constant-impedance loads the simulated rise is "
            "smaller, because the remaining loads draw more power as the voltage recovers. In 'fault' mode the "
            "RoCoF includes the fault itself, and the fault is cleared without disconnecting any equipment.")
        if pf_v and ev.pf_max_dv_vs_screen1_pu is not None:
            ev.notes.append(
                f"Before the disturbance, ANDES's power flow (with the sites added) differs from Screen 1's by at "
                f"most {ev.pf_max_dv_vs_screen1_pu:.4f} pu at any bus.")
        result.dynamics.append(ev)
    result.dynamic = result.dynamics[0] if result.dynamics else None
    if result.dynamics and result.dynamic_skipped.startswith("No event could be simulated"):
        result.dynamic_skipped = ""


def _plain_settings(d: dict) -> dict:
    out = dict(d)
    if "bess" in out:
        out["bess"] = [[b if isinstance(b, (int, str)) else str(b), float(mw)] for b, mw in out["bess"]]
    return out


def _compare_without_bess(ev, model, sites, trip_ids, fb, result, dyn_settings, pf_v, loc, d) -> None:
    """Simulate the same event with every BESS held at its starting output; attach the comparison to `ev`."""
    from .dynamics import simulate_load_loss

    ref = simulate_load_loss(model, sites, trip_ids, fb, result.settings.clearing_time_s, dyn_settings,
                             pf_voltages=pf_v, fault_line=loc if loc["kind"] == "line" else None,
                             fault_label=d.describe(fb), bess_response=False)
    if not ref.completed:
        ev.notes.append("The comparison run with no BESS response did not complete: " + ref.message)
        return
    ev.f_max_no_bess_hz, ev.f_end_no_bess_hz = ref.f_max_hz, ref.f_end_hz
    ev.f_min_after_return_no_bess_hz = ref.f_min_after_return_hz
    ev.df_end_hand_no_bess_hz = ref.df_end_hand_hz
    if "t_s" in ev.series and "t_s" in ref.series:
        ev.series["f_coi_no_bess_hz"] = np.interp(ev.series["t_s"], ref.series["t_s"], ref.series["f_coi_hz"])
    ev.notes.append("Each BESS result is compared with the same event simulated with every BESS held at its "
                    "starting output (no frequency response).")


def _bus_key(b):
    try:
        f = float(b)
        return int(f) if f.is_integer() else b
    except (TypeError, ValueError):
        return b
