"""Write screening results to JSON and CSV, and print a console summary."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .screens import ScreenResult


def write_json(result: ScreenResult, path: str | Path, source: str) -> None:
    data = {
        "tool": "LargeLoad-Screen",
        "version": __version__,
        "network": source,
        "run_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        **result.to_dict(),
    }
    Path(path).write_text(json.dumps(data, indent=2, default=_plain), encoding="utf-8")


def write_csvs(result: ScreenResult, folder: str | Path) -> list[Path]:
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    files = []

    p = out / "screen1_site_strength.csv"
    rows = [asdict(r) for r in result.strength]
    _write(p, rows)
    files.append(p)

    p = out / "screen2_site_exposure.csv"
    rows = []
    for s in result.dips.site_summary():
        rows.append({**{k: v for k, v in s.items() if k not in ("tripping_fault_buses", "lowest_retained_v_pu")},
                     "tripping_fault_buses": " ".join(str(b) for b in s["tripping_fault_buses"]),
                     "lowest_retained_v_pu": " ".join(f"{b}:{v}" for b, v in s["lowest_retained_v_pu"])})
    _write(p, rows)
    files.append(p)

    p = out / "screen2_retained_voltage.csv"
    d = result.dips
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["fault_bus", "kv"] + d.site_ids)
        for j, fb in enumerate(d.fault_buses):
            w.writerow([fb, d.fault_kv[j]] + [f"{d.retained[i, j]:.4f}" for i in range(len(d.site_ids))])
    files.append(p)

    p = out / "screen2_fault_summary.csv"
    _write(p, [{**f, "sites_tripped": " ".join(f["sites_tripped"])} for f in d.fault_summary()])
    files.append(p)

    if result.common is not None:
        c = result.common
        p = out / "screen3_top_faults.csv"
        _write(p, [{**f, "sites_tripped": " ".join(f["sites_tripped"]),
                    "over_limit": (c.loss_limit_mw is not None and f["mw_tripped"] > c.loss_limit_mw)}
                   for f in c.top_faults])
        files.append(p)
        p = out / "screen3_trip_sets.csv"
        _write(p, [{"set": k, "sites_tripped": " ".join(t["sites_tripped"]), "mw_tripped": t["mw_tripped"],
                    "n_faults": t["n_faults"], "worst_fault_bus": t["worst_fault_bus"],
                    "fault_buses": " ".join(str(b) for b in t["fault_buses"]),
                    "over_limit": (c.loss_limit_mw is not None and t["mw_tripped"] > c.loss_limit_mw)}
                   for k, t in enumerate(c.trip_sets, start=1)])
        files.append(p)
        p = out / "screen3_co_trip.csv"
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["site"] + list(c.co_trip))
            for a, row in c.co_trip.items():
                w.writerow([a] + [row[b] for b in c.co_trip])
        files.append(p)

    for k, dyn in enumerate(result.dynamics, start=1):
        if not dyn.series:
            continue
        p = out / f"screen4_event{k}_timeseries.csv"
        keys = [key for key in dyn.series if not key.startswith("_")]
        with p.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(keys)
            for i in range(len(dyn.series["t_s"])):
                w.writerow([f"{float(dyn.series[key][i]):.6f}" for key in keys])
        files.append(p)
    return files


def summary_text(result: ScreenResult) -> str:
    onsite = any(r.onsite_mw for r in result.strength)
    lines = ["", "Screen 1 - site strength",
             f"{'site':<10}{'bus':>6}{'MW':>8}" + (f"{'onsite':>8}{'lost':>8}" if onsite else "")
             + f"{'SC MVA':>10}{'X/R':>7}{'SCR':>7}{'dV trip %':>11}{'flag':>7}"]
    for r in result.strength:
        dv = max(abs(r.dv_trip_poi_pct), abs(r.dv_trip_max_pct))
        xr = f"{r.x_over_r:.1f}" if r.x_over_r is not None else "-"
        extra = f"{r.onsite_mw:>8.0f}{(r.trip_mw or 0):>8.0f}" if onsite else ""
        lines.append(f"{r.site_id:<10}{str(r.bus):>6}{r.p_mw:>8.0f}{extra}{r.scmva:>10.0f}{xr:>7}{r.scr_load:>7.1f}"
                     f"{dv:>11.2f}{r.flag:>7}")
    if onsite:
        lines.append("MW = site load; onsite = solar + BESS output behind the meter; lost = MW the grid loses "
                     "if the site trips.")
    lines += ["", "Screen 2 - fault-dip exposure",
              f"{'site':<10}{'faults that trip / screened':>30}"]
    for s in result.dips.site_summary():
        lines.append(f"{s['site_id']:<10}{s['faults_that_trip']:>18} / {s['faults_screened']:<9}"
                     f"({s['share_of_faults_pct']}%)")
    c = result.common
    if c is not None:
        lines += ["", "Screen 3 - common-mode trip"]
        if c.worst_fault_bus is None:
            lines.append("No fault trips any site.")
        else:
            lines.append(f"Worst single fault: {result.dips.describe(c.worst_fault_bus)} trips {c.worst_mw:.0f} MW "
                         f"({', '.join(c.worst_sites)}) of {c.total_site_mw:.0f} MW screened")
            lines.append(f"Faults that trip any site: {c.faults_tripping_any}; "
                         f"that trip two or more sites: {c.faults_tripping_multiple_sites}")
            if c.loss_limit_mw is not None:
                lines.append(f"Faults over the {c.loss_limit_mw:g} MW loss limit: {len(c.faults_over_limit)}")
            lines.append(f"Distinct trip sets: {len(c.trip_sets)}")
            for k, t in enumerate(c.trip_sets[:5], start=1):
                lines.append(f"  Set {k}: {t['mw_tripped']:.0f} MW ({', '.join(t['sites_tripped'])}), "
                             f"{t['n_faults']} fault(s), worst at {result.dips.describe(t['worst_fault_bus'])}")
            if len(c.trip_sets) > 5:
                lines.append(f"  ... {len(c.trip_sets) - 5} more in the CSV and JSON output")
    lines += ["", "Screen 4 - load-loss dynamics"]
    if not result.dynamics:
        lines.append(f"Not run. {result.dynamic_skipped}".rstrip())
    for k, d in enumerate(result.dynamics, start=1):
        where = d.fault_label or f"bus {d.fault_bus}"
        event = (f"fault at {where}, cleared in {d.clearing_time_s:g} s, " if d.mode == "fault"
                 else f"no fault simulated (sites that trip for a fault at {where}), ")
        lines.append(f"Event {k}: {event}{d.mw_tripped:.0f} MW tripped ({', '.join(d.sites_tripped) or 'none'}); "
                     f"loads {d.load_model}")
        if not d.completed:
            lines.append(f"  WARNING: {d.message}")
        settled = (f"settled {_f(d.f_end_hz, 3)} Hz" if _ok(d.f_end_hz)
                   else "no settled value (the event did not complete)")
        lines.append(f"  Frequency peak {_f(d.f_max_hz, 3)} Hz, {settled} "
                     f"(hand estimate {_f(d.f0_hz + d.df_end_hand_hz, 3)} Hz, constant-power basis)")
        lines.append(f"  Largest RoCoF {_f(d.rocof_max_hz_s, 3)} Hz/s (hand estimate of initial RoCoF "
                     f"{_f(d.rocof_hand_hz_s, 3)} Hz/s)")
        if d.bess:
            total = sum(u["rating_mw"] for u in d.bess)
            lines.append(f"  BESS response ({len(d.bess)} unit(s), {total:.0f} MW): output from {_f(d.bess_mw_start, 1)} MW "
                         f"to {_f(d.bess_mw_min, 1)} MW (negative = charging)")
            if d.f_end_no_bess_hz is not None and d.f_end_no_bess_hz == d.f_end_no_bess_hz:
                lines.append(f"  Without BESS response: peak {_f(d.f_max_no_bess_hz, 3)} Hz, settled "
                             f"{_f(d.f_end_no_bess_hz, 3)} Hz (the BESS lowered the settled rise by "
                             f"{_f(1000 * (d.f_end_no_bess_hz - d.f_end_hz), 1)} mHz)")
        if d.returns:
            when = ", ".join(f"{sid} at {t:g} s" for sid, t, _ in d.returns)
            lines.append(f"  Demand back from backup: {d.mw_returned:.0f} MW ({when}); lowest frequency after it "
                         f"{_f(d.f_min_after_return_hz, 3)} Hz, largest voltage drop {_f(d.v_drop_on_return_pu, 3)} pu"
                         f"{_on_bus(d.v_drop_on_return_bus)}")
        end = (f"at the end {_f(d.v_end_max_pu, 3)} pu{_on_bus(d.v_end_max_bus)}" if _ok(d.v_end_max_pu)
               else "no end value (the event did not complete)")
        lines.append(f"  Highest bus voltage after clearing {_f(d.v_max_post_pu, 3)} pu{_on_bus(d.v_max_post_bus)}; "
                     + end)
    return "\n".join(lines)


def _ok(v) -> bool:
    try:
        import math
        return v is not None and math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _on_bus(b) -> str:
    return "" if b is None else f" (bus {b})"


def _f(v, nd):
    try:
        import math
        return f"{float(v):.{nd}f}" if v is not None and math.isfinite(float(v)) else "n/a"
    except (TypeError, ValueError):
        return "n/a"


def _write(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _plain(o):
    try:
        import numpy as np
        if isinstance(o, np.generic):
            return o.item()
    except ImportError:  # pragma: no cover
        pass
    return str(o)
