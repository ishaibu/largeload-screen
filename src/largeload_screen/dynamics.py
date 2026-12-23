"""Screen 4: time-domain simulation of a large-load loss, using ANDES.

The disturbance is the worst common-mode event from Screen 3 (or a fault bus
the user picks):

    mode "fault" (default): a three-phase bolted fault at the fault bus (or at a point
        along a line, added to the ANDES case as a temporary bus that splits the line) at t = 1 s,
        cleared after the clearing time with no change of topology; the sites that
        Screen 2 says trip for that fault are disconnected at the fault instant
        (UPS transfer to backup is fast compared with fault clearing).
    mode "trip": the same sites are disconnected at t = 1 s, with no fault. This
        isolates the effect of losing the demand.

Each site is added as ANDES PQ loads: the part that trips (and, with a return
delay, the part that comes back) and the part that stays. Onsite solar and BESS
output (sites.py) is netted from the parts it goes off with ("disconnects"), or
kept as a separate negative load that stays connected ("stays").

Battery energy storage (BESS) with frequency response, a grid BESS given with
DynSettings.bess or a site's onsite BESS with bess_droop_pct, is the ANDES ESD1
model (WECC distributed energy storage, which can charge as well as discharge)
on a static generator held at unity power factor:
    droop        ΔP = (Δf - deadband) / (R × f0) × rating, for over-frequency
                 (the ESD1 model in ANDES 2.0 responds to over-frequency only)
    limits       output between -rating (charging) and +rating; current limited
                 to the rating; voltage and frequency tripping switched off
    energy       1 hour at rating, starting half full (state of charge is not a
                 limit over these short runs)
When any BESS responds, the event is simulated a second time with every BESS
held at its starting output, so the report can show what the BESS changed.

Results (frequency is the center-of-inertia (COI) frequency of all synchronous
machines, f_COI = f0 × Σ(M_i ω_i) / Σ M_i):
    f_max_hz, f_min_hz     extremes after the disturbance
    rocof_max_hz_s         largest |Δf| / window over a sliding window
    f_end_hz               mean over the last 2 s of the simulation
    v_max_post_pu (+ bus)  highest bus voltage from fault clearing to the end
    v_end_max_pu  (+ bus)  highest bus voltage at the end
    angle_spread_max_deg   largest difference between machine rotor angles

Hand estimates printed beside the simulation, for a sanity check:
    initial RoCoF ≈ ΔP × f0 / Σ M_i              (M = 2H, system base)
    settled Δf   from Σ min(gain_i × max(Δf - db_i, 0), headroom_i) = ΔP over the
                 governors (gain = 1/R, or K for IEEEG1; headroom = output above
                 the governor's minimum; db = 0) and the responding BESS (gain =
                 rating / R; headroom = rating + starting output; db = deadband)
They assume constant-power loads and no load or machine damping, so they match
the simulation closely only in "trip" mode with constant-power loads.
"""

from __future__ import annotations

import logging
import math
import warnings
from dataclasses import asdict, dataclass, field
from importlib import resources

import numpy as np

from .errors import InputError

T_EVENT = 1.0
SETTLE_WINDOW_S = 2.0
FAULT_X_PU = 1e-4                     # bolted fault, as in Screen 2
GOV_R_MODELS = ("TGOV1", "TGOV1N", "TGOV1DB", "TGOV1NDB", "TG2", "HYGOV", "HYGOVDB")
GOV_K_MODELS = ("IEEEG1",)
SYNC_MODELS = ("GENROU", "GENCLS")
BESS_ENERGY_H = 1.0                   # ESD1 energy at rating, hours (not limiting in these runs)
MAX_GRID_BESS = 5
EVENT_MODELS = ("Toggle", "Toggler", "Alter", "Fault")
FAULT_CHECK_S = 0.5      # after clearing, time allowed for the faulted bus voltage to recover
FAULT_STUCK_PU = 0.5     # below this for the whole time after FAULT_CHECK_S: the fault did not clear
BUILTIN_DYN = {"ieee39": "ieee39/ieee39_full.xlsx"}
MAP_BUS_LIMIT = 400


@dataclass
class DynSettings:
    mode: str = "fault"               # "fault" or "trip"
    t_end_s: float = 20.0
    rocof_window_s: float = 0.5
    load_model: str = "impedance"     # "impedance" (ANDES default) or "power"
    bess: tuple = ()                  # grid BESS: ((bus, rating MW), ...), idle before the event
    bess_droop_pct: float = 5.0       # droop of the grid BESS (common screening value)
    bess_deadband_hz: float = 0.036   # deadband of every BESS (common screening value)
    bess_compare: bool = True         # also simulate each event with no BESS response

    def check(self):
        if len(self.bess) > MAX_GRID_BESS:
            raise InputError(f"At most {MAX_GRID_BESS} grid BESS (--bess) can be added.")
        for b, mw in self.bess:
            if not 0 < float(mw) <= 5000:
                raise InputError(f"--bess {b}:{mw}: the rating must be greater than 0 and at most 5000 MW.")
        if len({str(b) for b, _ in self.bess}) != len(self.bess):
            raise InputError("--bess lists the same bus twice.")
        if not 0.5 <= self.bess_droop_pct <= 20:
            raise InputError("--bess-droop must be between 0.5 and 20 (%).")
        if not 0 <= self.bess_deadband_hz <= 0.5:
            raise InputError("--bess-deadband must be between 0 and 0.5 Hz.")
        if self.mode not in ("fault", "trip"):
            raise InputError("--dyn-mode must be 'fault' or 'trip'.")
        if self.load_model not in ("impedance", "power"):
            raise InputError("--dyn-load must be 'impedance' or 'power'.")
        if self.mode == "fault" and self.load_model == "power":
            raise InputError("Constant-power loads are not supported with a fault (the simulation does not "
                             "converge at very low voltage). Use --dyn-mode trip, or --dyn-load impedance.")
        if not T_EVENT + 2 * SETTLE_WINDOW_S <= self.t_end_s <= 300:
            raise InputError(f"--dyn-time must be between {T_EVENT + 2 * SETTLE_WINDOW_S:g} and 300 s.")
        if not 0.02 <= self.rocof_window_s <= 2.0:
            raise InputError("--rocof-window must be between 0.02 and 2 s.")


@dataclass
class DynResult:
    completed: bool
    message: str
    mode: str
    load_model: str
    fault_bus: object                 # the Screen 3 fault that defines the trip set (simulated only in 'fault' mode)
    clearing_time_s: float | None
    sites_tripped: list[str]
    mw_tripped: float                 # at the pre-disturbance operating point
    f0_hz: float
    f_max_hz: float = math.nan
    f_min_hz: float = math.nan
    rocof_max_hz_s: float = math.nan
    f_end_hz: float = math.nan
    v_max_post_pu: float = math.nan
    v_max_post_bus: object = None
    v_end_max_pu: float = math.nan
    v_end_max_bus: object = None
    angle_spread_max_deg: float = math.nan
    rocof_hand_hz_s: float = math.nan
    df_end_hand_hz: float = math.nan
    pf_max_dv_vs_screen1_pu: float | None = None
    fault_label: str = ""             # 'bus 16' or 'line 16-17 at 50%'
    mw_returned: float = 0.0          # demand that comes back from backup during the run
    returns: list = field(default_factory=list)   # [(site_id, t_s, MW)] reconnections
    f_min_after_return_hz: float = math.nan
    v_drop_on_return_pu: float = math.nan     # largest bus-voltage drop when the demand comes back
    v_drop_on_return_bus: object = None
    bess: list = field(default_factory=list)      # responding BESS: dicts with id, bus, rating, start MW, droop
    bess_mw_start: float = math.nan               # total responding BESS output before the event
    bess_mw_min: float = math.nan                 # lowest total output (most charging) after the event
    bess_mw_max: float = math.nan                 # highest total output after the event
    f_max_no_bess_hz: float = math.nan            # the same event with no BESS response
    f_end_no_bess_hz: float = math.nan
    f_min_after_return_no_bess_hz: float = math.nan
    df_end_hand_no_bess_hz: float = math.nan
    notes: list[str] = field(default_factory=list)
    series: dict = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("series")
        out = {}
        for k, v in d.items():
            if isinstance(v, (float, np.floating)):
                v = round(float(v), 5) if math.isfinite(v) else None
            elif isinstance(v, np.integer):
                v = int(v)
            out[k] = v
        return out


def dynamic_source(model) -> tuple[str, str | None, str | None] | None:
    """(kind, path, dyr) for the dynamic model of a network, or None if there is none."""
    if model.source in BUILTIN_DYN:
        return ("builtin", model.source, None)
    rep = model.import_report
    if rep is not None and getattr(model, "raw_path", None):
        if rep.revision not in (32, 33):
            return None
        dyr = getattr(model, "dyr_path", None)
        return ("raw", model.raw_path, dyr) if dyr else None
    return None


def unavailable_reason(model) -> str:
    rep = model.import_report
    if model.source in BUILTIN_DYN:
        return ""
    if rep is None:
        return "Screen 4 needs dynamic data: use a PSS/E .raw case with its .dyr file (or the built-in ieee39)."
    if rep.revision not in (32, 33):
        return (f"Screen 4 reads PSS/E versions 32 and 33 through ANDES; this case is version {rep.revision}. "
                "Save the case as version 33 to run Screen 4.")
    return "Screen 4 needs the .dyr file of the case (--dyr)."


def simulate_load_loss(model, sites, trip_ids: list[str], fault_bus, clearing_time_s: float,
                       settings: DynSettings, pf_voltages: dict | None = None, fault_line: dict | None = None,
                       fault_label: str = "", bess_response: bool = True) -> DynResult:
    """Run one Screen 4 simulation. `trip_ids` are the site_ids that trip.

    bess_response=False holds every BESS at its starting output (droop off), for comparison.
    """
    settings.check()
    src = dynamic_source(model)
    if src is None:
        raise InputError(unavailable_reason(model))
    andes = _andes()
    kind, path, dyr = src
    notes = []
    if kind == "builtin":
        ref = resources.files("andes") / "cases" / BUILTIN_DYN[path]
        case_path = str(ref)
        notes.append("Screen 4 uses ANDES's IEEE 39-bus dynamic case (machines, exciters, stabilizers, governors). "
                     "Its buses and branches are the same as the static case; its load and dispatch differ, "
                     "and its slack (bus 39, the equivalent of the external system) serves the added site demand.")
    else:
        case_path = path

    # Configuration must be passed at load time: ANDES builds limiters and load
    # equations from it when the models are created.
    #   PV.pv2pq=1  enforce generator reactive limits in the power flow, as Screen 1 does
    #   PQ.*        constant-power loads during the simulation (--dyn-load power)
    options = ["PV.pv2pq=1"]
    if settings.load_model == "power":
        options += ["PQ.pq2z=0", "PQ.p2p=1", "PQ.q2q=1", "PQ.p2z=0", "PQ.q2z=0"]
    with _quiet():
        try:
            ss = andes.load(case_path, addfile=dyr, setup=False, no_output=True, default_config=True,
                            config_option=options)
        except Exception as err:  # ANDES raises several exception types for unreadable files
            raise InputError(f"ANDES could not read the dynamic case: {err}") from None
    if ss is None:
        raise InputError("ANDES could not read the dynamic case (check the .raw and .dyr files).")
    removed, seen = 0, set()
    for name in EVENT_MODELS:
        m = getattr(ss, name, None)
        if m is None or id(m) in seen:      # ANDES: Toggler is an alias of Toggle
            continue
        seen.add(id(m))
        if m.n:
            m.u.v[:] = [0] * m.n
            removed += m.n
    if removed:
        notes.append(f"{removed} event(s) already in the case were switched off.")
    bus_ids = set(ss.Bus.idx.v)
    vn = dict(zip(ss.Bus.idx.v, ss.Bus.Vn.v))
    trip_set = set(trip_ids)
    temp_bus = None
    returns = []                              # (site_id, load idx, time back, MW)
    bess_units = []                           # BESS with frequency response (ESD1)
    for gb, mw in settings.bess:
        k = _bus_key(gb)
        if k not in bus_ids:
            raise InputError(f"--bess: bus {gb} is not in the dynamic case.")
        bess_units.append(dict(id=f"BESS at bus {gb}", bus=k, rating_mw=float(mw), start_mw=0.0,
                               droop_pct=settings.bess_droop_pct))
    trip_loads, site_load_ids = [], {}
    for s in sites:
        b = _bus_key(s.bus)
        if b not in bus_ids:
            raise InputError(f"Site {s.site_id}: bus {s.bus} is not in the dynamic case.")
        frac = s.trip_fraction if s.site_id in trip_set else 0.0
        back = s.return_fraction if (s.site_id in trip_set and s.return_delay_s is not None) else 0.0
        # T: trips and stays off; TB: trips and comes back from backup; R: stays connected
        parts = [("T", frac * (1.0 - back)), ("TB", frac * back), ("R", 1.0 - frac)]
        site_load_ids[s.site_id] = []
        disc = s.onsite_on_trip == "disconnects"
        dyn_bess = s.bess_responds                     # the staying share of its BESS is an ESD1 model
        for tag, share in parts:
            if share <= 1e-12:
                continue
            p = s.p_mw * share
            if disc:                                   # onsite output goes off (and back) with this part
                p -= (s.solar_mw + (0.0 if (tag == "R" and dyn_bess) else s.bess_mw)) * share
            idx = f"LLS_{s.site_id}_{tag}"
            ss.add("PQ", dict(idx=idx, name=idx, bus=b, Vn=vn[b], p0=p / ss.config.mva,
                              q0=s.q_mvar * share / ss.config.mva))
            site_load_ids[s.site_id].append(idx)
            if tag in ("T", "TB"):
                trip_loads.append(idx)
            if tag == "TB":
                returns.append((s.site_id, idx, T_EVENT + s.return_delay_s, p))
        if not disc:                                   # onsite output keeps running: a negative load that stays
            g = s.solar_mw + (0.0 if dyn_bess else s.bess_mw)
            if abs(g) > 1e-9:
                idx = f"LLS_{s.site_id}_G"
                ss.add("PQ", dict(idx=idx, name=idx, bus=b, Vn=vn[b], p0=-g / ss.config.mva, q0=0.0))
        if dyn_bess:
            stay = 1.0 if not disc else 1.0 - frac
            if stay > 1e-12:
                bess_units.append(dict(id=f"{s.site_id} BESS", bus=b, rating_mw=s.bess_rating_mw * stay,
                                       start_mw=s.bess_mw * stay, droop_pct=s.bess_droop_pct))
    for n, u in enumerate(bess_units, start=1):
        _add_bess(ss, u, n, vn, settings.bess_deadband_hz, bess_response)
    if bess_units:
        notes.append(f"{len(bess_units)} BESS with frequency response (ANDES ESD1): droop "
                     + ", ".join(f"{u['droop_pct']:g}%" for u in bess_units)
                     + f", deadband {settings.bess_deadband_hz * 1000:g} mHz"
                     + ("" if bess_response else "; held at their starting output in this comparison run") + ".")
    for idx in trip_loads:
        ss.add("Toggle", dict(idx=f"TRIP_{idx}", model="PQ", dev=idx, t=T_EVENT))
    for sid, idx, t_back, _mw in returns:
        ss.add("Toggle", dict(idx=f"BACK_{idx}", model="PQ", dev=idx, t=t_back))
    t_end = settings.t_end_s
    if returns:
        last = max(r[2] for r in returns)
        if last + 2 * SETTLE_WINDOW_S + 1.0 > t_end:
            t_end = min(300.0, math.ceil(last + 2 * SETTLE_WINDOW_S + 6.0))
            notes.append(f"The simulated time was extended to {t_end:g} s so the system settles after the "
                         "demand comes back.")
    if settings.mode == "fault":
        if fault_line is not None:
            fb = temp_bus = _split_line(ss, fault_line, vn)
            notes.append(f"The fault at {fault_label} was simulated at a temporary bus that splits the line "
                         "(series impedance and charging divided in proportion).")
        else:
            fb = _bus_key(fault_bus)
            if fb not in bus_ids:
                raise InputError(f"Fault bus {fault_bus} is not in the dynamic case.")
        ss.add("Fault", dict(idx="LLS_FAULT", bus=fb, tf=T_EVENT, tc=T_EVENT + clearing_time_s,
                             xf=FAULT_X_PU, rf=0.0))

    with _quiet():
        try:
            ss.setup()
            ok = ss.PFlow.run()
        except Exception as err:
            raise InputError(f"ANDES could not set up the dynamic case: {err}") from None
    if not ok:
        raise InputError("The dynamic case's power flow does not solve with the sites added.")
    if settings.mode == "fault":
        _restore_fault_bus_angle(ss)

    f0 = float(ss.config.freq)
    mw_tripped = float(sum(ss.PQ.Ppf.v[ss.PQ.idx.v.index(i)] for i in trip_loads)) * ss.config.mva \
        if hasattr(ss.PQ, "Ppf") else sum(s.trip_mw for s in sites if s.site_id in trip_set)
    sync = [getattr(ss, m) for m in SYNC_MODELS if getattr(ss, m, None) is not None and getattr(ss, m).n]
    if not sync:
        raise InputError("The dynamic case has no synchronous machine models (GENROU or GENCLS).")
    m_all = np.concatenate([np.asarray(g.M.v) * np.asarray(g.u.v) for g in sync])
    with_machine = set().union(*[{gen for gen, u in zip(g.gen.v, g.u.v) if u > 0} for g in sync])
    for name in ("REGCA1", "REGCV1", "REGCV2", "REGF1", "REGF2", "REGF3", "PVD1", "ESD1"):
        m = getattr(ss, name, None)
        if m is not None and m.n:
            with_machine |= set(m.gen.v)
    static = [i for name in ("PV", "Slack") for i, u in zip(getattr(ss, name).idx.v, getattr(ss, name).u.v) if u > 0]
    no_model = [i for i in static if i not in with_machine]
    if no_model:
        notes.append(f"{len(no_model)} generator(s) have no dynamic model in the case; ANDES holds their output "
                     "fixed, and they add no inertia or governor response.")
    pf_dv = None
    if pf_voltages:
        diffs = [abs(ss.Bus.v.v[ss.Bus.idx.v.index(_bus_key(b))] - v) for b, v in pf_voltages.items()
                 if _bus_key(b) in bus_ids]
        pf_dv = float(max(diffs)) if diffs else None

    ss.TDS.config.tf = t_end
    ss.TDS.config.no_tqdm = 1
    with _quiet():
        try:
            ss.TDS.run()
        except Exception as err:  # ANDES raises several exception types
            return DynResult(False, f"The simulation stopped with an error: {err}", settings.mode,
                             settings.load_model, fault_bus,
                             clearing_time_s if settings.mode == "fault" else None, sorted(trip_set),
                             round(mw_tripped, 3), f0, fault_label=fault_label, notes=notes)
    # governor set points (tm0) are known only after the dynamic initialization
    govs, gov_missing = _governor_response(ss)
    if bess_response:
        mva = ss.config.mva
        govs = govs + [(u["rating_mw"] / mva / (u["droop_pct"] / 100.0), (u["rating_mw"] + u["start_mw"]) / mva,
                        settings.bess_deadband_hz / f0) for u in bess_units]
    dp_pu = mw_tripped / ss.config.mva
    mw_back = float(sum(r[3] for r in returns))
    rocof_hand = dp_pu * f0 / m_all.sum()
    df_hand = settled_df_pu(max(mw_tripped - mw_back, 0.0) / ss.config.mva, govs) * f0
    if returns:
        notes.append(f"{mw_back:.0f} MW of the tripped demand comes back from backup (as a step, the fastest "
                     "case). The settled-frequency hand estimate counts only the demand that stays off.")
    if govs and not math.isfinite(df_hand):
        notes.append("The governors' downward range is smaller than the MW lost, so the hand estimate of the "
                     "settled frequency is not available.")
    if gov_missing:
        notes.append(f"{gov_missing} machine(s) have no governor model the hand estimate recognizes; "
                     "the settled-frequency estimate counts only the others.")

    t = np.asarray(ss.dae.ts.t)
    init_ok = getattr(ss.TDS, "test_ok", None) is not False
    reached_end = len(t) > 0 and t[-1] >= t_end - 1e-6
    completed = bool(init_ok and reached_end and ss.exit_code == 0)
    if not init_ok:
        message = ("The dynamic model did not initialize cleanly at the starting operating point (for example an "
                   "exciter or load at a limit). Results are not reliable: reduce the site MW or check the "
                   "dynamic data.")
    elif not reached_end:
        why = _plain_stop_reason(getattr(ss.TDS, "err_msg", "") or "")
        message = f"The simulation stopped early at t = {t[-1] if len(t) else 0:.3f} s: {why}"
    elif not completed:
        message = "ANDES reported a problem during the simulation; results are not reliable."
    else:
        message = ""
    res = DynResult(completed, message, settings.mode, settings.load_model,
                    fault_bus,
                    clearing_time_s if settings.mode == "fault" else None, sorted(trip_set),
                    round(mw_tripped, 3), f0, rocof_hand_hz_s=rocof_hand, df_end_hand_hz=df_hand,
                    pf_max_dv_vs_screen1_pu=pf_dv, fault_label=fault_label, notes=notes,
                    mw_returned=round(mw_back, 3), returns=[(r[0], round(r[2], 4), round(r[3], 3)) for r in returns],
                    bess=[{k: (_plain_bus(v) if k == "bus" else v) for k, v in u.items()} for u in bess_units])
    if len(t) < 3:
        return res

    omega = np.hstack([ss.dae.ts.x[:, g.omega.a] for g in sync])
    delta = np.hstack([ss.dae.ts.x[:, g.delta.a] for g in sync])
    f_coi = f0 * (omega * m_all).sum(axis=1) / m_all.sum()
    v = ss.dae.ts.y[:, ss.Bus.v.a]
    buses = list(ss.Bus.idx.v)
    if temp_bus is not None:             # leave the temporary line-fault bus out of the results
        keep = [k for k, b in enumerate(buses) if b != temp_bus]
        v, buses = v[:, keep], [buses[k] for k in keep]

    after = t >= T_EVENT
    res.f_max_hz = float(f_coi[after].max())
    res.f_min_hz = float(f_coi[after].min())
    res.rocof_max_hz_s = _rocof(t, f_coi, settings.rocof_window_s)
    tail = t >= t[-1] - SETTLE_WINDOW_S
    if completed:
        res.f_end_hz = float(f_coi[tail].mean())
    t_clear = T_EVENT + (clearing_time_s if settings.mode == "fault" else 0.0)
    post = t > t_clear + 1e-9
    if post.any():
        vp = v[post]
        j = int(np.unravel_index(np.argmax(vp), vp.shape)[1])
        res.v_max_post_pu, res.v_max_post_bus = float(vp.max()), buses[j]
    if completed:
        j = int(np.argmax(v[-1]))
        res.v_end_max_pu, res.v_end_max_bus = float(v[-1, j]), buses[j]
    if returns:
        t_back = min(r[2] for r in returns)
        after_back = t >= t_back
        if after_back.any() and (~after_back).any():
            res.f_min_after_return_hz = float(f_coi[after_back].min())
            v_before = v[np.flatnonzero(~after_back)[-1]]
            drop = v_before - v[after_back].min(axis=0)
            j = int(np.argmax(drop))
            res.v_drop_on_return_pu, res.v_drop_on_return_bus = float(drop[j]), buses[j]
    if settings.mode == "fault" and res.completed:
        _check_fault_cleared(res, ss, t, t_clear)
    live = np.concatenate([np.asarray(g.u.v) > 0 for g in sync])
    res.angle_spread_max_deg = float(np.degrees(np.ptp(delta[:, live], axis=1).max()))
    site_buses = sorted({_bus_key(s.bus) for s in sites})
    res.series = {"t_s": t, "f_coi_hz": f_coi, "v_max_pu": v.max(axis=1),
                  **{f"v_bus_{b}_pu": v[:, buses.index(b)] for b in site_buses}}
    if bess_units and getattr(ss, "ESD1", None) is not None and ss.ESD1.n:
        e = ss.ESD1
        p_bess = (ss.dae.ts.x[:, e.Ipout_y.a] * ss.dae.ts.y[:, e.v.a]).sum(axis=1) * ss.config.mva
        res.series["bess_mw"] = p_bess
        res.bess_mw_start = float(p_bess[0])
        res.bess_mw_min = float(p_bess[after].min())
        res.bess_mw_max = float(p_bess[after].max())
    # Every bus voltage, for the dashboard's animated map (kept for networks up to
    # MAP_BUS_LIMIT buses so the dashboard file stays small).
    if len(buses) <= MAP_BUS_LIMIT:
        res.series["_bus_ids"] = list(buses)
        res.series["_v_all"] = v
    return res


def _add_bess(ss, u: dict, n: int, vn: dict, deadband_hz: float, respond: bool) -> None:
    """A BESS as a static generator (unity power factor in the power flow) with the ANDES ESD1 model."""
    mva, b, rating = ss.config.mva, u["bus"], u["rating_mw"]
    gen = f"LLS_BESSG{n}"
    # qmax = qmin = 0: with PV.pv2pq the generator becomes a PQ injection, so it does not control voltage
    ss.add("PV", dict(idx=gen, name=gen, bus=b, Vn=vn[b], Sn=rating, p0=u["start_mw"] / mva, q0=0.0,
                      pmax=rating / mva, pmin=-rating / mva, qmax=0.0, qmin=0.0, v0=1.0))
    fn = float(ss.config.freq)
    ss.add("ESD1", dict(idx=f"LLS_BESS{n}", name=f"LLS_BESS{n}", bus=b, gen=gen, Sn=rating, fn=fn,
                        pqflag=1,                               # active-power priority at the current limit
                        fdbd=-deadband_hz,
                        ddn=(1.0 / (u["droop_pct"] / 100.0 * fn)) if respond else 0.0,   # pu (rating) per Hz
                        pmx=1.0, ialim=1.0, recflag=0,          # limits at rating; no voltage or frequency trip
                        En=rating * BESS_ENERGY_H, SOCinit=0.5))


def _plain_stop_reason(err: str) -> str:
    """Say in plain words why ANDES stopped (its own messages name settings the user cannot change here)."""
    e = err.lower()
    if "stability criteria" in e:
        return ("ANDES stopped the run because the rotor angles of two synchronous machines moved more than "
                "180 degrees apart. This usually means loss of synchronism, but it can also come from a numerical "
                "problem with a bolted fault at or next to a generator bus; treat this event as not simulated.")
    if "time step reduced to zero" in e or "convergence" in e:
        return ("the solver could not find a solution at the next time step (for example right after the fault "
                "cleared); the results after this time are not available.")
    return f"numerical failure or instability ({err})." if err else "numerical failure or instability."


def _restore_fault_bus_angle(ss) -> None:
    """At fault clearing, start the faulted bus angle from its neighbours.

    ANDES restores the pre-fault voltage magnitudes when a fault clears, but not the bus angles.
    While the fault is on, the faulted bus has almost no voltage, so its angle is undefined and
    can drift far from its neighbours. Newton's method can then converge to a false solution in
    which the faulted bus stays at 0 V after clearing (a bus with no load or generation satisfies
    its power balance at 0 V). This happened with a line fault at a temporary bus. Starting the
    angle from the admittance-weighted mean of the neighbouring bus angles avoids it.
    """
    fault = ss.Fault
    callback = fault.tc.callback

    def clear(is_time):
        acted = callback(is_time)
        if acted:
            for i in range(fault.n):
                if is_time[i] and fault.u.v[i] == 1:
                    _set_angle_from_neighbours(ss, fault.bus.v[i])
        return acted

    fault.tc.callback = clear


def _set_angle_from_neighbours(ss, bus) -> None:
    ids = list(ss.Bus.idx.v)
    if bus not in ids:
        return
    ln, y, ang = ss.Line, ss.dae.y, ss.Bus.a.a
    num = den = 0.0
    for i in range(ln.n):
        if ln.u.v[i] <= 0:
            continue
        b1, b2 = ln.bus1.v[i], ln.bus2.v[i]
        other = b2 if b1 == bus else (b1 if b2 == bus else None)
        if other is None or other == bus:
            continue
        z = abs(complex(ln.r.v[i], ln.x.v[i]))
        w = 1.0 / z if z > 1e-9 else 1e9
        num += w * y[ang[ids.index(other)]]
        den += w
    if den > 0:
        y[ang[ids.index(bus)]] = num / den


def _check_fault_cleared(res, ss, t, t_clear: float) -> None:
    """Mark the event not completed if the faulted bus stays near 0 V after clearing."""
    later = t >= t_clear + FAULT_CHECK_S
    if not later.any():
        return
    ids = list(ss.Bus.idx.v)
    fidx = list(ss.Fault.idx.v)
    if "LLS_FAULT" not in fidx:
        return
    fb = ss.Fault.bus.v[fidx.index("LLS_FAULT")]
    if fb not in ids:
        return
    v_fault = ss.dae.ts.y[later, ss.Bus.v.a[ids.index(fb)]]
    if float(np.max(v_fault)) < FAULT_STUCK_PU:
        res.completed = False
        res.message = (f"The fault did not clear in the simulation: the voltage at the fault location stayed below "
                       f"{FAULT_STUCK_PU:g} pu after the clearing time. The results of this event are not valid; "
                       "try --dyn-mode trip for this event.")
        res.f_end_hz = math.nan
        res.v_end_max_pu, res.v_end_max_bus = math.nan, None


def _plain_bus(b):
    return int(b) if isinstance(b, (int, np.integer)) else b


def _split_line(ss, loc: dict, vn: dict):
    """Add a temporary bus at loc['pct'] % along the line loc['from'] - loc['to'] (circuit loc['circuit'])."""
    f, t = _bus_key(loc["from"]), _bus_key(loc["to"])
    ln = ss.Line
    def is_trafo(i):
        return (hasattr(ln, "trans") and ln.trans.v[i]) or abs(ln.tap.v[i] - 1.0) > 1e-9 or abs(ln.phi.v[i]) > 1e-9

    cands = [i for i in range(ln.n) if {_bus_key(ln.bus1.v[i]), _bus_key(ln.bus2.v[i])} == {f, t}
             and ln.u.v[i] > 0 and not is_trafo(i)]
    k = int(loc.get("circuit", 1)) - 1
    if k >= len(cands):
        raise InputError(f"Line {loc['from']}-{loc['to']} (circuit {k + 1}) is not in the dynamic case.")
    i = cands[k]
    a = float(loc["pct"]) / 100.0
    if _bus_key(ln.bus1.v[i]) != f:      # the dynamic case lists the line the other way round
        a = 1.0 - a
    b1, b2 = ln.bus1.v[i], ln.bus2.v[i]
    bus = ss.Bus
    ids = list(bus.idx.v)
    mid = (max(ids) + 1) if all(isinstance(x, (int, np.integer)) for x in ids) else "LLS_MID"
    j1 = list(bus.idx.v).index(b1)
    ss.add("Bus", dict(idx=mid, name=mid, Vn=vn[_bus_key(b1)], v0=bus.v0.v[j1], a0=bus.a0.v[j1],
                       area=bus.area.v[j1], zone=bus.zone.v[j1], owner=bus.owner.v[j1]))
    base = {p: getattr(ln, p).v[i] for p in ("Sn", "fn", "Vn1", "Vn2", "r", "x", "b", "g", "b1", "g1", "b2", "g2")
            if hasattr(ln, p)}
    for tag, (x1, x2, share) in (("A", (b1, mid, a)), ("B", (mid, b2, 1.0 - a))):
        seg = dict(base, idx=f"LLS_SEG{tag}", name=f"LLS_SEG{tag}", bus1=x1, bus2=x2)
        for p in ("r", "x", "b", "g"):
            if p in seg:
                seg[p] = base[p] * share
        # end shunts stay at the original ends
        if tag == "A":
            seg.update({p: 0.0 for p in ("b2", "g2") if p in seg})
        else:
            seg.update({p: 0.0 for p in ("b1", "g1") if p in seg})
        ss.add("Line", seg)
    ln.u.v[i] = 0
    return mid


def _rocof(t, f, window):
    """Largest |f(t + w) - f(t)| / w for t at or after the event."""
    start = np.searchsorted(t, T_EVENT)
    best = 0.0
    j = start
    for i in range(start, len(t)):
        while j < len(t) and t[j] < t[i] + window:
            j += 1
        if j >= len(t):
            break
        best = max(best, abs(f[j] - f[i]) / (t[j] - t[i]))
    return float(best)


def _governor_response(ss) -> tuple[list[tuple[float, float]], int]:
    """Droop gain and downward headroom of each in-service governor, system base.

    Returns ([(gain, headroom_down), ...], machines without a recognized governor).
      TGOV1 family: gain = 1/R, headroom = tm0 - VMIN
      IEEEG1:       gain = K × (K1 + ... + K8), headroom = tm0 - PMIN
    """
    out, governed = [], set()
    for name in GOV_R_MODELS:
        m = getattr(ss, name, None)
        if m is not None and m.n and hasattr(m, "VMIN"):
            for i in range(m.n):
                if m.u.v[i] > 0 and m.R.v[i] > 0:
                    out.append((1.0 / m.R.v[i], max(float(m.tm0.v[i] - m.VMIN.v[i]), 0.0)))
                    governed.add(m.syn.v[i])
    for name in GOV_K_MODELS:
        m = getattr(ss, name, None)
        if m is not None and m.n:
            for i in range(m.n):
                frac = sum(getattr(m, f"K{k}").v[i] for k in range(1, 9))
                if m.u.v[i] > 0 and m.K.v[i] > 0 and frac > 0:
                    out.append((m.K.v[i] * frac, max(float(m.tm0.v[i] - m.PMIN.v[i]), 0.0)))
                    governed.add(m.syn.v[i])
    machines = set()
    for name in SYNC_MODELS:
        m = getattr(ss, name, None)
        if m is not None and m.n:
            machines |= {i for i, u in zip(m.idx.v, m.u.v) if u > 0}
    return out, len(machines - governed)


def settled_df_pu(dp_pu: float, govs: list) -> float:
    """Frequency rise x (pu) where Σ min(gain_i · max(x - db_i, 0), headroom_i) = ΔP.

    Each entry of `govs` is (gain, headroom) or (gain, headroom, deadband), system base.
    NaN if the responses together cannot absorb ΔP.
    """
    if dp_pu <= 0:
        return 0.0
    units = [(float(u[0]), float(u[1]), float(u[2]) if len(u) > 2 else 0.0) for u in govs if u[0] > 0]
    if not units or sum(h for _, h, _ in units) < dp_pu:
        return math.nan

    def absorbed(x):
        return sum(min(g * max(x - d, 0.0), h) for g, h, d in units)

    # absorbed(x) is continuous and non-decreasing: exact on each linear piece, so solve
    # piece by piece between the break points (deadband edges and limits).
    pts = sorted({0.0} | {d for _, _, d in units} | {d + h / g for g, h, d in units})
    for x0, x1 in zip(pts, pts[1:]):
        a0, a1 = absorbed(x0), absorbed(x1)
        if a1 >= dp_pu:
            return x0 if a1 == a0 else x0 + (dp_pu - a0) * (x1 - x0) / (a1 - a0)
    return math.nan


def _bus_key(b):
    try:
        f = float(b)
        return int(f) if f.is_integer() else b
    except (TypeError, ValueError):
        return b


def _andes():
    try:
        import andes
    except ImportError:  # pragma: no cover
        raise InputError("Screen 4 needs the 'andes' package: pip install andes") from None
    andes.config_logger(stream_level=logging.CRITICAL)
    return andes


class _quiet:
    """Silence ANDES's console output and warnings for the duration of a block."""

    def __enter__(self):
        self._w = warnings.catch_warnings()
        self._w.__enter__()
        warnings.simplefilter("ignore")
        self._lvl = logging.getLogger("andes").level
        logging.getLogger("andes").setLevel(logging.CRITICAL)
        return self

    def __exit__(self, *exc):
        logging.getLogger("andes").setLevel(self._lvl)
        self._w.__exit__(*exc)
        return False
