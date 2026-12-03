"""Screen 4: time-domain simulation of a large-load loss, using ANDES.

The disturbance is the worst common-mode event from Screen 3 (or a fault bus
the user picks):

    mode "fault" (default): a three-phase bolted fault at the fault bus at t = 1 s,
        cleared after the clearing time with no change of topology; the sites that
        Screen 2 says trip for that fault are disconnected at the fault instant
        (UPS transfer to backup is fast compared with fault clearing).
    mode "trip": the same sites are disconnected at t = 1 s, with no fault. This
        isolates the effect of losing the demand.

Each site is added as an ANDES PQ load. A site with trip_fraction < 1 is two
loads: the part that trips and the part that stays.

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
    settled Δf   from Σ min(gain_i × Δf, headroom_i) = ΔP over the governors
                 (gain = 1/R, or K for IEEEG1; headroom = output above the
                 governor's minimum)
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
EVENT_MODELS = ("Toggle", "Toggler", "Alter", "Fault")
BUILTIN_DYN = {"ieee39": "ieee39/ieee39_full.xlsx"}
MAP_BUS_LIMIT = 400


@dataclass
class DynSettings:
    mode: str = "fault"               # "fault" or "trip"
    t_end_s: float = 20.0
    rocof_window_s: float = 0.5
    load_model: str = "impedance"     # "impedance" (ANDES default) or "power"

    def check(self):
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
                       settings: DynSettings, pf_voltages: dict | None = None) -> DynResult:
    """Run one Screen 4 simulation. `trip_ids` are the site_ids that trip."""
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
    trip_loads, site_load_ids = [], {}
    for s in sites:
        b = _bus_key(s.bus)
        if b not in bus_ids:
            raise InputError(f"Site {s.site_id}: bus {s.bus} is not in the dynamic case.")
        frac = s.trip_fraction if s.site_id in trip_set else 0.0
        parts = [("T", frac), ("R", 1.0 - frac)]
        site_load_ids[s.site_id] = []
        for tag, share in parts:
            if share <= 0:
                continue
            idx = f"LLS_{s.site_id}_{tag}"
            ss.add("PQ", dict(idx=idx, name=idx, bus=b, Vn=vn[b], p0=s.p_mw * share / ss.config.mva,
                              q0=s.q_mvar * share / ss.config.mva))
            site_load_ids[s.site_id].append(idx)
            if tag == "T":
                trip_loads.append(idx)
    for idx in trip_loads:
        ss.add("Toggle", dict(idx=f"TRIP_{idx}", model="PQ", dev=idx, t=T_EVENT))
    if settings.mode == "fault":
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

    f0 = float(ss.config.freq)
    mw_tripped = float(sum(ss.PQ.Ppf.v[ss.PQ.idx.v.index(i)] for i in trip_loads)) * ss.config.mva \
        if hasattr(ss.PQ, "Ppf") else sum(s.trip_mw for s in sites if s.site_id in trip_set)
    sync = [getattr(ss, m) for m in SYNC_MODELS if getattr(ss, m, None) is not None and getattr(ss, m).n]
    if not sync:
        raise InputError("The dynamic case has no synchronous machine models (GENROU or GENCLS).")
    m_all = np.concatenate([np.asarray(g.M.v) * np.asarray(g.u.v) for g in sync])
    with_machine = set().union(*[{gen for gen, u in zip(g.gen.v, g.u.v) if u > 0} for g in sync])
    for name in ("REGCA1", "REGCV1", "REGCV2", "REGF1", "REGF2", "REGF3"):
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

    ss.TDS.config.tf = settings.t_end_s
    ss.TDS.config.no_tqdm = 1
    with _quiet():
        try:
            ss.TDS.run()
        except Exception as err:  # ANDES raises several exception types
            return DynResult(False, f"The simulation stopped with an error: {err}", settings.mode,
                             settings.load_model, fault_bus,
                             clearing_time_s if settings.mode == "fault" else None, sorted(trip_set),
                             round(mw_tripped, 3), f0, notes=notes)
    # governor set points (tm0) are known only after the dynamic initialization
    govs, gov_missing = _governor_response(ss)
    dp_pu = mw_tripped / ss.config.mva
    rocof_hand = dp_pu * f0 / m_all.sum()
    df_hand = settled_df_pu(dp_pu, govs) * f0
    if govs and not math.isfinite(df_hand):
        notes.append("The governors' downward range is smaller than the MW lost, so the hand estimate of the "
                     "settled frequency is not available.")
    if gov_missing:
        notes.append(f"{gov_missing} machine(s) have no governor model the hand estimate recognizes; "
                     "the settled-frequency estimate counts only the others.")

    t = np.asarray(ss.dae.ts.t)
    init_ok = getattr(ss.TDS, "test_ok", None) is not False
    reached_end = len(t) > 0 and t[-1] >= settings.t_end_s - 1e-6
    completed = bool(init_ok and reached_end and ss.exit_code == 0)
    if not init_ok:
        message = ("The dynamic model did not initialize cleanly at the starting operating point (for example an "
                   "exciter or load at a limit). Results are not reliable: reduce the site MW or check the "
                   "dynamic data.")
    elif not reached_end:
        why = getattr(ss.TDS, "err_msg", "") or "numerical failure or instability"
        message = f"The simulation stopped early at t = {t[-1] if len(t) else 0:.3f} s ({why})."
    elif not completed:
        message = "ANDES reported a problem during the simulation; results are not reliable."
    else:
        message = ""
    res = DynResult(completed, message, settings.mode, settings.load_model,
                    fault_bus,
                    clearing_time_s if settings.mode == "fault" else None, sorted(trip_set),
                    round(mw_tripped, 3), f0, rocof_hand_hz_s=rocof_hand, df_end_hand_hz=df_hand,
                    pf_max_dv_vs_screen1_pu=pf_dv, notes=notes)
    if len(t) < 3:
        return res

    omega = np.hstack([ss.dae.ts.x[:, g.omega.a] for g in sync])
    delta = np.hstack([ss.dae.ts.x[:, g.delta.a] for g in sync])
    f_coi = f0 * (omega * m_all).sum(axis=1) / m_all.sum()
    v = ss.dae.ts.y[:, ss.Bus.v.a]
    buses = list(ss.Bus.idx.v)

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
    live = np.concatenate([np.asarray(g.u.v) > 0 for g in sync])
    res.angle_spread_max_deg = float(np.degrees(np.ptp(delta[:, live], axis=1).max()))
    site_buses = sorted({_bus_key(s.bus) for s in sites})
    res.series = {"t_s": t, "f_coi_hz": f_coi, "v_max_pu": v.max(axis=1),
                  **{f"v_bus_{b}_pu": v[:, buses.index(b)] for b in site_buses}}
    # Every bus voltage, for the dashboard's animated map (kept for networks up to
    # MAP_BUS_LIMIT buses so the dashboard file stays small).
    if len(buses) <= MAP_BUS_LIMIT:
        res.series["_bus_ids"] = list(buses)
        res.series["_v_all"] = v
    return res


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


def settled_df_pu(dp_pu: float, govs: list[tuple[float, float]]) -> float:
    """Frequency rise x (pu) where Σ min(gain_i · x, headroom_i) = ΔP.

    NaN if the governors' downward range cannot absorb ΔP.
    """
    if dp_pu <= 0:
        return 0.0
    govs = [(g, h) for g, h in govs if g > 0]
    if not govs or sum(h for _, h in govs) < dp_pu:
        return math.nan
    # break points where each governor reaches its limit
    remaining, slope, x = dp_pu, sum(g for g, _ in govs), 0.0
    for g, h in sorted(govs, key=lambda gh: gh[1] / gh[0]):
        x_lim = h / g
        need = slope * (x_lim - x)
        if need >= remaining:
            return x + remaining / slope
        remaining -= need
        x = x_lim
        slope -= g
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
